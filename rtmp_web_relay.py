#!/usr/bin/env python3
"""
RTMP 音频流转推到 WebSocket，使用 Protobuf 封装 AudioFrame。
接收 FreeSWITCH RTMP 推流（立体声），分离左右声道，分别进行能量阈值过滤 + VAD 语音检测，
将每个完整的语音段封装为微型 WAV 文件，通过 WebSocket 广播给前端。
左声道标记为 agent，右声道标记为 customer。
支持 CLI 和 GUI 两种模式，包含连接速率限制、正确的断开检测、GUI 可调能量阈值。
"""

import argparse
import asyncio
import subprocess
import sys
import threading
from queue import Queue, Empty
from collections import defaultdict
from datetime import datetime
import tkinter as tk
from tkinter import ttk
import io
import wave
import time
import struct

import websockets
import webrtcvad

try:
    import asr_pb2
except ImportError:
    print("错误: 未找到 asr_pb2.py，请先执行: protoc --python_out=. asr.proto")
    sys.exit(1)

# ================= 默认配置 =================
DEFAULT_RTMP_PORT = 41210
DEFAULT_WS_PORT = 9876
DEFAULT_HOST = "0.0.0.0"
SAMPLE_RATE = 16000
CHANNELS_STEREO = 2
CHANNELS_MONO = 1
FRAME_DURATION_MS = 20      # 每个 PCM 帧时长（毫秒）
BYTES_PER_SAMPLE = 2
FRAME_SIZE_STEREO = int(SAMPLE_RATE * FRAME_DURATION_MS / 1000 * CHANNELS_STEREO * BYTES_PER_SAMPLE)

# VAD 语音段累积参数
VAD_AGGRESSIVENESS = 3      # 0~3，数值越高对静音越敏感
SILENCE_TIMEOUT_SEC = 1.5   # 静音持续多久后结束当前语音段（秒）
MAX_SPEECH_SEC = 10.0       # 单段语音最长时间，防止无限累积
FRAMES_PER_SEC = 1000 // FRAME_DURATION_MS
SILENCE_FRAMES_THRESHOLD = int(SILENCE_TIMEOUT_SEC * FRAMES_PER_SEC)
MAX_SPEECH_FRAMES = int(MAX_SPEECH_SEC * FRAMES_PER_SEC)

# 能量阈值（平均振幅），小于此值的帧视为静音，过滤小音量噪声
DEFAULT_ENERGY_THRESHOLD = 600

FFMPEG_PATH = "ffmpeg"


def pcm_to_wav(pcm_data: bytes, sample_rate: int = SAMPLE_RATE, channels: int = CHANNELS_MONO, sample_width: int = 2) -> bytes:
    """将 PCM 数据（s16le）转换为完整 WAV 文件的字节流（含 44 字节头）"""
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)   # 2 bytes = 16bit
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_data)
    return buffer.getvalue()


def is_above_energy_threshold(pcm_bytes: bytes, threshold: int) -> bool:
    """
    检测 PCM 16bit 数据的平均振幅是否超过阈值。
    返回 True 表示能量足够（可能是语音），False 表示太安静（视为静音）。
    """
    if threshold <= 0:
        return True
    num_samples = len(pcm_bytes) // 2
    if num_samples == 0:
        return False
    samples = struct.unpack(f"<{num_samples}h", pcm_bytes)
    # 计算平均绝对值
    avg_amplitude = sum(abs(s) for s in samples) / num_samples
    return avg_amplitude > threshold


class AudioBroadcaster:
    """从 FFmpeg 读取立体声 PCM 数据，存入线程安全队列（每帧包含左右声道数据）"""
    def __init__(self, port, host=DEFAULT_HOST, ffmpeg_path=FFMPEG_PATH):
        self.port = port
        self.host = host
        self.ffmpeg_path = ffmpeg_path
        self.process = None
        self.queue = Queue(maxsize=100)   # 存放 (left_pcm, right_pcm) 元组
        self.is_running = False

    def _split_stereo_frame(self, stereo_frame: bytes):
        """将立体声帧拆分为左右声道独立的 PCM 字节串（每个声道单独输出）"""
        left = bytearray()
        right = bytearray()
        # 每 4 字节为一个采样点：L0 L1 R0 R1 (L 低8位, L 高8位, R 低8位, R 高8位)
        for i in range(0, len(stereo_frame), 4):
            left.extend(stereo_frame[i:i+2])
            right.extend(stereo_frame[i+2:i+4])
        return bytes(left), bytes(right)

    def start(self):
        if self.is_running:
            return
        self.is_running = True
        cmd = [
            self.ffmpeg_path, "-y", "-listen", "1", "-timeout", "5000000",
            "-i", f"rtmp://{self.host}:{self.port}/live/stream",
            "-vn", "-acodec", "pcm_s16le",
            "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS_STEREO),
            "-f", "s16le", "-"
        ]
        print(f"RTMP 接收（立体声）: rtmp://{self.host}:{self.port}/live/stream")
        print(f"FFmpeg 命令: {' '.join(cmd)}")

        def _read_loop():
            try:
                self.process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                # 启动一个线程读取 stderr 输出
                def read_stderr():
                    while self.is_running and self.process.poll() is None:
                        try:
                            line = self.process.stderr.readline()
                            if line:
                                print(f"[FFmpeg] {line.decode('utf-8', errors='ignore').strip()}")
                        except:
                            break
                threading.Thread(target=read_stderr, daemon=True).start()

                while self.is_running:
                    stereo_frame = self.process.stdout.read(FRAME_SIZE_STEREO)
                    if len(stereo_frame) < FRAME_SIZE_STEREO:
                        if self.is_running:
                            print("[警告] FFmpeg 输出中断，尝试重启...")
                            if self.process.poll() is None:
                                self.process.terminate()
                            time.sleep(1)
                            self.process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                            threading.Thread(target=read_stderr, daemon=True).start()
                            continue
                        break
                    left_pcm, right_pcm = self._split_stereo_frame(stereo_frame)
                    if self.queue.full():
                        try:
                            self.queue.get_nowait()
                        except Empty:
                            pass
                    self.queue.put_nowait((left_pcm, right_pcm))
            except Exception as e:
                print(f"[读取线程错误] {e}")
            finally:
                if self.process:
                    self.process.terminate()

        threading.Thread(target=_read_loop, daemon=True).start()

    def stop(self):
        self.is_running = False
        if self.process:
            self.process.terminate()

    def get_frame(self, timeout=0.1):
        try:
            return self.queue.get(timeout=timeout)
        except Empty:
            return None


class WebSocketServer:
    def __init__(self, phone_number, ws_port=DEFAULT_WS_PORT, broadcaster=None,
                 on_client_change=None, rate_limit=True, energy_threshold=DEFAULT_ENERGY_THRESHOLD,
                 silence_timeout=SILENCE_TIMEOUT_SEC):
        self.phone = phone_number
        self.ws_port = ws_port
        self.broadcaster = broadcaster
        self.clients = set()
        self.on_client_change = on_client_change
        self.sequence_number = 0   # 全局序号，左右声道共用
        self._loop = None
        self.rate_limit = rate_limit
        self.energy_threshold = energy_threshold   # 能量阈值，GUI 可动态修改
        self.silence_timeout_sec = silence_timeout  # 静音超时秒数，GUI 可动态修改
        self.silence_frames_threshold = int(self.silence_timeout_sec * FRAMES_PER_SEC)

        if rate_limit:
            self._conn_attempts = defaultdict(list)
            self.rate_limit_max = 5
            self.rate_limit_interval = 10

        # 左右声道独立的 VAD 实例及状态
        self.vad_left = webrtcvad.Vad(VAD_AGGRESSIVENESS)
        self.vad_right = webrtcvad.Vad(VAD_AGGRESSIVENESS)

        # 左声道状态
        self.left_speech_buffer = bytearray()
        self.left_is_speaking = False
        self.left_silence_frames = 0
        self.left_speech_frame_count = 0

        # 右声道状态
        self.right_speech_buffer = bytearray()
        self.right_is_speaking = False
        self.right_silence_frames = 0
        self.right_speech_frame_count = 0

    def set_silence_timeout(self, timeout_sec):
        """设置静音超时时间（秒），动态生效"""
        self.silence_timeout_sec = timeout_sec
        self.silence_frames_threshold = int(timeout_sec * FRAMES_PER_SEC)

    def _notify(self):
        if self.on_client_change and self._loop:
            self._loop.call_soon_threadsafe(self.on_client_change, len(self.clients))

    async def _send_speech_segment(self, pcm_data: bytes, speaker_role: str, is_last: bool):
        """发送一段语音段（WAV格式）"""
        if not pcm_data:
            return
        self.sequence_number += 1
        frame = asr_pb2.AudioFrame()
        wav_data = pcm_to_wav(pcm_data)
        frame.data = wav_data
        frame.speaker_id = self.phone
        frame.speaker_name = self.phone
        frame.speaker_role = speaker_role
        frame.language = "zh"
        frame.is_last = is_last
        frame.sequence_number = self.sequence_number

        serialized = frame.SerializeToString()

        if self.clients:
            dead_clients = set()
            for ws in list(self.clients):
                try:
                    await ws.send(serialized)
                except Exception:
                    dead_clients.add(ws)
            if dead_clients:
                self.clients.difference_update(dead_clients)
                self._notify()
                for ws in dead_clients:
                    addr = getattr(ws, 'remote_address', ('unknown',))
                    print(f"[断开] 发送失败，移除客户端：{addr}")

    async def broadcast_audio(self):
        """
        从队列中持续获取立体声帧，分离左右声道，分别进行能量过滤 + VAD 检测，
        独立累积语音段，达到结束条件时独立发送（带对应 speaker_role）。
        """
        while True:
            frame_data = self.broadcaster.get_frame(timeout=0.02)
            if frame_data is None:
                # 无新数据时，检查是否需要强制结束当前未完成的语音段
                # 左声道（现在是 customer）
                if self.left_is_speaking and (self.left_speech_frame_count >= MAX_SPEECH_FRAMES or
                                              self.left_silence_frames >= self.silence_frames_threshold):
                    await self._send_speech_segment(self.left_speech_buffer, "customer", is_last=True)
                    self.left_speech_buffer = bytearray()
                    self.left_is_speaking = False
                    self.left_speech_frame_count = 0
                    self.left_silence_frames = 0
                # 右声道（现在是 agent）
                if self.right_is_speaking and (self.right_speech_frame_count >= MAX_SPEECH_FRAMES or
                                               self.right_silence_frames >= self.silence_frames_threshold):
                    await self._send_speech_segment(self.right_speech_buffer, "agent", is_last=True)
                    self.right_speech_buffer = bytearray()
                    self.right_is_speaking = False
                    self.right_speech_frame_count = 0
                    self.right_silence_frames = 0
                await asyncio.sleep(0.001)
                continue

            left_pcm, right_pcm = frame_data
            current_threshold = self.energy_threshold   # 读取当前阈值

            # ----- 处理左声道（agent） -----
            # 先检查能量是否足够
            energy_ok_left = is_above_energy_threshold(left_pcm, current_threshold)
            if energy_ok_left:
                is_speech_left = self.vad_left.is_speech(left_pcm, SAMPLE_RATE)
            else:
                is_speech_left = False

            if is_speech_left:
                self.left_speech_buffer.extend(left_pcm)
                self.left_speech_frame_count += 1
                self.left_silence_frames = 0
                if not self.left_is_speaking:
                    self.left_is_speaking = True
                if self.left_speech_frame_count >= MAX_SPEECH_FRAMES:
                    await self._send_speech_segment(self.left_speech_buffer, "customer", is_last=True)
                    self.left_speech_buffer = bytearray()
                    self.left_is_speaking = False
                    self.left_speech_frame_count = 0
                    self.left_silence_frames = 0
            else:
                if self.left_is_speaking:
                    self.left_silence_frames += 1
                    if self.left_silence_frames >= self.silence_frames_threshold:
                        await self._send_speech_segment(self.left_speech_buffer, "customer", is_last=True)
                        self.left_speech_buffer = bytearray()
                        self.left_is_speaking = False
                        self.left_speech_frame_count = 0
                        self.left_silence_frames = 0

            # ----- 处理右声道（现在是 agent） -----
            energy_ok_right = is_above_energy_threshold(right_pcm, current_threshold)
            if energy_ok_right:
                is_speech_right = self.vad_right.is_speech(right_pcm, SAMPLE_RATE)
            else:
                is_speech_right = False

            if is_speech_right:
                self.right_speech_buffer.extend(right_pcm)
                self.right_speech_frame_count += 1
                self.right_silence_frames = 0
                if not self.right_is_speaking:
                    self.right_is_speaking = True
                if self.right_speech_frame_count >= MAX_SPEECH_FRAMES:
                    await self._send_speech_segment(self.right_speech_buffer, "agent", is_last=True)
                    self.right_speech_buffer = bytearray()
                    self.right_is_speaking = False
                    self.right_speech_frame_count = 0
                    self.right_silence_frames = 0
            else:
                if self.right_is_speaking:
                    self.right_silence_frames += 1
                    if self.right_silence_frames >= self.silence_frames_threshold:
                        await self._send_speech_segment(self.right_speech_buffer, "agent", is_last=True)
                        self.right_speech_buffer = bytearray()
                        self.right_is_speaking = False
                        self.right_speech_frame_count = 0
                        self.right_silence_frames = 0

    async def start(self):
        self._loop = asyncio.get_running_loop()
        print(f"WebSocket 服务端口: {self.ws_port}")
        print(f"能量阈值: {self.energy_threshold} (平均振幅)")

        async def handler(websocket):
            # 速率限制检查
            if self.rate_limit:
                client_ip = websocket.remote_address[0] if websocket.remote_address else "unknown"
                now = datetime.now()
                self._conn_attempts[client_ip] = [
                    t for t in self._conn_attempts[client_ip]
                    if (now - t).total_seconds() < self.rate_limit_interval
                ]
                if len(self._conn_attempts[client_ip]) >= self.rate_limit_max:
                    print(f"[拒绝] 连接过于频繁，来自 {client_ip}")
                    await websocket.close(code=1008, reason="Too many connection attempts")
                    return
                self._conn_attempts[client_ip].append(now)

            self.clients.add(websocket)
            self._notify()
            addr = websocket.remote_address
            print(f"[连接] 客户端：{addr}")
            try:
                while True:
                    await websocket.recv()
            except websockets.exceptions.ConnectionClosed:
                pass
            finally:
                self.clients.discard(websocket)
                self._notify()
                print(f"[断开] 客户端：{addr}")

        async with websockets.serve(handler, "0.0.0.0", self.ws_port, max_queue=128, ping_interval=20, ping_timeout=20):
            await self.broadcast_audio()

    def stop(self):
        pass


class AsyncioLoopThread(threading.Thread):
    def __init__(self, coro):
        super().__init__(daemon=True)
        self._coro = coro
        self.loop = None

    def run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._coro)

    def stop(self):
        if self.loop:
            self.loop.call_soon_threadsafe(self.loop.stop)


class ServiceGUI:
    def __init__(self, phone, rtmp_port, ws_port, energy_threshold, silence_timeout=SILENCE_TIMEOUT_SEC):
        self.phone = phone
        self.rtmp_port = rtmp_port
        self.ws_port = ws_port
        self.energy_threshold = energy_threshold
        self.silence_timeout = silence_timeout
        self.root = tk.Tk()
        self.root.title(f"RTMP 立体声转发服务 - {phone}")
        self.root.geometry("480x650")
        self.root.resizable(True, True)

        title = ttk.Label(self.root, text="立体声音频转发服务 (左右声道独立VAD+能量阈值)", font=('微软雅黑', 12, 'bold'))
        title.pack(pady=10)

        info_frame = ttk.LabelFrame(self.root, text="服务信息", padding=10)
        info_frame.pack(fill=tk.X, padx=20, pady=5)

        phone_label = ttk.Label(info_frame, text="电话号码:", font=("微软雅黑", 11))
        phone_label.grid(row=0, column=0, sticky="e", padx=5, pady=5)
        self.phone_value = ttk.Label(info_frame, text=self.phone, font=("微软雅黑", 11, "bold"), foreground="blue")
        self.phone_value.grid(row=0, column=1, sticky="w", padx=5, pady=5)

        mode_label = ttk.Label(info_frame, text="声道模式:", font=("微软雅黑", 11))
        mode_label.grid(row=1, column=0, sticky="e", padx=5, pady=5)
        mode_value = ttk.Label(info_frame, text="立体声（左:customer, 右:agent）", font=("微软雅黑", 11, "bold"), foreground="purple")
        mode_value.grid(row=1, column=1, sticky="w", padx=5, pady=5)

        rtmp_label = ttk.Label(info_frame, text="RTMP 端口:", font=("微软雅黑", 11))
        rtmp_label.grid(row=2, column=0, sticky="e", padx=5, pady=5)
        self.rtmp_value = ttk.Label(info_frame, text=str(self.rtmp_port), font=("微软雅黑", 11, "bold"))
        self.rtmp_value.grid(row=2, column=1, sticky="w", padx=5, pady=5)

        ws_label = ttk.Label(info_frame, text="WS 端口:", font=("微软雅黑", 11))
        ws_label.grid(row=3, column=0, sticky="e", padx=5, pady=5)
        self.ws_value = ttk.Label(info_frame, text=str(self.ws_port), font=("微软雅黑", 11, "bold"))
        self.ws_value.grid(row=3, column=1, sticky="w", padx=5, pady=5)

        clients_label = ttk.Label(info_frame, text="已连接客户端:", font=("微软雅黑", 11))
        clients_label.grid(row=4, column=0, sticky="e", padx=5, pady=5)
        self.clients_value = ttk.Label(info_frame, text="0", font=("微软雅黑", 11, "bold"), foreground="green")
        self.clients_value.grid(row=4, column=1, sticky="w", padx=5, pady=5)

        # 增加能量阈值控制区域
        threshold_frame = ttk.LabelFrame(self.root, text="能量阈值控制", padding=10)
        threshold_frame.pack(fill=tk.X, padx=20, pady=5)

        self.threshold_slider = tk.Scale(
            threshold_frame, from_=0, to=5000, orient=tk.HORIZONTAL,
            length=300, resolution=10, bg="#f0f0f0",
            command=self.on_threshold_changed
        )
        self.threshold_slider.set(self.energy_threshold)
        self.threshold_slider.pack(side=tk.LEFT, padx=5)

        self.threshold_label = ttk.Label(threshold_frame, text=f"当前: {self.energy_threshold}")
        self.threshold_label.pack(side=tk.LEFT, padx=10)

        # 提示说明
        tip_label = ttk.Label(self.root, text="提示：能量阈值用于过滤小音量噪声，数值越大，对微弱声音越不敏感。",
                              font=("微软雅黑", 9), foreground="gray")
        tip_label.pack(pady=2)

        # 增加断句静音超时控制区域
        silence_frame = ttk.LabelFrame(self.root, text="断句静音超时（秒）", padding=10)
        silence_frame.pack(fill=tk.X, padx=20, pady=5)

        self.silence_slider = tk.Scale(
            silence_frame, from_=1.0, to=5.0, orient=tk.HORIZONTAL,
            length=300, resolution=0.1, bg="#f0f0f0",
            command=self.on_silence_changed
        )
        self.silence_slider.set(self.silence_timeout)
        self.silence_slider.pack(side=tk.LEFT, padx=5)

        self.silence_label = ttk.Label(silence_frame, text=f"当前: {self.silence_timeout:.1f}s")
        self.silence_label.pack(side=tk.LEFT, padx=10)

        # 提示说明
        silence_tip = ttk.Label(self.root, text="提示：静音超时越长，断句间隔越大，句子越长；越短越容易断句。",
                               font=("微软雅黑", 9), foreground="gray")
        silence_tip.pack(pady=2)

        self.status_bar = ttk.Label(self.root, text="服务已启动", relief=tk.SUNKEN, anchor=tk.W)
        self.status_bar.pack(fill=tk.X, side=tk.BOTTOM, padx=20, pady=10)

        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

        self.broadcaster = None
        self.ws_server = None
        self.event_thread = None

    def on_threshold_changed(self, value):
        """滑杆回调：更新当前阈值，并实时同步给运行中的服务器"""
        new_thresh = int(value)
        self.energy_threshold = new_thresh
        self.threshold_label.config(text=f"当前: {new_thresh}")
        if self.ws_server:
            # 直接修改属性（线程安全，因 broadcast_audio 循环每次读取简单变量）
            self.ws_server.energy_threshold = new_thresh
            # 可选：在控制台输出提示（避免频繁打印）
            # print(f"[阈值] 实时调整为 {new_thresh}")

    def on_silence_changed(self, value):
        """滑杆回调：更新静音超时，并实时同步给运行中的服务器"""
        new_timeout = float(value)
        self.silence_timeout = new_timeout
        self.silence_label.config(text=f"当前: {new_timeout:.1f}s")
        if self.ws_server:
            # 调用 setter 更新阈值（重新计算帧数）
            self.ws_server.set_silence_timeout(new_timeout)
            print(f"[断句] 静音超时调整为 {new_timeout:.1f} 秒")

    def update_clients_count(self, count):
        self.root.after(0, self._set_clients_count, count)

    def _set_clients_count(self, count):
        self.clients_value.config(text=str(count))

    def start_services(self):
        self.broadcaster = AudioBroadcaster(port=self.rtmp_port)
        self.broadcaster.start()
        self.ws_server = WebSocketServer(
            phone_number=self.phone,
            ws_port=self.ws_port,
            broadcaster=self.broadcaster,
            on_client_change=self.update_clients_count,
            rate_limit=True,
            energy_threshold=self.energy_threshold,
            silence_timeout=self.silence_timeout
        )
        self.event_thread = AsyncioLoopThread(self.ws_server.start())
        self.event_thread.start()
        self.status_bar.config(text="服务运行中 - 立体声模式 | 左→customer 右→agent | 能量阈值+VAD分段")

    def on_closing(self):
        if self.broadcaster:
            self.broadcaster.stop()
        if self.event_thread and self.event_thread.is_alive():
            self.event_thread.stop()
        self.root.destroy()
        sys.exit(0)


def run_cli(phone, rtmp_port, ws_port, energy_threshold, silence_timeout=SILENCE_TIMEOUT_SEC):
    broadcaster = AudioBroadcaster(port=rtmp_port)
    broadcaster.start()
    ws_server = WebSocketServer(
        phone_number=phone,
        ws_port=ws_port,
        broadcaster=broadcaster,
        rate_limit=True,
        energy_threshold=energy_threshold,
        silence_timeout=silence_timeout
    )
    try:
        asyncio.run(ws_server.start())
    except KeyboardInterrupt:
        print("\n[提示] 服务停止")
    finally:
        broadcaster.stop()


async def main_async(args):
    if args.mode == "gui":
        gui = ServiceGUI(
            phone=args.phone,
            rtmp_port=args.rtmp_port,
            ws_port=args.ws_port,
            energy_threshold=args.energy_threshold,
            silence_timeout=args.silence_timeout
        )
        gui.start_services()
        gui.root.mainloop()
    else:
        run_cli(
            phone=args.phone,
            rtmp_port=args.rtmp_port,
            ws_port=args.ws_port,
            energy_threshold=args.energy_threshold,
            silence_timeout=args.silence_timeout
        )


def parse_args():
    parser = argparse.ArgumentParser(description="RTMP→WebSocket Protobuf 音频转发服务（立体声，左右声道独立VAD+能量阈值）")
    parser.add_argument("--phone", required=True, type=str, help="4位电话号码")
    parser.add_argument("--mode", choices=["gui", "cli"], default="cli", help="gui / cli")
    parser.add_argument("--rtmp-port", type=int, default=DEFAULT_RTMP_PORT, help="RTMP 接收端口")
    parser.add_argument("--ws-port", type=int, default=DEFAULT_WS_PORT, help="WebSocket 服务端口")
    parser.add_argument("--energy-threshold", type=int, default=DEFAULT_ENERGY_THRESHOLD,
                        help=f"能量阈值（平均振幅），默认 {DEFAULT_ENERGY_THRESHOLD}，数值越大对微弱声音越不敏感")
    parser.add_argument("--silence-timeout", type=float, default=SILENCE_TIMEOUT_SEC,
                        help=f"断句静音超时秒数，默认 {SILENCE_TIMEOUT_SEC}，范围 1-5 秒")
    parser.add_argument("--channel", type=str, default="left", help="声道选择 (left/right, 已废弃，保留用于兼容)")
    parser.add_argument("--speaker-role", type=str, default="customer", help="说话者角色 (已废弃，保留用于兼容)")
    return parser.parse_args()


def main():
    args = parse_args()
    phone = args.phone.strip()
    if len(phone) != 4 or not phone.isdigit():
        print("❌ 电话号码必须为4位数字")
        sys.exit(1)
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
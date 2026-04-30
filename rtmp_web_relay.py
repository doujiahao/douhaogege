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
import os
import uuid
import json

import websockets

# VAD 导入（可选，用于语音检测）
try:
    import webrtcvad
    WEBRTC_VAD_AVAILABLE = True
except ImportError:
    WEBRTC_VAD_AVAILABLE = False
    print("[警告] webrtcvad 模块未安装，VAD 功能将被跳过。请运行: pip install webrtcvad")

# 导入格式解析相关类
try:
    from trmp_receiver_service import FormatDetector, FormatParser
except ImportError:
    print("错误: 无法导入 trmp_receiver_service 中的格式解析类")
    sys.exit(1)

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
DEFAULT_ENERGY_THRESHOLD_LEFT = 600   # 左声道（customer）
DEFAULT_ENERGY_THRESHOLD_RIGHT = 600  # 右声道（agent）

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


class ChannelSplitter:
    """声道分离器（改进版本）"""

    @staticmethod
    def split_stereo_frame(stereo_frame: bytes) -> tuple[bytes, bytes]:
        """
        将立体声帧拆分为左右声道独立的 PCM 字节串（每个声道单独输出）
        PCM格式：每个采样点2字节，立体声格式为 L R L R ...
        """
        left_channel = bytearray()
        right_channel = bytearray()

        for i in range(0, len(stereo_frame), 4):  # 4字节 = 左2字节 + 右2字节
            if i + 3 < len(stereo_frame):
                left_channel.extend(stereo_frame[i:i+2])    # 左声道样本
                right_channel.extend(stereo_frame[i+2:i+4]) # 右声道样本

        return bytes(left_channel), bytes(right_channel)

    @staticmethod
    def split_stereo_data(stereo_data: bytes, bytes_per_sample: int = 2) -> tuple[bytes, bytes]:
        """
        通用的立体声数据分离方法
        参数：
            stereo_data: 立体声PCM数据
            bytes_per_sample: 每个样本的字节数（通常为2，即16-bit）
        返回：
            (left_channel_bytes, right_channel_bytes)
        """
        left_channel = bytearray()
        right_channel = bytearray()
        sample_size = bytes_per_sample * 2  # 左右声道各占 bytes_per_sample 字节

        for i in range(0, len(stereo_data), sample_size):
            if i + sample_size <= len(stereo_data):
                left_channel.extend(stereo_data[i:i+bytes_per_sample])
                right_channel.extend(stereo_data[i+bytes_per_sample:i+sample_size])

        return bytes(left_channel), bytes(right_channel)


class AudioBroadcaster:
    """
    增强的音频广播器，支持多种格式检测和解析
    从 FFmpeg 读取音频数据，自动检测格式，分离声道，存入线程安全队列
    """
    def __init__(self, port, host=DEFAULT_HOST, ffmpeg_path=FFMPEG_PATH,
                 decode_mode="pcm", sample_rate=16000, channels=2,
                 on_format_detected=None):
        self.port = port
        self.host = host
        self.ffmpeg_path = ffmpeg_path
        self.decode_mode = decode_mode
        self.sample_rate = sample_rate
        self.channels = channels
        self.on_format_detected = on_format_detected

        self.process = None
        self.queue = Queue(maxsize=100)  # 存放 (left_pcm, right_pcm, format_info) 元组
        self.is_running = False

        # 格式解析器
        self.format_detector = FormatDetector()
        self.format_parser = FormatParser()

        # 状态跟踪
        self.format_detected = False
        self.current_format = None
        self.format_info = {}

    def _detect_format(self, data: bytes) -> dict:
        """检测音频格式"""
        format_type = self.format_detector.detect_format(data)

        if format_type != 'unknown':
            result = self.format_parser.parse(data, format_type)
            result['detected_format'] = format_type
            result['data_size'] = len(data)
            return result
        else:
            return {'error': 'Unknown format', 'data_size': len(data), 'detected_format': 'unknown'}

    def start(self):
        if self.is_running:
            return
        self.is_running = True

        # 根据解码模式构建 FFmpeg 命令
        if self.decode_mode == "raw":
            # 原始模式：直接复制编码数据
            cmd = [
                self.ffmpeg_path, "-y", "-listen", "1", "-timeout", "5000000",
                "-i", f"rtmp://{self.host}:{self.port}/live/stream",
                "-vn", "-acodec", "copy", "-f", "data", "-"
            ]
            print(f"RTMP 接收（原始模式）: rtmp://{self.host}:{self.port}/live/stream")
        else:
            # PCM模式：解码为PCM
            cmd = [
                self.ffmpeg_path, "-y", "-listen", "1", "-timeout", "5000000",
                "-i", f"rtmp://{self.host}:{self.port}/live/stream",
                "-vn", "-acodec", "pcm_s16le",
                "-ar", str(self.sample_rate), "-ac", str(self.channels),
                "-f", "s16le", "-"
            ]
            print(f"RTMP 接收（PCM模式）: rtmp://{self.host}:{self.port}/live/stream")
            print(f"解码参数: 采样率={self.sample_rate}Hz, 声道={self.channels}")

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

                # 格式检测缓冲区
                detection_buffer = bytearray()
                frame_size = int(self.sample_rate * FRAME_DURATION_MS / 1000 * self.channels * BYTES_PER_SAMPLE)

                while self.is_running:
                    if self.decode_mode == "raw":
                        # 原始模式：读取数据块进行格式检测
                        data_chunk = self.process.stdout.read(4096)
                        if not data_chunk:
                            if self.is_running:
                                print("[警告] FFmpeg 输出中断，尝试重启...")
                                if self.process.poll() is None:
                                    self.process.terminate()
                                time.sleep(1)
                                self.process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                                threading.Thread(target=read_stderr, daemon=True).start()
                                continue
                            break

                        detection_buffer.extend(data_chunk)

                        # 尝试检测格式
                        if len(detection_buffer) > 1024 and not self.format_detected:
                            format_info = self._detect_format(detection_buffer)
                            if 'error' not in format_info:
                                self.format_detected = True
                                self.current_format = format_info.get('detected_format', 'unknown')
                                self.format_info = format_info
                                print(f"[格式检测] 检测到音频格式: {self.current_format}")
                                print(f"[格式信息] {json.dumps(format_info, indent=2, ensure_ascii=False)}")
                                # 调用格式检测回调
                                if self.on_format_detected:
                                    self.on_format_detected(format_info)

                        # 清空缓冲区（原始模式下不处理具体音频帧）
                        detection_buffer = bytearray()

                    else:
                        # PCM模式：处理立体声帧
                        stereo_frame = self.process.stdout.read(frame_size)
                        if len(stereo_frame) < frame_size:
                            if self.is_running:
                                print("[警告] FFmpeg 输出中断，尝试重启...")
                                if self.process.poll() is None:
                                    self.process.terminate()
                                time.sleep(1)
                                self.process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                                threading.Thread(target=read_stderr, daemon=True).start()
                                continue
                            break

                        # 检测格式（在初始帧）
                        if not self.format_detected:
                            format_info = self._detect_format(stereo_frame)
                            if 'error' not in format_info:
                                self.format_detected = True
                                self.current_format = format_info.get('detected_format', 'unknown')
                                self.format_info = format_info
                                print(f"[格式检测] 检测到音频格式: {self.current_format}")
                                print(f"[格式信息] {json.dumps(format_info, indent=2, ensure_ascii=False)}")
                                # 调用格式检测回调
                                if self.on_format_detected:
                                    self.on_format_detected(format_info)

                        # 分离立体声声道
                        if self.channels == 2:
                            left_pcm, right_pcm = ChannelSplitter.split_stereo_frame(stereo_frame)
                        else:
                            # 单声道：左右声道相同
                            left_pcm = stereo_frame
                            right_pcm = stereo_frame

                        # 放入队列（包含格式信息）
                        if self.queue.full():
                            try:
                                self.queue.get_nowait()
                            except Empty:
                                pass

                        # 准备格式信息字典
                        frame_format_info = {
                            'detected_format': self.current_format or 'pcm',
                            'sample_rate': self.sample_rate,
                            'channels': self.channels,
                            'decode_mode': self.decode_mode
                        }

                        # 如果有完整格式信息，合并进来
                        if self.format_info:
                            frame_format_info.update(self.format_info)

                        self.queue.put_nowait((left_pcm, right_pcm, frame_format_info))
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
                 on_client_change=None, rate_limit=True,
                 energy_threshold_left=DEFAULT_ENERGY_THRESHOLD_LEFT,
                 energy_threshold_right=DEFAULT_ENERGY_THRESHOLD_RIGHT,
                 silence_timeout=SILENCE_TIMEOUT_SEC,
                 on_audio_sent=None,
                 on_client_info_update=None):
        self.phone = phone_number
        self.ws_port = ws_port
        self.broadcaster = broadcaster
        self.clients = set()
        self.on_client_change = on_client_change
        self.on_client_info_update = on_client_info_update

        # 客户端详细信息追踪
        self.client_info = {}  # {websocket: {'address': ip, 'port': port, 'connect_time': datetime}}
        self.sequence_number = 0   # 全局序号，左右声道共用
        self._loop = None
        self.rate_limit = rate_limit
        self.energy_threshold_left = energy_threshold_left   # 左声道能量阈值
        self.energy_threshold_right = energy_threshold_right # 右声道能量阈值
        self.silence_timeout_sec = silence_timeout  # 静音超时秒数，GUI 可动态修改
        self.silence_frames_threshold = int(self.silence_timeout_sec * FRAMES_PER_SEC)
        self.on_audio_sent = on_audio_sent  # 音频发送完成回调

        if rate_limit:
            self._conn_attempts = defaultdict(list)
            self.rate_limit_max = 5
            self.rate_limit_interval = 10

        # 左右声道独立的 VAD 实例及状态
        if WEBRTC_VAD_AVAILABLE:
            self.vad_left = webrtcvad.Vad(VAD_AGGRESSIVENESS)
            self.vad_right = webrtcvad.Vad(VAD_AGGRESSIVENESS)
        else:
            self.vad_left = None
            self.vad_right = None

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
        if self.on_client_info_update and self._loop:
            self._loop.call_soon_threadsafe(self.on_client_info_update, self._get_client_info_list())

    def _get_client_info_list(self):
        """获取客户端信息列表（用于 GUI 更新）"""
        client_list = []
        for ws in self.clients:
            info = self.client_info.get(ws, {})
            client_list.append({
                'address': info.get('address', 'unknown'),
                'port': info.get('port', 0),
                'connect_time': info.get('connect_time', '')
            })
        return client_list

    async def _send_speech_segment(self, pcm_data: bytes, speaker_role: str, is_last: bool):
        """发送一段语音段（WAV格式）"""
        if not pcm_data:
            return

        # 计算音频段时长
        duration_ms = int(len(pcm_data) / 2 / SAMPLE_RATE * 1000)

        # 只处理和发送经过过滤的有效语音段
        # 1. 长度至少 400 毫秒（排除过短的杂音）
        # 2. 已经经过能量阈值和 VAD 语音检测过滤
        if duration_ms < 400:
            print(f"[过滤] 丢弃过短语音段 ({duration_ms}ms) - {speaker_role}")
            return

        # 仅处理符合条件的有效语音段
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

        # 调用回调保存音频（保存符合条件的有效语音段）
        if self.on_audio_sent:
            self.on_audio_sent(wav_data, speaker_role, self.sequence_number)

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

            # 解包帧数据（支持新的格式信息）
            if len(frame_data) == 3:
                left_pcm, right_pcm, format_info = frame_data
                # 首次接收到格式信息时打印
                if not hasattr(self, '_format_logged'):
                    self._format_logged = True
                    print(f"[格式信息] {json.dumps(format_info, indent=2, ensure_ascii=False)}")
            elif len(frame_data) == 2:
                # 向后兼容旧格式
                left_pcm, right_pcm = frame_data
            else:
                print(f"[警告] 无效的帧数据格式: {len(frame_data)} 个元素")
                continue
            current_threshold_left = self.energy_threshold_left   # 读取左声道当前阈值
            current_threshold_right = self.energy_threshold_right # 读取右声道当前阈值

            # ----- 处理左声道（agent） -----
            # 先检查能量是否足够
            energy_ok_left = is_above_energy_threshold(left_pcm, current_threshold_left)
            if energy_ok_left:
                is_speech_left = self.vad_left.is_speech(left_pcm, SAMPLE_RATE) if self.vad_left else True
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
            energy_ok_right = is_above_energy_threshold(right_pcm, current_threshold_right)
            if energy_ok_right:
                is_speech_right = self.vad_right.is_speech(right_pcm, SAMPLE_RATE) if self.vad_right else True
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
        print(f"左声道能量阈值: {self.energy_threshold_left} (平均振幅)")
        print(f"右声道能量阈值: {self.energy_threshold_right} (平均振幅)")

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

            # 记录客户端详细信息
            addr = websocket.remote_address
            connect_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self.client_info[websocket] = {
                'address': addr[0] if addr else 'unknown',
                'port': addr[1] if addr else 0,
                'connect_time': connect_time
            }

            self._notify()
            print(f"[连接] 客户端：{addr}")
            try:
                while True:
                    await websocket.recv()
            except websockets.exceptions.ConnectionClosed:
                pass
            finally:
                self.clients.discard(websocket)
                if websocket in self.client_info:
                    del self.client_info[websocket]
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
    def __init__(self, phone, rtmp_port, ws_port,
                 energy_threshold_left=DEFAULT_ENERGY_THRESHOLD_LEFT,
                 energy_threshold_right=DEFAULT_ENERGY_THRESHOLD_RIGHT,
                 silence_timeout=SILENCE_TIMEOUT_SEC):
        self.phone = phone
        self.rtmp_port = rtmp_port
        self.ws_port = ws_port
        self.energy_threshold_left = energy_threshold_left
        self.energy_threshold_right = energy_threshold_right
        self.silence_timeout = silence_timeout
        self.save_audio = True  # 默认开启保存
        # 使用绝对路径
        project_dir = os.path.dirname(os.path.abspath(__file__))
        self.save_directory = os.path.join(project_dir, "audio_segments")
        # 创建保存目录
        os.makedirs(self.save_directory, exist_ok=True)

        self.root = tk.Tk()
        self.root.title(f"RTMP 立体声转发服务 - {phone}")
        self.root.geometry("600x800")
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

        # 客户端详细信息列表
        clients_list_frame = ttk.LabelFrame(self.root, text="客户端详细信息", padding=10)
        clients_list_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=5)

        # 创建 Treeview 表格
        columns = ("index", "address", "port", "connect_time")
        self.clients_tree = ttk.Treeview(clients_list_frame, columns=columns, show="headings", height=6)

        # 设置列标题和宽度
        self.clients_tree.heading("index", text="#")
        self.clients_tree.heading("address", text="IP 地址")
        self.clients_tree.heading("port", text="端口")
        self.clients_tree.heading("connect_time", text="连接时间")

        self.clients_tree.column("index", width=40, anchor=tk.CENTER)
        self.clients_tree.column("address", width=150, anchor=tk.W)
        self.clients_tree.column("port", width=80, anchor=tk.CENTER)
        self.clients_tree.column("connect_time", width=150, anchor=tk.W)

        # 添加滚动条
        scrollbar_y = ttk.Scrollbar(clients_list_frame, orient=tk.VERTICAL, command=self.clients_tree.yview)
        self.clients_tree.configure(yscrollcommand=scrollbar_y.set)

        # 布局
        self.clients_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar_y.pack(side=tk.RIGHT, fill=tk.Y)

        # 增加能量阈值控制区域 - 左声道（customer）
        threshold_left_frame = ttk.LabelFrame(self.root, text="左声道能量阈值 (customer)", padding=10)
        threshold_left_frame.pack(fill=tk.X, padx=20, pady=5)

        self.threshold_left_slider = tk.Scale(
            threshold_left_frame, from_=0, to=5000, orient=tk.HORIZONTAL,
            length=300, resolution=10, bg="#f0f0f0",
            command=self.on_threshold_left_changed
        )
        self.threshold_left_slider.set(self.energy_threshold_left)
        self.threshold_left_slider.pack(side=tk.LEFT, padx=5)

        self.threshold_left_label = ttk.Label(threshold_left_frame, text=f"当前: {self.energy_threshold_left}")
        self.threshold_left_label.pack(side=tk.LEFT, padx=10)

        # 增加能量阈值控制区域 - 右声道（agent）
        threshold_right_frame = ttk.LabelFrame(self.root, text="右声道能量阈值 (agent)", padding=10)
        threshold_right_frame.pack(fill=tk.X, padx=20, pady=5)

        self.threshold_right_slider = tk.Scale(
            threshold_right_frame, from_=0, to=5000, orient=tk.HORIZONTAL,
            length=300, resolution=10, bg="#f0f0f0",
            command=self.on_threshold_right_changed
        )
        self.threshold_right_slider.set(self.energy_threshold_right)
        self.threshold_right_slider.pack(side=tk.LEFT, padx=5)

        self.threshold_right_label = ttk.Label(threshold_right_frame, text=f"当前: {self.energy_threshold_right}")
        self.threshold_right_label.pack(side=tk.LEFT, padx=10)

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

        # 本地保存设置
        save_frame = ttk.LabelFrame(self.root, text="本地保存设置", padding=10)
        save_frame.pack(fill=tk.X, padx=20, pady=5)

        self.save_var = tk.BooleanVar(value=True)  # 默认勾选
        self.save_checkbox = ttk.Checkbutton(save_frame, text="保存语音段到本地", variable=self.save_var,
                                           command=self.on_save_changed)
        self.save_checkbox.pack(side=tk.LEFT, padx=5)

        self.save_label = ttk.Label(save_frame, text=f"保存目录: {self.save_directory}")
        self.save_label.pack(side=tk.LEFT, padx=10)

        self.status_bar = ttk.Label(self.root, text="服务已启动", relief=tk.SUNKEN, anchor=tk.W)
        self.status_bar.pack(fill=tk.X, side=tk.BOTTOM, padx=20, pady=10)

        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

        self.broadcaster = None
        self.ws_server = None
        self.event_thread = None

    def on_threshold_left_changed(self, value):
        """左声道滑杆回调：更新当前阈值，并实时同步给运行中的服务器"""
        new_thresh = int(value)
        self.energy_threshold_left = new_thresh
        self.threshold_left_label.config(text=f"当前: {new_thresh}")
        if self.ws_server:
            # 直接修改属性（线程安全，因 broadcast_audio 循环每次读取简单变量）
            self.ws_server.energy_threshold_left = new_thresh
            # 可选：在控制台输出提示（避免频繁打印）
            # print(f"[左声道阈值] 实时调整为 {new_thresh}")

    def on_threshold_right_changed(self, value):
        """右声道滑杆回调：更新当前阈值，并实时同步给运行中的服务器"""
        new_thresh = int(value)
        self.energy_threshold_right = new_thresh
        self.threshold_right_label.config(text=f"当前: {new_thresh}")
        if self.ws_server:
            # 直接修改属性（线程安全，因 broadcast_audio 循环每次读取简单变量）
            self.ws_server.energy_threshold_right = new_thresh
            # 可选：在控制台输出提示（避免频繁打印）
            # print(f"[右声道阈值] 实时调整为 {new_thresh}")

    def on_silence_changed(self, value):
        """滑杆回调：更新静音超时，并实时同步给运行中的服务器"""
        new_timeout = float(value)
        self.silence_timeout = new_timeout
        self.silence_label.config(text=f"当前: {new_timeout:.1f}s")
        if self.ws_server:
            # 调用 setter 更新阈值（重新计算帧数）
            self.ws_server.set_silence_timeout(new_timeout)
            print(f"[断句] 静音超时调整为 {new_timeout:.1f} 秒")

    def on_save_changed(self):
        """保存复选框回调"""
        self.save_audio = self.save_var.get()
        status = "已启用" if self.save_audio else "已禁用"
        print(f"[本地保存] {status}")
        if self.save_audio:
            # 确保保存目录存在
            os.makedirs(self.save_directory, exist_ok=True)

    def save_audio_segment(self, audio_data, speaker_role, sequence_number):
        """保存音频段到本地文件"""
        if not self.save_audio:
            return

        try:
            # 创建目录（按日期）
            today = datetime.now().strftime("%Y%m%d")
            dir_path = os.path.join(self.save_directory, today)
            os.makedirs(dir_path, exist_ok=True)

            # 生成文件名
            timestamp = datetime.now().strftime("%H%M%S.%f")[:-3]
            filename = f"{timestamp}_{speaker_role}_{sequence_number}_{self.phone}.wav"
            file_path = os.path.join(dir_path, filename)

            # 保存 WAV 文件
            with open(file_path, 'wb') as f:
                f.write(audio_data)

            print(f"[保存] {file_path} ({len(audio_data)} bytes)")
        except Exception as e:
            print(f"[保存失败] {e}")

    def update_clients_count(self, count):
        self.root.after(0, self._set_clients_count, count)

    def _set_clients_count(self, count):
        self.clients_value.config(text=str(count))

    def update_client_info(self, client_list):
        """更新客户端详细信息列表"""
        self.root.after(0, self._update_clients_tree, client_list)

    def _update_clients_tree(self, client_list):
        """更新 Treeview 中的客户端信息"""
        # 清空现有数据
        for item in self.clients_tree.get_children():
            self.clients_tree.delete(item)

        # 添加新数据
        for idx, info in enumerate(client_list, 1):
            self.clients_tree.insert("", tk.END, values=(
                idx,
                info['address'],
                info['port'],
                info['connect_time']
            ))

    def start_services(self):
        # 创建格式显示标签（如果不存在）
        if not hasattr(self, 'format_label'):
            self.format_label_frame = ttk.LabelFrame(self.root, text="音频格式信息", padding=10)
            self.format_label_frame.pack(fill=tk.X, padx=20, pady=5)
            self.format_label = ttk.Label(self.format_label_frame, text="等待音频流...",
                                         font=("微软雅黑", 10), foreground="blue")
            self.format_label.pack(side=tk.LEFT, padx=10)

        self.broadcaster = AudioBroadcaster(
            port=self.rtmp_port,
            on_format_detected=self.on_format_detected  # 添加格式检测回调
        )
        self.broadcaster.start()
        self.ws_server = WebSocketServer(
            phone_number=self.phone,
            ws_port=self.ws_port,
            broadcaster=self.broadcaster,
            on_client_change=self.update_clients_count,
            on_client_info_update=self.update_client_info,
            rate_limit=True,
            energy_threshold_left=self.energy_threshold_left,
            energy_threshold_right=self.energy_threshold_right,
            silence_timeout=self.silence_timeout,
            on_audio_sent=self.save_audio_segment  # 传递保存回调
        )
        self.event_thread = AsyncioLoopThread(self.ws_server.start())
        self.event_thread.start()
        self.status_bar.config(text="服务运行中 - 立体声模式 | 左→customer 右→agent | 能量阈值+VAD分段 + 格式检测")

    def on_format_detected(self, format_info):
        """格式检测回调，更新GUI显示"""
        format_type = format_info.get('detected_format', 'unknown')
        sample_rate = format_info.get('sample_rate', 'N/A')
        channels = format_info.get('channels', 'N/A')

        format_text = f"格式: {format_type.upper()} | 采样率: {sample_rate}Hz | 声道: {channels}"

        # 更新格式标签
        if hasattr(self, 'format_label'):
            self.root.after(0, lambda: self.format_label.config(text=format_text))

        # 更新状态栏
        status_text = f"服务运行中 - 立体声模式 | 左→customer 右→agent | 音频格式: {format_type.upper()} | 能量阈值+VAD分段"
        self.root.after(0, lambda: self.status_bar.config(text=status_text))

        print(f"[GUI更新] {format_text}")

    def on_closing(self):
        if self.broadcaster:
            self.broadcaster.stop()
        if self.event_thread and self.event_thread.is_alive():
            self.event_thread.stop()
        self.root.destroy()
        sys.exit(0)


def save_cli_audio(audio_data, speaker_role, sequence_number):
    """CLI 模式保存音频"""
    global args
    try:
        # 创建目录（按日期）
        today = datetime.now().strftime("%Y%m%d")
        dir_path = os.path.join(args.save_dir, today)
        os.makedirs(dir_path, exist_ok=True)

        # 生成文件名
        timestamp = datetime.now().strftime("%H%M%S.%f")[:-3]
        filename = f"{timestamp}_{speaker_role}_{sequence_number}_{args.phone}.wav"
        file_path = os.path.join(dir_path, filename)

        # 保存 WAV 文件
        with open(file_path, 'wb') as f:
            f.write(audio_data)

        print(f"[保存] {file_path} ({len(audio_data)} bytes)")
    except Exception as e:
        print(f"[保存失败] {e}")

def run_cli(phone, rtmp_port, ws_port,
            energy_threshold_left=DEFAULT_ENERGY_THRESHOLD_LEFT,
            energy_threshold_right=DEFAULT_ENERGY_THRESHOLD_RIGHT,
            silence_timeout=SILENCE_TIMEOUT_SEC):
    global args

    def cli_format_callback(format_info):
        """CLI模式的格式检测回调"""
        format_type = format_info.get('detected_format', 'unknown')
        sample_rate = format_info.get('sample_rate', 'N/A')
        channels = format_info.get('channels', 'N/A')

        print(f"\n[CLI格式检测] 检测到音频格式: {format_type.upper()}")
        print(f"[CLI格式信息] 采样率: {sample_rate}Hz | 声道: {channels}")
        print(f"[CLI格式详情] {json.dumps(format_info, indent=2, ensure_ascii=False)}\n")

    broadcaster = AudioBroadcaster(
        port=rtmp_port,
        on_format_detected=cli_format_callback  # 添加格式检测回调
    )
    broadcaster.start()

    # 设置回调函数
    on_audio_sent = save_cli_audio if args.save_audio else None

    ws_server = WebSocketServer(
        phone_number=phone,
        ws_port=ws_port,
        broadcaster=broadcaster,
        rate_limit=True,
        energy_threshold_left=energy_threshold_left,
        energy_threshold_right=energy_threshold_right,
        silence_timeout=silence_timeout,
        on_audio_sent=on_audio_sent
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
            energy_threshold_left=args.energy_threshold_left,
            energy_threshold_right=args.energy_threshold_right,
            silence_timeout=args.silence_timeout
        )
        gui.start_services()
        gui.root.mainloop()
    else:
        run_cli(
            phone=args.phone,
            rtmp_port=args.rtmp_port,
            ws_port=args.ws_port,
            energy_threshold_left=args.energy_threshold_left,
            energy_threshold_right=args.energy_threshold_right,
            silence_timeout=args.silence_timeout
        )


def parse_args():
    parser = argparse.ArgumentParser(description="RTMP→WebSocket Protobuf 音频转发服务（立体声，左右声道独立VAD+能量阈值）")
    parser.add_argument("--phone", required=True, type=str, help="4位电话号码")
    parser.add_argument("--mode", choices=["gui", "cli"], default="gui", help="gui / cli")
    parser.add_argument("--rtmp-port", type=int, default=DEFAULT_RTMP_PORT, help="RTMP 接收端口")
    parser.add_argument("--ws-port", type=int, default=DEFAULT_WS_PORT, help="WebSocket 服务端口")
    parser.add_argument("--energy-threshold-left", type=int, default=DEFAULT_ENERGY_THRESHOLD_LEFT,
                        help=f"左声道能量阈值（平均振幅），默认 {DEFAULT_ENERGY_THRESHOLD_LEFT}，数值越大对微弱声音越不敏感")
    parser.add_argument("--energy-threshold-right", type=int, default=DEFAULT_ENERGY_THRESHOLD_RIGHT,
                        help=f"右声道能量阈值（平均振幅），默认 {DEFAULT_ENERGY_THRESHOLD_RIGHT}，数值越大对微弱声音越不敏感")
    parser.add_argument("--silence-timeout", type=float, default=SILENCE_TIMEOUT_SEC,
                        help=f"断句静音超时秒数，默认 {SILENCE_TIMEOUT_SEC}，范围 1-5 秒")
    parser.add_argument("--save-audio", action="store_true", help="保存语音段到本地（仅 CLI 模式）")
    parser.add_argument("--save-dir", type=str, default="./audio_segments", help="保存目录（仅 CLI 模式）")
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
import subprocess
import os
import signal
import sys
import time
import collections
import base64
import wave
from io import BytesIO
import requests
import webrtcvad
from datetime import datetime
import threading
import tkinter as tk
from tkinter import scrolledtext
import argparse
import struct

# ================= 默认配置 =================
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 41234
DEFAULT_FFMPEG_PATH = r"C:\Users\adad\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg.Shared_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-8.1-full_build-shared\bin\ffmpeg.exe"
DEFAULT_ASR_URL = "http://192.168.1.21:30001/api/v1/asr/transcribe"
DEFAULT_RESULT_FILE = r"D:\YuanE\xwechat_files\wxid_z9t28feb3lbc22_29b5\msg\file\2026-04\asr_results.txt"
DEFAULT_ENERGY_THRESHOLD = 2000

SAMPLE_RATE = 16000
CHANNELS_MONO = 1
CHANNELS_STEREO = 2
VAD_AGGRESSIVENESS = 3
SILENCE_THRESHOLD_SEC = 1.5
FRAME_DURATION_MS = 30
FRAME_SIZE = int(SAMPLE_RATE * FRAME_DURATION_MS / 1000)
FRAME_BYTES_STEREO = FRAME_SIZE * 2 * CHANNELS_STEREO

class ASRClient:
    def __init__(self, asr_url=DEFAULT_ASR_URL, sample_rate=SAMPLE_RATE, channels=CHANNELS_MONO):
        self.asr_url = asr_url
        self.sample_rate = sample_rate
        self.channels = channels

    def convert_pcm_to_wav(self, pcm_data):
        buffer = BytesIO()
        with wave.open(buffer, 'wb') as wf:
            wf.setnchannels(self.channels)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(pcm_data)
        return buffer.getvalue()

    def recognize_audio(self, audio_data, audio_format="pcm"):
        try:
            if audio_format == "pcm":
                wav_data = self.convert_pcm_to_wav(audio_data)
            else:
                wav_data = audio_data
            
            import io
            audio_io = io.BytesIO(wav_data)
            files = {'file': ('audio.wav', audio_io, 'audio/wav')}
            data = {
                'language': 'zh',
                'enable_correction': 'true',
                'call_session_id': '1111-2222',
                'speaker_id': '11111',
                'speaker_name': 'customer',
                'speaker_role': 'customer'
            }
            
            resp = requests.post(self.asr_url, files=files, data=data, timeout=10)
            resp.raise_for_status()
            result = resp.json()
            
            if result.get("code") == 0:
                data = result.get("data", {})
                asr_text = data.get("corrected_text", data.get("raw_text", ""))
                return asr_text if asr_text else None
            return None
        except Exception as e:
            print(f"[ASR 错误] {e}")
            return None

class RTMPASRServer:
    def __init__(self, port=DEFAULT_PORT, host=DEFAULT_HOST, 
                 ffmpeg_path=DEFAULT_FFMPEG_PATH, result_file=DEFAULT_RESULT_FILE,
                 asr_url=DEFAULT_ASR_URL, on_result_callback=None, channel='left',
                 energy_threshold=DEFAULT_ENERGY_THRESHOLD):
        self.port = port
        self.host = host
        self.ffmpeg_path = ffmpeg_path
        self.result_file = result_file
        self.asr_url = asr_url
        self.on_result_callback = on_result_callback
        self.channel = channel
        self.energy_threshold = energy_threshold
        
        self.ffmpeg_process = None
        self.vad = webrtcvad.Vad(VAD_AGGRESSIVENESS)
        self.asr_client = ASRClient(asr_url=self.asr_url, channels=CHANNELS_MONO)
        self.is_running = False
        self.server_thread = None

    def append_result_to_file(self, text):
        try:
            os.makedirs(os.path.dirname(self.result_file), exist_ok=True)
            current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            log_line = f"[{current_time}] {text}\n"
            with open(self.result_file, 'a', encoding='utf-8') as f:
                f.write(log_line)
        except Exception as e:
            print(f"[文件写入错误] {e}")

    def _handle_result(self, text):
        self.append_result_to_file(text)
        if self.on_result_callback:
            self.on_result_callback(text)

    def _extract_channel(self, stereo_frame):
        if self.channel == 'left':
            left_bytes = bytearray()
            for i in range(0, len(stereo_frame), 4):
                left_bytes.extend(stereo_frame[i:i+2])
            return bytes(left_bytes)
        else:
            right_bytes = bytearray()
            for i in range(0, len(stereo_frame), 4):
                right_bytes.extend(stereo_frame[i+2:i+4])
            return bytes(right_bytes)

    def _is_above_energy_threshold(self, pcm_bytes):
        num_samples = len(pcm_bytes) // 2
        samples = struct.unpack(f"<{num_samples}h", pcm_bytes)
        avg_amplitude = sum(abs(s) for s in samples) / num_samples
        return avg_amplitude > self.energy_threshold

    def _server_loop(self):
        cmd = [
            self.ffmpeg_path, "-y", "-listen", "1",
            "-i", f"rtmp://{self.host}:{self.port}/live/stream",
            "-vn", "-acodec", "pcm_s16le", "-ar", str(SAMPLE_RATE),
            "-ac", str(CHANNELS_STEREO), "-f", "s16le", "-"
        ]
        print(f"🚀 服务启动 (立体声模式，使用{self.channel}声道，能量阈值={self.energy_threshold}): rtmp://{self.host}:{self.port}/live/stream")
        
        try:
            self.ffmpeg_process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            audio_buffer = collections.deque()
            silent_frames = 0
            is_speaking = False
            frames_per_second = 1000 // FRAME_DURATION_MS
            silence_threshold_frames = int(SILENCE_THRESHOLD_SEC * frames_per_second)

            while self.is_running:
                stereo_frame = self.ffmpeg_process.stdout.read(FRAME_BYTES_STEREO)
                if len(stereo_frame) < FRAME_BYTES_STEREO:
                    if self.is_running:
                        print("[警告] FFmpeg 输出流中断，尝试重启...")
                        self.ffmpeg_process.terminate()
                        self.ffmpeg_process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                        continue
                    break
                
                channel_data = self._extract_channel(stereo_frame)
                
                if not self._is_above_energy_threshold(channel_data):
                    is_speech = False
                else:
                    is_speech = self.vad.is_speech(channel_data, SAMPLE_RATE)

                if is_speech:
                    audio_buffer.append(channel_data)
                    silent_frames = 0
                    is_speaking = True
                else:
                    if is_speaking:
                        audio_buffer.append(channel_data)
                        silent_frames += 1
                        if silent_frames >= silence_threshold_frames:
                            pcm_data = b''.join(audio_buffer)
                            text = self.asr_client.recognize_audio(pcm_data)
                            if text:
                                print(f"[识别]: {text}")
                                self._handle_result(text)
                            audio_buffer.clear()
                            silent_frames = 0
                            is_speaking = False
        except Exception as e:
            print(f"❌ 错误: {e}")
        finally:
            self.stop()

    def start(self):
        if self.is_running:
            return
        self.is_running = True
        self.server_thread = threading.Thread(target=self._server_loop)
        self.server_thread.start()

    def stop(self):
        self.is_running = False
        if self.ffmpeg_process:
            self.ffmpeg_process.terminate()
            try:
                self.ffmpeg_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.ffmpeg_process.kill()
            self.ffmpeg_process = None
        if self.server_thread and self.server_thread.is_alive():
            self.server_thread.join(timeout=10)
        self.server_thread = None

class ASRGuiApp:
    """GUI 实时显示窗口，顶部固定显示端口、声道和可调能量阈值滑杆"""
    def __init__(self, root, port, channel, energy_threshold):
        self.root = root
        self.port = port
        self.channel = channel
        self.current_threshold = energy_threshold   # 当前阈值，可被滑杆改变
        self.root.title(f"RTMP 实时语音转文字 - 端口:{port} 声道:{channel}")
        self.root.geometry("700x500")  # 稍微加宽以容纳滑杆

        # 顶部信息栏
        self.top_frame = tk.Frame(root, bg="#f0f0f0", relief=tk.RAISED, bd=1)
        self.top_frame.pack(fill=tk.X, padx=5, pady=5)

        # 静态信息
        self.port_label = tk.Label(self.top_frame, text=f"服务端口: {port}", font=("微软雅黑", 10, "bold"), bg="#f0f0f0")
        self.port_label.pack(side=tk.LEFT, padx=10, pady=5)

        self.channel_label = tk.Label(self.top_frame, text=f"使用声道: {channel.upper()}", font=("微软雅黑", 10, "bold"), bg="#f0f0f0", fg="blue")
        self.channel_label.pack(side=tk.LEFT, padx=10, pady=5)

        # 能量阈值滑杆区域（标签 + 滑杆 + 实时数值）
        threshold_frame = tk.Frame(self.top_frame, bg="#f0f0f0")
        threshold_frame.pack(side=tk.LEFT, padx=20, pady=5)
        tk.Label(threshold_frame, text="能量阈值:", font=("微软雅黑", 10), bg="#f0f0f0").pack(side=tk.LEFT)

        self.threshold_slider = tk.Scale(
            threshold_frame, from_=0, to=5000, orient=tk.HORIZONTAL,
            length=200, resolution=1, bg="#f0f0f0",
            command=self.on_threshold_changed
        )
        self.threshold_slider.set(self.current_threshold)
        self.threshold_slider.pack(side=tk.LEFT, padx=5)

        self.threshold_value_label = tk.Label(threshold_frame, text=str(self.current_threshold), width=5, bg="#f0f0f0", font=("微软雅黑", 10))
        self.threshold_value_label.pack(side=tk.LEFT)

        # 状态标签
        self.status_label = tk.Label(self.top_frame, text="状态: 未启动", fg="gray", bg="#f0f0f0")
        self.status_label.pack(side=tk.RIGHT, padx=10, pady=5)

        # 文本显示区域
        self.text_area = scrolledtext.ScrolledText(root, wrap=tk.WORD, font=("微软雅黑", 12))
        self.text_area.pack(padx=10, pady=5, fill=tk.BOTH, expand=True)
        self.text_area.config(state=tk.DISABLED)

        self.server = None

    def on_threshold_changed(self, value):
        """滑杆回调：更新当前阈值，并实时同步给运行中的服务器"""
        new_threshold = int(value)
        self.current_threshold = new_threshold
        self.threshold_value_label.config(text=str(new_threshold))
        if self.server and self.server.is_running:
            self.server.energy_threshold = new_threshold
            # 可选：在日志中提示（但不频繁打印）
            # print(f"[阈值] 实时调整为 {new_threshold}")

    def append_log(self, text):
        current_time = datetime.now().strftime("%H:%M:%S")
        msg = f"[{current_time}] {text}\n"
        self.root.after(0, self._update_text_widget, msg)

    def _update_text_widget(self, msg):
        self.text_area.config(state=tk.NORMAL)
        self.text_area.insert(tk.END, msg)
        self.text_area.see(tk.END)
        self.text_area.config(state=tk.DISABLED)

    def start_server(self):
        if self.server and self.server.is_running:
            return
        # 使用当前的阈值创建服务器
        self.server = RTMPASRServer(
            port=self.port,
            on_result_callback=self.append_log,
            channel=self.channel,
            energy_threshold=self.current_threshold
        )
        self.server.start()
        self.status_label.config(text="状态: 运行中", fg="green")
        self.append_log(f"--- 服务已启动，端口: {self.port}，声道: {self.channel}，能量阈值: {self.current_threshold} ---")

    def on_closing(self):
        if self.server:
            self.server.stop()
        self.root.destroy()
        sys.exit(0)

def run_gui_server(port, channel, energy_threshold):
    root = tk.Tk()
    app = ASRGuiApp(root, port, channel, energy_threshold)
    root.protocol("WM_DELETE_WINDOW", app.on_closing)
    root.after(100, lambda: app.start_server())
    root.mainloop()

def run_cli_server(port, channel, energy_threshold):
    server = RTMPASRServer(port=port, channel=channel, energy_threshold=energy_threshold)
    server.start()
    print(f"CLI模式运行中，使用{channel}声道，能量阈值={energy_threshold}，按 Ctrl+C 停止...")
    try:
        while server.is_running:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[提示] 接收到停止信号，正在退出...")
        server.stop()

def main():
    parser = argparse.ArgumentParser(description="RTMP 实时语音转文字服务 (支持左右声道选择 + 能量阈值过滤)")
    parser.add_argument("-p", "--port", type=int, default=DEFAULT_PORT, help=f"服务端口，默认: {DEFAULT_PORT}")
    parser.add_argument("-m", "--mode", choices=["gui", "cli"], default="gui", help="启动模式：gui/cli，默认gui")
    parser.add_argument("-c", "--channel", choices=["left", "right"], default="left", help="选择使用的声道：left(左声道) 或 right(右声道)，默认left")
    parser.add_argument("-e", "--energy-threshold", type=int, default=DEFAULT_ENERGY_THRESHOLD, 
                        help=f"能量阈值（平均振幅），用于过滤小音量噪声，默认: {DEFAULT_ENERGY_THRESHOLD}。数值越大，远处声音越容易被忽略")
    args = parser.parse_args()

    if args.mode == "gui":
        run_gui_server(port=args.port, channel=args.channel, energy_threshold=args.energy_threshold)
    else:
        run_cli_server(port=args.port, channel=args.channel, energy_threshold=args.energy_threshold)

def signal_handler(sig, frame):
    print("\n[提示] 接收到退出信号，正在停止服务...")
    sys.exit(0)

if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    main()
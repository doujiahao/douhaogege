"""
音频处理器 - RTMP 接收、VAD、断句、封装
"""

import asyncio
import subprocess
import threading
import io
import wave
import time
import struct
import logging
from queue import Queue, Empty
from typing import Callable, Optional
import websockets

import webrtcvad
from .vad_processor import VADProcessor

logger = logging.getLogger(__name__)

# 默认配置
SAMPLE_RATE = 16000
CHANNELS_STEREO = 2
CHANNELS_MONO = 1
FRAME_DURATION_MS = 20
BYTES_PER_SAMPLE = 2
FRAME_SIZE_STEREO = int(SAMPLE_RATE * FRAME_DURATION_MS / 1000 * CHANNELS_STEREO * BYTES_PER_SAMPLE)
FRAMES_PER_SEC = 1000 // FRAME_DURATION_MS


def is_above_energy_threshold(pcm_bytes: bytes, threshold: int) -> bool:
    """
    检测 PCM 16bit 数据的平均振幅是否超过阈值。
    返回 True 表示能量足够（可能是语音），False 表示太安静（视为静音）。

    Args:
        pcm_bytes: PCM 字节数据（16-bit little-endian）
        threshold: 能量阈值（平均振幅）

    Returns:
        bool: 是否超过阈值
    """
    if threshold <= 0:
        return True
    num_samples = len(pcm_bytes) // 2
    if num_samples == 0:
        return False
    samples = struct.unpack(f'<{num_samples}h', pcm_bytes)
    # 计算平均绝对值
    avg_amplitude = sum(abs(s) for s in samples) / num_samples
    return avg_amplitude > threshold


def pcm_to_wav(pcm_data: bytes, sample_rate: int = SAMPLE_RATE,
                channels: int = CHANNELS_MONO, sample_width: int = 2) -> bytes:
    """将 PCM 数据转换为 WAV 格式"""
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_data)
    return buffer.getvalue()


class ChannelSplitter:
    """声道分离器 - 将立体声 PCM 数据分离为左右声道"""

    @staticmethod
    def split_stereo_frame(stereo_frame: bytes) -> tuple[bytes, bytes]:
        """
        将立体声帧拆分为左右声道独立的 PCM 字节串（每个声道单独输出）
        PCM格式：每个采样点2字节，立体声格式为 L R L R ...

        Args:
            stereo_frame: 立体声帧数据

        Returns:
            (left_channel_bytes, right_channel_bytes)
        """
        left_channel = bytearray()
        right_channel = bytearray()

        for i in range(0, len(stereo_frame), 4):  # 4字节 = 左2字节 + 右2字节
            if i + 3 < len(stereo_frame):
                left_channel.extend(stereo_frame[i:i+2])     # 左声道样本
                right_channel.extend(stereo_frame[i+2:i+4])  # 右声道样本

        return bytes(left_channel), bytes(right_channel)

    @staticmethod
    def split_stereo_data(stereo_data: bytes, bytes_per_sample: int = 2) -> tuple[bytes, bytes]:
        """
        通用的立体声数据分离方法

        Args:
            stereo_data: 立体声PCM数据
            bytes_per_sample: 每个样本的字节数（通常为2，即16-bit）

        Returns:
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


class RTMPReceiver:
    """RTMP 接收器"""

    def __init__(self, port: int, host: str = "0.0.0.0", ffmpeg_path: str = "ffmpeg"):
        self.port = port
        self.host = host
        self.ffmpeg_path = ffmpeg_path
        self.process: Optional[subprocess.Popen] = None
        self.queue = Queue(maxsize=100)
        self.is_running = False

    def start(self):
        """启动 RTMP 接收"""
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

        logger.info(f"RTMP 接收启动: rtmp://{self.host}:{self.port}/live/stream")

        def _read_loop():
            try:
                self.process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE
                )

                # 读取 stderr 用于调试
                def _read_stderr():
                    while self.is_running and self.process.poll() is None:
                        try:
                            line = self.process.stderr.readline()
                            if line:
                                logger.debug(f"[FFmpeg] {line.decode('utf-8', errors='ignore').strip()}")
                        except:
                            break

                threading.Thread(target=_read_stderr, daemon=True).start()

                # 读取音频数据
                while self.is_running:
                    stereo_frame = self.process.stdout.read(FRAME_SIZE_STEREO)
                    if len(stereo_frame) < FRAME_SIZE_STEREO:
                        if self.is_running:
                            logger.warning("FFmpeg 输出中断")
                            self.process.terminate()
                            self.process = subprocess.Popen(
                                cmd,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE
                            )
                            threading.Thread(target=_read_stderr, daemon=True).start()
                            continue
                        break

                    self.queue.put(stereo_frame)

            except Exception as e:
                logger.error(f"RTMP 接收错误: {e}")
            finally:
                if self.process:
                    self.process.terminate()

        threading.Thread(target=_read_loop, daemon=True).start()

    def stop(self):
        """停止接收"""
        self.is_running = False
        if self.process:
            self.process.terminate()

    def get_frame(self, timeout: float = 0.1) -> Optional[bytes]:
        """获取一帧数据"""
        try:
            return self.queue.get(timeout=timeout)
        except Empty:
            return None

    @staticmethod
    def split_stereo(stereo_frame: bytes) -> tuple[bytes, bytes]:
        """
        将立体声拆分为左右声道
        使用 ChannelSplitter 进行分离（封装后更清晰）
        """
        return ChannelSplitter.split_stereo_frame(stereo_frame)


class AudioProcessor:
    """音频处理器 - RTMP接收 + VAD + 封装"""

    def __init__(self, rtmp_port: int, ws_port: int, call_id: str,
                 phone_number: str, config: dict = None):
        """
        Args:
            rtmp_port: RTMP 接收端口
            ws_port: WebSocket 服务端口
            call_id: 通话ID

            phone_number: 电话号码
            config: 配置字典
        """
        self.rtmp_port = rtmp_port
        self.ws_port = ws_port
        self.call_id = call_id
        self.phone_number = phone_number
        self.config = config or {}

        # 配置参数
        self.energy_threshold = self.config.get('energy_threshold', 600)  # 向后兼容
        self.energy_threshold_left = self.config.get('energy_threshold_left', 600)   # 左声道阈值
        self.energy_threshold_right = self.config.get('energy_threshold_right', 600) # 右声道阈值
        self.silence_timeout = self.config.get('silence_timeout', 1.5)
        self.vad_aggressiveness = self.config.get('vad_aggressiveness', 3)
        self.max_speech_sec = self.config.get('max_speech_sec', 10.0)

        # 计算阈值
        self.silence_frames_threshold = int(self.silence_timeout * FRAMES_PER_SEC)
        self.max_speech_frames = int(self.max_speech_sec * FRAMES_PER_SEC)

        # RTMP 接收器
        self.receiver = RTMPReceiver(rtmp_port)

        # VAD 处理器（左右声道独立）
        self.vad_left = VADProcessor(self.vad_aggressiveness)
        self.vad_right = VADProcessor(self.vad_aggressiveness)

        # WebSocket 客户端集合
        self.ws_clients = set()
        self.sequence_number = 0
        self.is_running = False

        # 回调函数
        self.on_speech_segment: Optional[Callable] = None
        self.on_client_change: Optional[Callable] = None

    def set_energy_threshold(self, threshold: int, channel: str = 'both'):
        """
        设置能量阈值

        Args:
            threshold: 阈值
            channel: 'both' (左右声道), 'left' (左声道), 'right' (右声道)
        """
        if channel == 'both' or channel == 'left':
            self.energy_threshold_left = threshold
            self.energy_threshold = threshold  # 更新默认值用于兼容
        if channel == 'both' or channel == 'right':
            self.energy_threshold_right = threshold

        if channel == 'both':
            logger.info(f"能量阈值已更新（左右声道）: {threshold}")
        elif channel == 'left':
            logger.info(f"左声道能量阈值已更新: {threshold}")
        elif channel == 'right':
            logger.info(f"右声道能量阈值已更新: {threshold}")

    def set_silence_timeout(self, timeout: float):
        """设置静音超时（秒）"""
        self.silence_timeout = timeout
        self.silence_frames_threshold = int(timeout * FRAMES_PER_SEC)
        logger.info(f"静音超时已更新: {timeout}s")

    def set_vad_aggressiveness(self, level: int):
        """设置 VAD 级别"""
        self.vad_aggressiveness = level
        self.vad_left.set_aggressiveness(level)
        self.vad_right.set_aggressiveness(level)
        logger.info(f"VAD 级别已更新: {level}")

    async def start_websocket(self):
        """启动 WebSocket 服务"""
        self.is_running = True

        async def handler(websocket):
            self.ws_clients.add(websocket)
            if self.on_client_change:
                await self.on_client_change(len(self.ws_clients))

            logger.info(f"WebSocket 客户端连接: {websocket.remote_address}")

            try:
                while True:
                    await websocket.recv()
            except websockets.exceptions.ConnectionClosed:
                pass
            finally:
                self.ws_clients.discard(websocket)
                if self.on_client_change:
                    await self.on_client_change(len(self.ws_clients))
                logger.info(f"WebSocket 客户端断开: {websocket.remote_address}")

        logger.info(f"WebSocket 服务启动: ws://0.0.0.0:{self.ws_port}")
        async with websockets.serve(handler, "0.0.0.0", self.ws_port,
                                  max_queue=128, ping_interval=20, ping_timeout=20):
            await self.process_audio()

    async def process_audio(self):
        """音频处理主循环"""
        while self.is_running:
            frame_data = self.receiver.get_frame(timeout=0.02)
            if frame_data is None:
                # 无数据时检查超时
                self._check_timeout('left')
                self._check_timeout('right')
                await asyncio.sleep(0.001)
                continue

            left_pcm, right_pcm = RTMPReceiver.split_stereo(frame_data)

            # 处理左声道（customer） - 使用左声道独立能量阈值
            result_left = self.vad_left.process_frame(
                left_pcm,
                energy_threshold=self.energy_threshold_left,
                silence_threshold_frames=self.silence_frames_threshold,
                max_frames=self.max_speech_frames
            )
            if result_left:
                await self._send_segment(result_left, 'customer')

            # 处理右声道（agent） - 使用右声道独立能量阈值
            result_right = self.vad_right.process_frame(
                right_pcm,
                energy_threshold=self.energy_threshold_right,
                silence_threshold_frames=self.silence_frames_threshold,
                max_frames=self.max_speech_frames
            )
            if result_right:
                await self._send_segment(result_right, 'agent')

    def _check_timeout(self, channel: str):
        """检查声道超时"""
        vad = self.vad_left if channel == 'left' else self.vad_right
        if vad.is_speaking and (vad.speech_frame_count >= self.max_speech_frames or
                                     vad.silence_frames >= self.silence_frames_threshold):
            result = {
                'data': bytes(vad.speech_buffer),
                'is_last': True,
                'frame_count': vad.speech_frame_count
            }
            vad.reset()
            asyncio.create_task(self._send_segment(result, 'customer' if channel == 'left' else 'agent'))

    async def _send_segment(self, segment: dict, speaker_role: str):
        """发送语音段"""
        if not segment['data']:
            return

        self.sequence_number += 1

        # 封装 Protobuf
        try:
            import audio_frame_pb2
            frame = audio_frame_pb2.AudioFrame()
            frame.call_id = self.call_id
            frame.speaker_id = self.phone_number
            frame.speaker_name = self.phone_number
            frame.speaker_role = speaker_role
            frame.language = "zh"
            frame.is_last = segment['is_last']
            frame.sequence_number = self.sequence_number
            frame.audio_data = pcm_to_wav(segment['data'])
            frame.sample_rate = SAMPLE_RATE
            frame.duration_ms = int(len(segment['data']) / 2 / SAMPLE_RATE * 1000)

            serialized = frame.SerializeToString()

            # 发送给 WebSocket 客户端
            if self.ws_clients:
                dead_clients = set()
                for ws in self.ws_clients:
                    try:
                        await ws.send(serialized)
                    except Exception:
                        dead_clients.add(ws)

                self.ws_clients.difference_update(dead_clients)

            # 回调给上层
            if self.on_speech_segment:
                await self.on_speech_segment({
                    'call_id': self.call_id,
                    'speaker_role': speaker_role,
                    'sequence': self.sequence_number,
                    'is_last': segment['is_last'],
                    'data': serialized
                })

        except ImportError:
            logger.warning("未找到 audio_frame_pb2，跳过 Protobuf 封装")

    def start(self):
        """启动所有服务"""
        # 启动 RTMP 接收
        self.receiver.start()

        # 启动 WebSocket 服务
        asyncio.run(self.start_websocket())

    def stop(self):
        """停止所有服务"""
        self.is_running = False
        self.receiver.stop()
        logger.info(f"音频处理器已停止: {self.call_id}")

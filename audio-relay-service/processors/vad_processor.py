"""
VAD 处理器 - WebRTC VAD 语音检测
"""

import webrtcvad
import logging
from typing import Callable, Optional
import asyncio

logger = logging.getLogger(__name__)


class VADProcessor:
    """基于 webrtcvad 的语音检测处理器"""

    def __init__(self, aggressiveness: int = 3, sample_rate: int = 16000):
        """
        Args:
            aggressiveness: VAD 级别 0-3，数值越高对静音越敏感
            sample_rate: 采样率，默认 16000
        """
        self.vad = webrtcvad.Vad(aggressiveness)
        self.sample_rate = sample_rate
        self.is_speaking = False
        self.speech_buffer = bytearray()
        self.silence_frames = 0
        self.speech_frame_count = 0
        self.on_speech_segment: Optional[Callable] = None
        self.on_silence_detected: Optional[Callable] = None

    def set_aggressiveness(self, level: int):
        """动态设置 VAD 级别"""
        if 0 <= level <= 3:
            self.vad = webrtcvad.Vad(level)
            logger.info(f"VAD 级别已调整为: {level}")

    def is_speech(self, pcm_data: bytes) -> bool:
        """检测 PCM 数据是否为语音"""
        try:
            return self.vad.is_speech(pcm_data, self.sample_rate)
        except Exception as e:
            logger.error(f"VAD 检测错误: {e}")
            return False

    def reset(self):
        """重置状态"""
        self.is_speaking = False
        self.speech_buffer = bytearray()
        self.silence_frames = 0
        self.speech_frame_count = 0

    def process_frame(self, pcm_data: bytes, energy_threshold: int = 0,
                   silence_threshold_frames: int = 75, max_frames: int = 500):
        """
        处理单个音频帧

        Args:
            pcm_data: PCM 音频数据
            energy_threshold: 能量阈值，过滤
            silence_threshold_frames: 静音帧阈值
            max_frames: 最大帧数

        Returns:
            dict or None: 当语音段完成时返回 {'data': bytes, 'is_last': bool}
        """
        # 能量过滤
        if energy_threshold > 0:
            avg_amplitude = sum(abs((int.from_bytes(pcm_data[i:i+2], 'little', signed=True)))
                                    for i in range(0, len(pcm_data), 2)) // (len(pcm_data) // 2)
            if avg_amplitude < energy_threshold:
                energy_ok = False
            else:
                energy_ok = True
        else:
            energy_ok = True

        # VAD 检测
        is_speech = energy_ok and self.is_speech(pcm_data)

        # 处理语音
        if is_speech:
            self.speech_buffer.extend(pcm_data)
            self.speech_frame_count += 1
            self.silence_frames = 0

            if not self.is_speaking:
                self.is_speaking = True
                if self.on_silence_detected:
                    self.on_silence_detected(False)  # 语音开始

            # 达到最大长度，强制结束
            if self.speech_frame_count >= max_frames:
                result = {
                    'data': bytes(self.speech_buffer),
                    'is_last': True,
                    'frame_count': self.speech_frame_count
                }
                self.reset()
                return result

        # 静音处理
        else:
            if self.is_speaking:
                self.silence_frames += 1

                # 达到静音阈值，结束当前语音段
                if self.silence_frames >= silence_threshold_frames:
                    if self.speech_frame_count > 0:
                        result = {
                            'data': bytes(self.speech_buffer),
                            'is_last': True,
                            'frame_count': self.speech_frame_count
                        }
                        self.reset()
                        return result
                    else:
                        self.is_speaking = False
                        if self.on_silence_detected:
                            self.on_silence_detected(True)  # 真正的静音

        return None

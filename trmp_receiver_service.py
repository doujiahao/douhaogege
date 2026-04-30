#!/usr/bin/env python3
"""
TRMP 接收服务脚本 - 增强版，支持详细格式解析
接收 TRMP/RTMP 音频流，自动检测并解析音频格式
"""

import subprocess
import threading
import logging
import struct
import io
import wave
import argparse
import time
import sys
import os
import json
from typing import Optional, Callable, Dict, Any
from queue import Queue

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# 默认配置
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 41234
DEFAULT_FFMPEG_PATH = "ffmpeg"
SAMPLE_RATE = 16000
CHANNELS_STEREO = 2
CHANNELS_MONO = 1
BYTES_PER_SAMPLE = 2
FRAME_DURATION_MS = 20
FRAME_SIZE_STEREO = int(SAMPLE_RATE * FRAME_DURATION_MS / 1000 * CHANNELS_STEREO * BYTES_PER_SAMPLE)

class FormatDetector:
    """格式自动识别器"""

    @staticmethod
    def detect_format(data: bytes) -> str:
        """自动检测音频格式"""
        if not data:
            return 'unknown'

        # 检测 WAV 格式
        if len(data) >= 12 and data[:4] == b'RIFF' and data[8:12] == b'WAVE':
            return 'wav'

        # 检测 MP3 格式 (ID3 标签)
        if len(data) > 3 and data[:3] in (b'ID3', b'ID3\x03'):
            return 'mp3'

        # 检测 AAC 格式 (ADTS 头)
        if len(data) >= 7 and data[0] == 0xFF and (data[1] & 0xF0) == 0xF0:
            # 基本的ADTS头检查
            return 'aac'

        # 检测 PCM 格式 - 更严格的检查
        try:
            # 需要足够的数据量，并且是2字节的倍数（16-bit PCM）
            if len(data) >= 20 and len(data) % 2 == 0:
                bytes_per_sample = 2  # 假设16-bit PCM
                num_samples = len(data) // bytes_per_sample
                # 可选：检查样本值是否在合理范围内
                # 这里我们简单要求至少有10个样本
                if num_samples >= 10:
                    return 'pcm'
        except:
            pass

        return 'unknown'

    @staticmethod
    def get_format_details(data: bytes, format_type: str) -> dict:
        """获取格式详细信息（兼容旧版）"""
        details = {}

        if format_type == 'wav':
            try:
                with io.BytesIO(data) as f:
                    with wave.open(f, 'rb') as wf:
                        details['sample_rate'] = wf.getframerate()
                        details['channels'] = wf.getnchannels()
                        details['sample_width'] = wf.getsampwidth()
                        details['duration'] = wf.getnframes() / wf.getframerate()
            except:
                pass

        return details

class FormatParser:
    """格式解析器（来自 format_parser.py）"""

    @staticmethod
    def parse_wav(data: bytes) -> Dict[str, Any]:
        """解析 WAV 格式"""
        try:
            with io.BytesIO(data) as f:
                with wave.open(f, 'rb') as wf:
                    return {
                        'format': 'wav',
                        'sample_rate': wf.getframerate(),
                        'channels': wf.getnchannels(),
                        'sample_width': wf.getsampwidth(),
                        'n_frames': wf.getnframes(),
                        'duration': wf.getnframes() / wf.getframerate(),
                        'compression_type': wf.getcomptype(),
                        'compression_name': wf.getcompname()
                    }
        except Exception as e:
            return {'error': f'Failed to parse WAV: {str(e)}'}

    @staticmethod
    def parse_mp3(data: bytes) -> Dict[str, Any]:
        """解析 MP3 格式"""
        try:
            # 检查 ID3 标签
            if data[:3] == b'ID3':
                version = data[3]
                revision = data[4]
                flags = data[5]
                size = struct.unpack('>I', data[6:10])[0]
                return {
                    'format': 'mp3',
                    'id3_version': f'2.{version}.{revision}',
                    'flags': flags,
                    'tag_size': size
                }
            return {'format': 'mp3', 'note': 'No ID3 tag'}
        except Exception as e:
            return {'error': f'Failed to parse MP3: {str(e)}'}

    @staticmethod
    def parse_aac(data: bytes) -> Dict[str, Any]:
        """解析 AAC 格式"""
        try:
            # 检查 ADTS 头
            if len(data) > 7 and (data[0] == 0xFF and (data[1] & 0xF0) == 0xF0):
                header = data[:7]
                protection_absent = (header[1] >> 0) & 0x01
                profile = (header[2] >> 3) & 0x1F
                sample_rate_index = (header[2] >> 0) & 0x07
                channel_config = (header[3] >> 3) & 0x0F

                sample_rates = [96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350]
                sample_rate = sample_rates[sample_rate_index] if sample_rate_index < len(sample_rates) else 0

                return {
                    'format': 'aac',
                    'profile': profile,
                    'sample_rate': sample_rate,
                    'channels': channel_config,
                    'protection_absent': protection_absent
                }
            return {'format': 'aac', 'note': 'No ADTS header'}
        except Exception as e:
            return {'error': f'Failed to parse AAC: {str(e)}'}

    @staticmethod
    def parse_pcm(data: bytes, sample_rate: int = 16000, channels: int = 1) -> Dict[str, Any]:
        """解析 PCM 格式"""
        try:
            bytes_per_sample = 2  # 16-bit
            num_samples = len(data) // bytes_per_sample
            duration = num_samples / sample_rate

            return {
                'format': 'pcm',
                'sample_rate': sample_rate,
                'channels': channels,
                'sample_width': bytes_per_sample,
                'num_samples': num_samples,
                'duration': duration
            }
        except Exception as e:
            return {'error': f'Failed to parse PCM: {str(e)}'}

    @staticmethod
    def parse(data: bytes, format_type: str) -> Dict[str, Any]:
        """通用解析方法"""
        parsers = {
            'wav': FormatParser.parse_wav,
            'mp3': FormatParser.parse_mp3,
            'aac': FormatParser.parse_aac,
            'pcm': FormatParser.parse_pcm
        }

        if format_type in parsers:
            return parsers[format_type](data)
        return {'error': f'Unsupported format: {format_type}'}

class EnhancedFormatParser:
    """增强格式解析器，整合检测和解析"""

    def __init__(self):
        self.detector = FormatDetector()
        self.parser = FormatParser()

    def detect_and_parse(self, data: bytes) -> Dict[str, Any]:
        """检测并解析格式"""
        if not data:
            return {'error': 'Empty data'}

        # 检测格式
        format_type = self.detector.detect_format(data)

        # 解析格式
        if format_type != 'unknown':
            result = self.parser.parse(data, format_type)
            result['detected_format'] = format_type
            result['data_size'] = len(data)
            return result
        else:
            return {'error': 'Unknown format', 'data_size': len(data)}

    def parse_with_format(self, data: bytes, format_type: str) -> Dict[str, Any]:
        """使用指定格式解析"""
        result = self.parser.parse(data, format_type)
        if 'error' not in result:
            result['data_size'] = len(data)
        return result

class TRMPReceiverService:
    """TRMP 接收服务（增强版）"""

    def __init__(self, port: int = DEFAULT_PORT, host: str = DEFAULT_HOST,
                 ffmpeg_path: str = DEFAULT_FFMPEG_PATH,
                 on_audio_received: Optional[Callable[[bytes, Dict[str, Any]], None]] = None,
                 save_audio: bool = False,
                 output_dir: str = "./audio_output",
                 decode_mode: str = "pcm",
                 sample_rate: int = 44100,
                 channels: int = 2,
                 save_full_recording: bool = True):
        self.port = port
        self.host = host
        self.ffmpeg_path = ffmpeg_path
        self.on_audio_received = on_audio_received
        self.save_audio = save_audio
        self.output_dir = output_dir
        self.decode_mode = decode_mode
        self.sample_rate = sample_rate
        self.channels = channels
        self.save_full_recording = save_full_recording

        self.process: Optional[subprocess.Popen] = None
        self.is_running = False
        self.queue = Queue(maxsize=100)
        self.parser = EnhancedFormatParser()

        # 声道数据累积
        self.left_channel_data = bytearray()
        self.right_channel_data = bytearray()

        # 创建输出目录
        if self.save_audio or self.save_full_recording:
            os.makedirs(self.output_dir, exist_ok=True)

    def start(self):
        """启动 TRMP 接收服务"""
        if self.is_running:
            return

        self.is_running = True

        # FFmpeg 命令行 - 根据解码模式构建
        if self.decode_mode == "raw":
            # 原始模式：直接复制编码数据
            cmd = [
                self.ffmpeg_path, "-y", "-listen", "1", "-timeout", "5000000",
                "-i", f"rtmp://{self.host}:{self.port}/live/stream",
                "-vn", "-acodec", "copy", "-f", "data", "-"
            ]
            logger.info(f"解码模式: raw (原始编码数据)")
        else:
            # PCM模式：解码为PCM
            cmd = [
                self.ffmpeg_path, "-y", "-listen", "1", "-timeout", "5000000",
                "-i", f"rtmp://{self.host}:{self.port}/live/stream",
                "-vn", "-acodec", "pcm_s16le", "-ar", str(self.sample_rate),
                "-ac", str(self.channels), "-f", "s16le", "-"
            ]
            logger.info(f"解码模式: pcm (采样率: {self.sample_rate}Hz, 声道: {self.channels})")

        logger.info(f"🚀 TRMP 接收服务启动: rtmp://{self.host}:{self.port}/live/stream")
        logger.info(f"保存音频: {self.save_audio}, 输出目录: {self.output_dir}")

        def _read_loop():
            try:
                self.process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE
                )

                # 读取 stderr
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
                buffer = bytearray()
                chunk_count = 0
                while self.is_running:
                    chunk = self.process.stdout.read(4096)
                    if not chunk:
                        if self.is_running:
                            logger.warning("FFmpeg 输出中断，尝试重启...")
                            self.process.terminate()
                            self.process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                        break

                    buffer.extend(chunk)
                    chunk_count += 1

                    # 每收到一定量的数据处理
                    if len(buffer) > 1024:
                        result = None
                        format_type = "unknown"

                        if self.decode_mode == "pcm":
                            # PCM模式：直接创建PCM格式结果
                            result = self.parser.parser.parse_pcm(buffer, sample_rate=self.sample_rate, channels=self.channels)
                            result['detected_format'] = 'pcm'
                            result['data_size'] = len(buffer)
                            format_type = 'pcm'
                        else:
                            # RAW模式：尝试检测并解析格式
                            result = self.parser.detect_and_parse(buffer)
                            if 'error' not in result:
                                format_type = result.get('detected_format', 'unknown')

                        if result and 'error' not in result:
                            logger.info(f"✅ 检测到格式: {format_type}")
                            logger.info(f"📊 格式详情: {result}")

                            # 分离并累积声道数据（仅PCM格式且启用完整录音保存）
                            if self.save_full_recording and format_type == 'pcm':
                                left_data, right_data = self._split_channels(buffer)
                                self.left_channel_data.extend(left_data)
                                self.right_channel_data.extend(right_data)

                            # 保存音频文件
                            if self.save_audio:
                                self._save_audio(buffer, format_type, result)

                            # 回调通知
                            if self.on_audio_received:
                                self.on_audio_received(buffer, result)

                            # 清空缓冲区
                            buffer = bytearray()
                        else:
                            # 如果无法识别，继续累积数据
                            if len(buffer) > 65536:  # 最大缓冲区 64KB
                                error_msg = result.get('error', 'Unknown error') if result else 'No result'
                                logger.warning(f"无法识别格式，缓冲区已满: {error_msg}")
                                buffer = bytearray()

            except Exception as e:
                logger.error(f"服务异常: {e}")
            finally:
                self.stop()

        threading.Thread(target=_read_loop, daemon=True).start()

    def _split_channels(self, pcm_data: bytes) -> tuple[bytes, bytes]:
        """分离立体声PCM数据的左右声道"""
        if self.channels != 2:
            # 单声道数据，左右声道相同
            return pcm_data, pcm_data

        # 立体声PCM：每个样本2字节，交错存储 L R L R ...
        left_channel = bytearray()
        right_channel = bytearray()

        for i in range(0, len(pcm_data), 4):  # 4字节 = 左2字节 + 右2字节
            if i + 3 < len(pcm_data):
                left_channel.extend(pcm_data[i:i+2])    # 左声道样本
                right_channel.extend(pcm_data[i+2:i+4]) # 右声道样本

        return bytes(left_channel), bytes(right_channel)

    def _save_channel_as_wav(self, channel_data: bytes, channel_name: str,
                            sample_rate: int, channels: int = 1):
        """保存声道数据为WAV文件"""
        try:
            timestamp = time.strftime("%Y%m%d_%H%M%S")
            filename = f"channel_{channel_name}_{timestamp}.wav"
            filepath = os.path.join(self.output_dir, filename)

            with wave.open(filepath, 'wb') as wf:
                wf.setnchannels(channels)  # 单声道
                wf.setsampwidth(2)         # 16-bit
                wf.setframerate(sample_rate)
                wf.writeframes(channel_data)

            logger.info(f"💾 {channel_name}声道已保存: {filepath} ({len(channel_data)} 字节)")
            return filepath
        except Exception as e:
            logger.error(f"保存{channel_name}声道失败: {e}")
            return None

    def _save_audio(self, data: bytes, format_type: str, info: Dict[str, Any]):
        """保存音频文件"""
        try:
            timestamp = time.strftime("%Y%m%d_%H%M%S")
            filename = f"audio_{timestamp}_{format_type}"

            # 根据格式添加扩展名
            if format_type == 'wav':
                filename += '.wav'
            elif format_type == 'mp3':
                filename += '.mp3'
            elif format_type == 'aac':
                filename += '.aac'
            elif format_type == 'pcm':
                filename += '.pcm'
            else:
                filename += '.bin'

            filepath = os.path.join(self.output_dir, filename)

            with open(filepath, 'wb') as f:
                f.write(data)

            logger.info(f"💾 音频已保存: {filepath} ({len(data)} 字节)")

            # 保存格式信息
            infofile = filepath + '.json'
            import json
            with open(infofile, 'w', encoding='utf-8') as f:
                json.dump(info, f, ensure_ascii=False, indent=2)

        except Exception as e:
            logger.error(f"保存音频失败: {e}")

    def stop(self):
        """停止服务"""
        self.is_running = False
        if self.process:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
            self.process = None

        # 保存完整的左右声道录音
        if self.save_full_recording:
            if self.left_channel_data or self.right_channel_data:
                logger.info("💾 正在保存完整声道录音...")

                # 保存左声道
                if self.left_channel_data:
                    left_file = self._save_channel_as_wav(
                        bytes(self.left_channel_data),
                        "left",
                        self.sample_rate,
                        1  # 单声道
                    )

                # 保存右声道
                if self.right_channel_data:
                    right_file = self._save_channel_as_wav(
                        bytes(self.right_channel_data),
                        "right",
                        self.sample_rate,
                        1  # 单声道
                    )

                logger.info(f"✅ 完整声道录音已保存: 左声道={len(self.left_channel_data)}字节, 右声道={len(self.right_channel_data)}字节")

            # 清空声道数据
            self.left_channel_data = bytearray()
            self.right_channel_data = bytearray()

        logger.info("🛑 TRMP 接收服务已停止")

def main():
    """主函数"""
    parser = argparse.ArgumentParser(description="TRMP 接收服务 (增强版，支持详细格式解析)")
    parser.add_argument("-p", "--port", type=int, default=DEFAULT_PORT, help=f"服务端口 (默认: {DEFAULT_PORT})")
    parser.add_argument("-H", "--host", type=str, default=DEFAULT_HOST, help=f"监听主机 (默认: {DEFAULT_HOST})")
    parser.add_argument("--ffmpeg-path", type=str, default=DEFAULT_FFMPEG_PATH, help=f"FFmpeg 路径 (默认: {DEFAULT_FFMPEG_PATH})")
    parser.add_argument("--save-audio", action="store_true", help="保存接收到的音频文件")
    parser.add_argument("--output-dir", type=str, default="./audio_output", help="音频输出目录 (默认: ./audio_output)")
    parser.add_argument("--decode-mode", type=str, choices=["raw", "pcm"], default="pcm",
                       help="解码模式: raw(原始编码数据) 或 pcm(解码为PCM，默认)")
    parser.add_argument("--sample-rate", type=int, default=44100,
                       help="PCM解码模式下的采样率 (默认: 44100，匹配FreeSWITCH推流)")
    parser.add_argument("--channels", type=int, default=2,
                       help="PCM解码模式下的声道数 (默认: 2，立体声)")
    parser.add_argument("--no-save-full-recording", action="store_false", dest="save_full_recording",
                       help="禁用保存完整左右声道录音（默认启用）")
    parser.add_argument("--debug", action="store_true", help="启用调试日志")

    args = parser.parse_args()

    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)
        logger.setLevel(logging.DEBUG)

    def on_audio_callback(data: bytes, info: Dict[str, Any]):
        """音频接收回调函数"""
        format_type = info.get('detected_format', 'unknown')
        size = len(data)
        logger.info(f"🎵 接收到音频: {format_type}, {size} 字节")
        logger.info(f"详细信息: {info}")

    # 创建并启动服务
    receiver = TRMPReceiverService(
        port=args.port,
        host=args.host,
        ffmpeg_path=args.ffmpeg_path,
        on_audio_received=on_audio_callback,
        save_audio=args.save_audio,
        output_dir=args.output_dir,
        decode_mode=args.decode_mode,
        sample_rate=args.sample_rate,
        channels=args.channels,
        save_full_recording=args.save_full_recording
    )

    receiver.start()

    logger.info("服务已启动，按 Ctrl+C 停止...")

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("接收到停止信号...")
        receiver.stop()
        sys.exit(0)

if __name__ == "__main__":
    main()
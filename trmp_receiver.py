#!/usr/bin/env python3
"""
TRMP 接收服务 - 支持格式自动识别
"""

import subprocess
import threading
import logging
import struct
import io
import wave
from typing import Optional, Callable
from queue import Queue

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# 默认配置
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
        # 检测 WAV 格式
        if len(data) > 4 and data[:4] == b'RIFF' and data[8:12] == b'WAVE':
            return 'wav'
        
        # 检测 MP3 格式 (ID3 标签)
        if len(data) > 3 and data[:3] in (b'ID3', b'ID3\x03'):
            return 'mp3'
        
        # 检测 AAC 格式 (ADTS 头)
        if len(data) > 7 and (data[0] == 0xFF and (data[1] & 0xF0) == 0xF0):
            return 'aac'
        
        # 检测 PCM 格式 (通过采样率和声道数)
        try:
            # 尝试解析为 PCM 并检查是否合理
            num_samples = len(data) // BYTES_PER_SAMPLE
            if num_samples > 0:
                return 'pcm'
        except:
            pass
        
        return 'unknown'
    
    @staticmethod
    def get_format_details(data: bytes, format_type: str) -> dict:
        """获取格式详细信息"""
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

class TRMPReceiver:
    """TRMP 接收服务"""
    
    def __init__(self, port: int = 41234, host: str = "0.0.0.0", 
                 ffmpeg_path: str = "ffmpeg",
                 on_audio_received: Optional[Callable[[bytes, dict], None]] = None):
        self.port = port
        self.host = host
        self.ffmpeg_path = ffmpeg_path
        self.on_audio_received = on_audio_received
        self.process: Optional[subprocess.Popen] = None
        self.is_running = False
        self.queue = Queue(maxsize=100)
        self.detector = FormatDetector()
    
    def start(self):
        """启动 TRMP 接收服务"""
        if self.is_running:
            return
        
        self.is_running = True
        
        # FFmpeg 命令行
        cmd = [
            self.ffmpeg_path, "-y", "-listen", "1", "-timeout", "5000000",
            "-i", f"rtmp://{self.host}:{self.port}/live/stream",
            "-vn", "-acodec", "copy", "-f", "data", "-"
        ]
        
        logger.info(f"🚀 TRMP 服务启动: rtmp://{self.host}:{self.port}/live/stream")
        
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
                while self.is_running:
                    chunk = self.process.stdout.read(4096)
                    if not chunk:
                        if self.is_running:
                            logger.warning("FFmpeg 输出中断，尝试重启...")
                            self.process.terminate()
                            self.process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                        break
                    
                    buffer.extend(chunk)
                    
                    # 尝试检测格式
                    if len(buffer) > 1024:
                        format_type = self.detector.detect_format(buffer)
                        if format_type != 'unknown':
                            details = self.detector.get_format_details(buffer, format_type)
                            logger.info(f"✅ 检测到格式: {format_type} | 详细信息: {details}")
                            
                            if self.on_audio_received:
                                self.on_audio_received(buffer, {"format": format_type, "details": details})
                            
                            buffer = bytearray()
                            
            except Exception as e:
                logger.error(f"服务异常: {e}")
            finally:
                self.stop()
        
        threading.Thread(target=_read_loop, daemon=True).start()
    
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
        logger.info("🛑 TRMP 服务已停止")

def main():
    """主函数"""
    import argparse
    
    parser = argparse.ArgumentParser(description="TRMP 接收服务 (支持格式自动识别)")
    parser.add_argument("-p", "--port", type=int, default=41234, help="服务端口")
    parser.add_argument("--ffmpeg-path", type=str, default="ffmpeg", help="FFmpeg 路径")
    
    args = parser.parse_args()
    
    def on_audio(data: bytes, info: dict):
        logger.info(f"接收到音频数据: {len(data)} 字节 | 格式: {info['format']}")
    
    receiver = TRMPReceiver(port=args.port, ffmpeg_path=args.ffmpeg_path, on_audio_received=on_audio)
    receiver.start()
    
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        receiver.stop()

if __name__ == "__main__":
    main()
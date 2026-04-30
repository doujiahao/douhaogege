#!/usr/bin/env python3
"""
格式解析模块 - 支持多种音频格式解析
"""

import struct
import io
import wave
from typing import Dict, Any

class FormatParser:
    """格式解析器"""
    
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

# 示例用法
if __name__ == '__main__':
    # 测试解析 WAV
    with open('test.wav', 'rb') as f:
        wav_data = f.read()
    print(FormatParser.parse_wav(wav_data))
    
    # 测试解析 PCM
    pcm_data = b'\x00\x00\x01\x00\x02\x00'
    print(FormatParser.parse_pcm(pcm_data))
#!/usr/bin/env python3
"""
TRMP 接收服务主程序
"""

import logging
import argparse
from trmp_receiver import TRMPReceiver
from format_parser import FormatParser

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

def on_audio_received(data: bytes, info: dict):
    """音频数据接收回调"""
    format_type = info['format']
    details = info['details']
    
    logger.info(f"📥 接收到音频: 格式={format_type}, 大小={len(data)}字节")
    logger.info(f"📊 格式详情: {details}")
    
    # 解析详细信息
    parser_result = FormatParser.parse(data, format_type)
    logger.info(f"🔍 解析结果: {parser_result}")

def main():
    """主函数"""
    parser = argparse.ArgumentParser(description="TRMP 接收服务 (支持格式自动识别)")
    parser.add_argument("-p", "--port", type=int, default=41234, help="服务端口")
    parser.add_argument("--ffmpeg-path", type=str, default="ffmpeg", help="FFmpeg 路径")
    
    args = parser.parse_args()
    
    # 创建并启动 TRMP 服务
    receiver = TRMPReceiver(
        port=args.port,
        ffmpeg_path=args.ffmpeg_path,
        on_audio_received=on_audio_received
    )
    receiver.start()
    
    try:
        # 保持服务运行
        while True:
            input("按 Ctrl+C 停止服务...\n")
    except KeyboardInterrupt:
        receiver.stop()
        logger.info("服务已停止")

if __name__ == "__main__":
    main()
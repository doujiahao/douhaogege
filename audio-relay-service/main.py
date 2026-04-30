#!/usr/bin/env python3
"""
音频中转服务主入口
"""

import asyncio
import logging
import sys
import os
import signal

# 添加项目根目录到 Python 路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from managers import get_service_manager
from api.http_api import start_api_server
from api.websocket_server import get_websocket_manager
from config import get_settings


# 配置日志
def setup_logging(config):
    """设置日志"""
    log_level = config.log_level.upper()
    logging.basicConfig(
        level=getattr(logging, log_level),
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )


# 主函数
async def main():
    """主函数"""
    # 加载配置
    settings = get_settings()
    config = settings.config

    # 设置日志
    setup_logging(config.server)
    logger = logging.getLogger(__name__)
    logger.info("=" * 50)
    logger.info("音频中转服务启动")
    logger.info("=" * 50)

    # 获取服务管理器
    service_manager = get_service_manager()

    # 启动服务管理器
    if not await service_manager.start():
        logger.error("服务管理器启动失败")
        sys.exit(1)

    # 启动 WebSocket 服务（在单独任务中）
    ws_manager = get_websocket_manager()
    ws_task = asyncio.create_task(
        ws_manager.start(
            host=config.server.host,
            port=9877
        )
    )

    # 注册服务管理器事件回调，广播到 WebSocket
    async def broadcast_call_started(data):
        logger.info(f"[WebSocket] 广播通话开始事件: {data.get('call_id')}")
        await ws_manager.broadcast_event('call_started', data)

    async def broadcast_call_ended(data):
        logger.info(f"[WebSocket] 广播通话结束事件: {data.get('call_id')}")
        await ws_manager.broadcast_event('call_ended', data)

    async def broadcast_audio_segment(data):
        await ws_manager.broadcast_event('audio_segment', data)

    service_manager.on_call_started = broadcast_call_started
    service_manager.on_call_ended = broadcast_call_ended
    service_manager.on_audio_segment = broadcast_audio_segment

    logger.info("所有服务已启动")
    logger.info(f"Web 界面: http://{config.server.host}:{config.server.web_port}")

    # 启动 HTTP API（阻塞）
    # 注意：start_api_server 内部使用了同步方式启动，所以需要在单独线程中运行
    def run_api():
        start_api_server(
            host=config.server.host,
            port=config.server.web_port
        )

    import threading
    api_thread = threading.Thread(target=run_api, daemon=True)
    api_thread.start()

    # 优雅关闭（仅 Unix 系统）
    try:
        import signal
        def signal_handler(signum, frame):
            logger.info(f"收到信号 {signum}，准备退出...")
            asyncio.create_task(shutdown())
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)
    except ImportError:
        pass  # Windows 不支持

    # 保持运行
    try:
        await asyncio.sleep(float('inf'))
    except asyncio.CancelledError:
        logger.info("主任务被取消")


async def shutdown():
    """优雅关闭"""
    logger = logging.getLogger(__name__)
    logger.info("正在关闭服务...")

    # 停止服务管理器
    service_manager = get_service_manager()
    await service_manager.stop()

    # 停止 WebSocket 服务
    ws_manager = get_websocket_manager()
    await ws_manager.stop()

    logger.info("服务已关闭")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger = logging.getLogger(__name__)
        logger.info("程序被用户中断")
        sys.exit(0)
    except Exception as e:
        logger = logging.getLogger(__name__)
        logger.error(f"程序异常: {e}", exc_info=True)
        sys.exit(1)

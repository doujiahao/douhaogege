"""
WebSocket 服务 - 向前端推送实时事件
"""

import asyncio
import logging
import json
from typing import Set, Optional, Callable
import websockets
from datetime import datetime

logger = logging.getLogger(__name__)


class WebSocketManager:
    """WebSocket 连接管理器"""

    def __init__(self):
        self.clients: Set[websockets.WebSocketServerProtocol] = set()
        self.is_running = False

    async def start(self, host: str = "0.0.0.0", port: int = 9877):
        """启动 WebSocket 服务"""
        self.is_running = True
        logger.info(f"WebSocket 服务启动: ws://{host}:{port}")

        async def handler(websocket):
            self.clients.add(websocket)
            logger.info(f"客户端连接: {websocket.remote_address}")

            try:
                async for message in websocket:
                    # 处理客户端消息
                    try:
                        data = json.loads(message)
                        await self._handle_client_message(websocket, data)
                    except json.JSONDecodeError:
                        logger.warning(f"无效的 JSON 消息: {message}")
            except websockets.exceptions.ConnectionClosed:
                pass
            finally:
                self.clients.discard(websocket)
                logger.info(f"客户端断开: {websocket.remote_address}")

        async with websockets.serve(handler, host, port, ping_interval=20, ping_timeout=20):
            while self.is_running:
                await asyncio.sleep(1)

    async def stop(self):
        """停止 WebSocket 服务"""
        self.is_running = False
        for client in self.clients:
            try:
                await client.close()
            except:
                pass
        self.clients.clear()
        logger.info("WebSocket 服务已停止")

    async def _handle_client_message(self, websocket, data: dict):
        """处理客户端消息"""
        action = data.get('action')

        if action == "subscribe":
            # 订阅事件（简化实现，所有客户端都接收所有事件）
            logger.info(f"客户端订阅事件: {websocket.remote_address}")
        elif action == "ping":
            # 心跳
            await websocket.send(json.dumps({"type": "pong"}))
        else:
            logger.warning(f"未知的客户端动作: {action}")

    async def broadcast_event(self, event_type: str, data: dict):
        """广播事件给所有客户端"""
        if not self.clients:
            return

        message = {
            "type": event_type,
            "data": data,
            "timestamp": int(datetime.now().timestamp() * 1000)
        }

        dead_clients = set()
        for client in self.clients:
            try:
                await client.send(json.dumps(message))
            except Exception:
                dead_clients.add(client)

        self.clients.difference_update(dead_clients)

        logger.debug(f"广播事件 {event_type} 给 {len(self.clients)} 个客户端")


# 全局单例
_ws_manager: WebSocketManager = None


def get_websocket_manager() -> WebSocketManager:
    """获取全局 WebSocket 管理器"""
    global _ws_manager
    if _ws_manager is None:
        _ws_manager = WebSocketManager()
    return _ws_manager

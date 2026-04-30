"""
中间层客户端 - 向 jeegc 发送音频数据
"""

import aiohttp
import logging
from typing import Optional
import asyncio

logger = logging.getLogger(__name__)


class MiddlewareClient:
    """中间层 HTTP 客户端"""

    def __init__(self, base_url: str, timeout: int = 30):
        """
        Args:
            base_url: 中间层基础URL，例如 http://jeegc:8080/api
            timeout: 请求超时（秒）
        """
        self.base_url = base_url.rstrip('/')
        self.timeout = timeout
        self.session: Optional[aiohttp.ClientSession] = None
        self._connected = False

    async def connect(self) -> bool:
        """连接到中间层"""
        try:
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.timeout))
            self._connected = True
            logger.info(f"中间层连接成功: {self.base_url}")
            return True
        except Exception as e:
            logger.error(f"中间层连接失败: {e}")
            return False

    async def disconnect(self):
        """断开连接"""
        if self.session:
            await self.session.close()
        self._connected = False
        logger.info("中间层已断开")

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def report_call_event(self, event_data: dict) -> bool:
        """
上报通话事件

Args:
            event_data: 通话事件数据，符合 CallEvent protobuf 格式
        """
        if not self.session:
            logger.error("中间层未连接")
            return False

        try:
            async with self.session.post(
                f"{self.base_url}/v1/call/events",
                json=event_data,
                headers={"Content-Type": "application/json"}
            ) as response:
                if response.status == 200:
                    logger.debug(f"通话事件上报成功: {event_data.get('call_id', 'unknown')}")
                    return True
                else:
                    logger.error(f"通话事件上报失败: {response.status}")
                    return False
        except Exception as e:
            logger.error(f"通话事件上报异常: {e}")
            return False

    async def send_audio_segment(self, call_id: str, audio_data: bytes,
                               speaker_role: str, metadata: dict = None) -> bool:
        """
        发送单个音频段

        Args:
            call_id: 通话ID
            audio_data: 音频数据（WAV 格式）
            speaker_role: 说话人角色 "agent" 或 "customer"
            metadata: 额外元数据
        """
        if not self.session:
            logger.error("中间层未连接")
            return False

        if metadata is None:
            metadata = {}

        try:
            import base64
            audio_base64 = base64.b64encode(audio_data).decode('utf-8')

            payload = {
                "call_id": call_id,
                "audio_data": audio_base64,
                "speaker_role": speaker_role,
                "metadata": metadata
            }

            async with self.session.post(
                f"{self.base_url}/v1/audio/segment",
                json=payload,
                headers={"Content-Type": "application/json"}
            ) as response:
                if response.status == 200:
                    return True
                else:
                    logger.error(f"音频段发送失败: {response.status}")
                    return False
        except Exception as e:
            logger.error(f"音频段发送异常: {e}")
            return False

    async def batch_audio_segments(self, segments: list) -> bool:
        """
        批量发送音频段

        Args:
            segments: 音频段列表，每个元素为 dict
        """
        if not self.session:
            logger.error("中间层未连接")
            return False

        try:
            import base64
            payload = {
                "segments": [
                    {
                        "call_id": seg.get('call_id'),
                        "audio_data": base64.b64encode(seg.get('audio_data', b'')).decode('utf-8'),
                        "speaker_role": seg.get('speaker_role'),
                        "sequence": seg.get('sequence', 0),
                        "is_last": seg.get('is_last', False),
                        "metadata": seg.get('metadata', {})
                    }
                    for seg in segments
                ]
            }

            async with self.session.post(
                f"{self.base_url}/v1/audio/batch",
                json=payload,
                headers={"Content-Type": "application/json"}
            ) as response:
                if response.status == 200:
                    logger.debug(f"批量发送音频段成功: {len(segments)} 个")
                    return True
                else:
                    logger.error(f"批量发送失败: {response.status}")
                    return False
        except Exception as e:
            logger.error(f"批量发送异常: {e}")
            return False

    async def get_call_status(self, call_id: str) -> Optional[dict]:
        """
        查询通话状态

        Args:
            call_id: 通话ID

        Returns:
            dict or None: 通话状态信息
        """
        if not self.session:
            return None

        try:
            async with self.session.get(
                f"{self.base_url}/v1/call/{call_id}/status"
            ) as response:
                if response.status == 200:
                    return await response.json()
                return None
        except Exception as e:
            logger.error(f"查询通话状态异常: {e}")
            return None

    async def health_check(self) -> bool:
        """健康检查"""
        if not self.session:
            return False

        try:
            async with self.session.get(f"{self.base_url}/health") as response:
                return response.status == 200
        except Exception:
            return False


class GRPCMiddlewareClient:
    """中间层 gRPC 客户端（可选实现）"""

    def __init__(self, server_url: str):
        """
        Args:
            server_url: gRPC 服务器地址，例如 localhost:50051
        """
        self.server_url = server_url
        self._connected = False
        self._channel = None

    async def connect(self) -> bool:
        """连接到 gRPC 服务器"""
        try:
            import grpc
            import audio_relay_pb2_grpc as audio_service

            self._channel = grpc.aio.insecure_channel(self.server_url)
            self._stub = audio_service.AudioRelayServiceStub(self._channel)
            self._connected = True
            logger.info(f"gRPC 连接成功: {self.server_url}")
            return True
        except ImportError:
            logger.warning("未安装 grpcio，跳过 gRPC 客户端")
            return False
        except Exception as e:
            logger.error(f"gRPC 连接失败: {e}")
            return False

    async def disconnect(self):
        """断开连接"""
        if self._channel:
            await self._channel.close()
        self._connected = False

    async def send_audio_frame_stream(self, frame_generator):
        """
        流式发送音频帧

        Args:
            frame_generator: 异步生成器，yield Protobuf AudioFrame
        """
        if not self._connected:
            logger.error("gRPC 未连接")
            return

        try:
            async for response in self._stub.StreamAudioFrame(frame_generator()):
                logger.debug(f"帧响应: seq={response.sequence}, success={response.success}")
        except Exception as e:
            logger.error(f"流式发送异常: {e}")

    @property
    def is_connected(self) -> bool:
        return self._connected

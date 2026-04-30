"""
电话交换系统适配器抽象基类
"""

from abc import ABC, abstractmethod
from typing import Callable, Optional
import asyncio
from dataclasses import dataclass
from datetime import datetime


@dataclass
class CallEvent:
    """通话事件数据类"""
    call_id: str
    event_type: str
    direction: str = 'inbound'
    caller_number: str = ''
    callee_number: str = ''
    timestamp: int = 0
    metadata: dict = None

    def __post_init__(self):
        if self.metadata is None:
            self.metadata = {}
        if self.timestamp == 0:
            self.timestamp = int(datetime.now().timestamp() * 1_000_000)  # 微秒


class AbstractExchangeAdapter(ABC):
    """电话交换系统适配器抽象基类"""

    @abstractmethod
    async def connect(self) -> bool:
        """连接到交换系统"""
        pass

    @abstractmethod
    async def disconnect(self):
        """断开连接"""
        pass

    @abstractmethod
    async def subscribe_events(self, callback: Callable[[CallEvent], None]):
        """订阅通话事件"""
        pass

    @abstractmethod
    async def start_streaming(self, call_id: str, rtmp_port: int) -> bool:
        """开始推流到指定 RTMP 端口"""
        pass

    @abstractmethod
    async def stop_streaming(self, call_id: str, rtmp_port: int) -> bool:
        """停止推流"""
        pass

    @abstractmethod
    async def get_active_calls(self) -> list[dict]:
        """获取当前活跃通话列表"""
        pass

    @abstractmethod
    async def hangup_call(self, call_id: str) -> bool:
        """挂断指定通话"""
        pass

    @property
    @abstractmethod
    def adapter_type(self) -> str:
        """返回适配器类型"""
        pass

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """是否已连接"""
        pass

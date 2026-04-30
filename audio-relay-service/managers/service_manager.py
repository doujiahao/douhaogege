"""
服务管理器 - 管理所有通话实例
"""

import asyncio
import logging
from typing import Dict, Optional, Callable
from dataclasses import dataclass
from datetime import datetime
import threading

import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters import AbstractExchangeAdapter, CallEvent
from processors import AudioProcessor, PortAllocator
from middleware import MiddlewareClient
from config import get_settings

logger = logging.getLogger(__name__)


@dataclass
class CallSession:
    """通话会话信息"""
    call_id: str
    phone_number: str
    rtmp_port: int
    ws_port: int
    audio_processor: Optional[AudioProcessor] = None
    start_time: float = 0
    metadata: dict = None

    def __post_init__(self):
        if self.start_time == 0:
            self.start_time = datetime.now().timestamp()
        if self.metadata is None:
            self.metadata = {}


class ServiceManager:
    """服务管理器"""

    def __init__(self):
        self.settings = get_settings()
        self.adapter: Optional[AbstractExchangeAdapter] = None
        self.middleware: Optional[MiddlewareClient] = None

        # 端口分配器
        self.port_allocator = PortAllocator(
            rtmp_range=self.settings.config.audio.rtmp_port_range,
            ws_range=self.settings.config.audio.ws_port_range
        )

        # 活跃通话
        self.active_calls: Dict[str, CallSession] = {}

        # 运行状态
        self.is_running = False

        # 统计数据
        self.stats = {
            'total_calls': 0,
            'successful_calls': 0,
            'failed_calls': 0,
            'audio_segments_sent': 0
        }

        # 事件回调
        self.on_call_started: Optional[Callable] = None
        self.on_call_ended: Optional[Callable] = None
        self.on_audio_segment: Optional[Callable] = None

    async def start(self) -> bool:
        """启动服务管理器"""
        logger.info("启动服务管理器...")

        # 连接交换系统
        if self.settings.config.exchange.type == 'freeswitch':
            from adapters.freeswitch import FreeSWITCHAdapter
            self.adapter = FreeSWITCHAdapter({
                'cli_path': self.settings.config.exchange.cli_path,
                'host': self.settings.config.exchange.host,
                'port': self.settings.config.exchange.port,
                'password': self.settings.config.exchange.password,
                'rtmp_host': self.settings.config.exchange.rtmp_host
            })
        else:
            logger.error(f"不支持的交换系统类型: {self.settings.config.exchange.type}")
            return False

        if not await self.adapter.connect():
            logger.error("交换系统连接失败")
            return False

        # 连接中间层
        self.middleware = MiddlewareClient(
            base_url=self.settings.config.middleware.url,
            timeout=self.settings.config.middleware.timeout
        )

        if not await self.middleware.connect():
            logger.error("中间层连接失败")
            # 继续运行，不影响核心功能

        # 订阅通话事件（在后台任务中）
        self.is_running = True
        self._event_task = asyncio.create_task(self.adapter.subscribe_events(self._handle_call_event))

        logger.info("服务管理器启动成功")
        return True

    async def stop(self):
        """停止服务管理器"""
        logger.info("停止服务管理器...")
        self.is_running = False

        # 取消事件订阅任务
        if hasattr(self, '_event_task') and self._event_task:
            self._event_task.cancel()
            try:
                await self._event_task
            except asyncio.CancelledError:
                pass

        # 停止所有通话
        for call_id, session in self.active_calls.items():
            await self._stop_call_session(call_id, session)

        # 断开连接
        if self.adapter:
            await self.adapter.disconnect()

        if self.middleware:
            await self.middleware.disconnect()

        logger.info("服务管理器已停止")

    async def _handle_call_event(self, event: CallEvent):
        """处理通话事件"""
        logger.info(f"收到通话事件: {event.event_type}, call_id={event.call_id}")

        if event.event_type == 'call_started':
            await self._on_call_started(event)
        elif event.event_type == 'call_ended':
            await self._on_call_ended(event)

    async def _on_call_started(self, event: CallEvent):
        """通话开始处理"""
        # 支持所有方向的通话（inbound、outbound 等）
        logger.info(f"处理通话: {event.call_id}, 方向: {event.direction}")

        # 提取本端号码
        phone_number = event.callee_number or event.caller_number
        if not phone_number:
            logger.warning(f"无法获取电话号码: {event.call_id}")
            return

        # 分配端口
        ports = self.port_allocator.allocate()
        if not ports:
            logger.error("没有可用端口")
            return

        rtmp_port, ws_port = ports

        # 创建会话
        session = CallSession(
            call_id=event.call_id,
            phone_number=phone_number,
            rtmp_port=rtmp_port,
            ws_port=ws_port,
            metadata={
                'direction': event.direction,
                'caller_number': event.caller_number,
                'callee_number': event.callee_number,
                'start_time': event.timestamp
            }
        )

        # 创建音频处理器
        audio_config = {
            'energy_threshold': self.settings.config.audio.energy_threshold,
            'silence_timeout': self.settings.config.audio.silence_timeout,
            'vad_aggressiveness': self.settings.config.audio.vad_aggressiveness,
            'max_speech_sec': self.settings.config.audio.max_speech_sec
        }

        session.audio_processor = AudioProcessor(
            rtmp_port=rtmp_port,
            ws_port=ws_port,
            call_id=event.call_id,
            phone_number=phone_number,
            config=audio_config
        )

        # 设置回调
        session.audio_processor.on_speech_segment = lambda seg: self._on_audio_segment(event.call_id, seg)

        # 启动音频处理
        # 注意：AudioProcessor.start() 内部使用了 asyncio.run，所以需要在单独线程中运行
        def run_processor():
            session.audio_processor.start()

        processor_thread = threading.Thread(target=run_processor, daemon=True)
        processor_thread.start()

        # 启动推流
        stream_started = await self.adapter.start_streaming(event.call_id, rtmp_port)
        if not stream_started:
            logger.error(f"推流启动失败: {event.call_id}")
            # 清理资源
            self.port_allocator.release(rtmp_port, ws_port)
            return

        # 注册会话
        self.active_calls[event.call_id] = session
        self.stats['total_calls'] += 1

        # 上报事件到中间层
        await self.middleware.report_call_event({
            'call_id': event.call_id,
            'event_type': 'CALL_STARTED',
            'direction': event.direction.upper(),
            'caller_number': event.caller_number,
            'callee_number': event.callee_number,
            'start_time': event.timestamp
        })

        logger.info(f"通话会话已启动: {event.call_id}, RTMP:{rtmp_port}, WS:{ws_port}")

        # 回调
        if self.on_call_started:
            await self.on_call_started({
                'call_id': event.call_id,
                'phone_number': phone_number,
                'rtmp_port': rtmp_port,
                'ws_port': ws_port,
                'start_time': session.start_time
            })

    async def _on_call_ended(self, event: CallEvent):
        """通话结束处理"""
        if event.call_id in self.active_calls:
            await self._stop_call_session(event.call_id, self.active_calls[event.call_id])

    async def _stop_call_session(self, call_id: str, session: CallSession):
        """停止通话会话"""
        logger.info(f"停止通话会话: {call_id}")

        # 停止推流
        await self.adapter.stop_streaming(call_id, session.rtmp_port)

        # 停止音频处理器
        if session.audio_processor:
            session.audio_processor.stop()

        # 释放端口
        self.port_allocator.release(session.rtmp_port, session.ws_port)

        # 移除会话
        if call_id in self.active_calls:
            del self.active_calls[call_id]

        # 计算时长
        duration = int(datetime.now().timestamp() - session.start_time)

        # 上报事件到中间层
        await self.middleware.report_call_event({
            'call_id': call_id,
            'event_type': 'CALL_ENDED',
            'duration': duration
        })

        logger.info(f"通话会话已停止: {call_id}, 时长: {duration}秒")

        # 回调
        if self.on_call_ended:
            await self.on_call_ended({
                'call_id': call_id,
                'phone_number': session.phone_number,
                'duration': duration
            })

    async def _on_audio_segment(self, call_id: str, segment: dict):
        """音频段回调"""
        # 发送到中间层
        success = await self.middleware.send_audio_segment(
            call_id=call_id,
            audio_data=segment.get('data', b''),
            speaker_role=segment.get('speaker_role', 'unknown'),
            metadata={
                'sequence': segment.get('sequence', 0),
                'is_last': segment.get('is_last', False)
            }
        )

        if success:
            self.stats['audio_segments_sent'] += 1

        # 回调
        if self.on_audio_segment:
            await self.on_audio_segment({
                'call_id': call_id,
                'speaker_role': segment.get('speaker_role'),
                'sequence': segment.get('sequence')
            })

    def get_active_calls(self) -> list[dict]:
        """获取活跃通话列表"""
        return [
            {
                'call_id': call_id,
                'phone_number': session.phone_number,
                'rtmp_port': session.rtmp_port,
                'ws_port': session.ws_port,
                'start_time': session.start_time,
                'duration': int(datetime.now().timestamp() - session.start_time),
                'direction': session.metadata.get('direction', 'unknown')
            }
            for call_id, session in self.active_calls.items()
        ]

    def get_stats(self) -> dict:
        """获取统计数据"""
        return {
            'active_calls': len(self.active_calls),
            'total_calls': self.stats['total_calls'],
            'audio_segments_sent': self.stats['audio_segments_sent'],
            'success_rate': (self.stats['successful_calls'] / max(1, self.stats['total_calls'])) * 100
        }

    def update_audio_config(self, **kwargs):
        """动态更新音频配置"""
        for call_id, session in self.active_calls.items():
            if session.audio_processor:
                if 'energy_threshold' in kwargs:
                    session.audio_processor.set_energy_threshold(kwargs['energy_threshold'])
                if 'silence_timeout' in kwargs:
                    session.audio_processor.set_silence_timeout(kwargs['silence_timeout'])
                if 'vad_aggressiveness' in kwargs:
                    session.audio_processor.set_vad_aggressiveness(kwargs['vad_aggressiveness'])

        logger.info(f"音频配置已更新并应用到 {len(self.active_calls)} 个活跃通话")

    async def hangup_call(self, call_id: str) -> bool:
        """挂断指定通话"""
        if call_id in self.active_calls:
            await self.adapter.hangup_call(call_id)
            return True
        logger.warning(f"未找到通话: {call_id}")
        return False


# 全局单例
_service_manager: ServiceManager = None


def get_service_manager() -> ServiceManager:
    """获取全局服务管理器"""
    global _service_manager
    if _service_manager is None:
        _service_manager = ServiceManager()
    return _service_manager

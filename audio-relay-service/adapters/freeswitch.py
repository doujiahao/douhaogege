"""
FreeSWITCH 适配器实现
"""

import subprocess
import socket
import re
import asyncio
import logging
from typing import Callable, List
from .base import AbstractExchangeAdapter, CallEvent

logger = logging.getLogger(__name__)


class FreeSWITCHAdapter(AbstractExchangeAdapter):
    """FreeSWITCH 适配器"""

    def __init__(self, config: dict):
        self.config = config
        self.cli_path = config.get('cli_path', 'C:/Program Files/FreeSWITCH/fs_cli')
        self.host = config.get('host', '127.0.0.1')
        self.port = config.get('port', 8021)
        self.password = config.get('password', 'ClueCon')
        self.rtmp_host = config.get('rtmp_host', '127.0.0.1')
        self._socket = None
        self._connected = False

    @property
    def adapter_type(self) -> str:
        return 'freeswitch'

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def connect(self) -> bool:
        """连接到 FreeSWITCH ESL"""
        try:
            self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self._socket.settimeout(5)
            await asyncio.get_event_loop().sock_connect(self._socket, (self.host, self.port))

            # 读取欢迎消息
            self._socket.recv(4096)

            # 认证
            auth_cmd = f"auth {self.password}\n\n".encode('utf-8')
            self._socket.send(auth_cmd)
            self._socket.recv(4096)

            self._connected = True
            logger.info(f"FreeSWITCH 连接成功: {self.host}:{self.port}")
            return True
        except Exception as e:
            logger.error(f"FreeSWITCH 连接失败: {e}")
            self._connected = False
            return False

    async def disconnect(self):
        """断开连接"""
        if self._socket:
            self._socket.close()
        self._connected = False
        logger.info("FreeSWITCH 已断开连接")

    async def subscribe_events(self, callback: Callable[[CallEvent], None]):
        """订阅通话事件（简化实现，通过轮询）"""
        known_uuids = set()

        logger.info("开始监听 FreeSWITCH 通话事件...")

        while self._connected:
            try:
                channels = await self.get_active_calls()
                current_uuids = {ch['uuid'] for ch in channels}

                # 新通话
                for ch in channels:
                    if ch['uuid'] not in known_uuids:
                        event = CallEvent(
                            call_id=ch['uuid'],
                            event_type='call_started',
                            direction=ch['direction'],
                            caller_number=ch['other'] if ch['direction'] == 'inbound' else ch['number'],
                            callee_number=ch['number'] if ch['direction'] == 'inbound' else ch['other'],
                            metadata={'raw_data': ch}
                        )
                        logger.info(f"检测到新通话: {ch['uuid']}, 方向: {ch['direction']}")
                        await callback(event)

                # 已结束通话
                for uuid in known_uuids - current_uuids:
                    event = CallEvent(
                        call_id=uuid,
                        event_type='call_ended'
                    )
                    logger.info(f"检测到通话结束: {uuid}")
                    await callback(event)

                known_uuids = current_uuids
                await asyncio.sleep(1)

            except Exception as e:
                logger.error(f"事件监听错误: {e}")
                await asyncio.sleep(2)

    async def start_streaming(self, call_id: str, rtmp_port: int) -> bool:
        """开始推流"""
        cmd = f"uuid_record {call_id} start rtmp://{self.rtmp_host}:{rtmp_port}/live/stream audio_codec=aac samplerate=44100 channels=2 video_codec=none"
        result = await self._exec_cli(cmd)
        if result['success']:
            logger.info(f"推流已启动: {call_id} -> RTMP:{rtmp_port}")
        return result['success']

    async def stop_streaming(self, call_id: str, rtmp_port: int) -> bool:
        """停止推流"""
        cmd = f"uuid_record {call_id} stop rtmp://{self.rtmp_host}:{rtmp_port}/live/stream"
        result = await self._exec_cli(cmd)
        if result['success']:
            logger.info(f"推流已停止: {call_id}")
        return result['success']

    async def get_active_calls(self) -> List[dict]:
        """获取活跃通话列表"""
        cmd = "show channels"
        body = await self._exec_esl(cmd)
        if not body or "ERROR" in body:
            return []

        lines = [line.strip() for line in body.split('\n') if line.strip()]
        if len(lines) < 2:
            return []

        headers = [h.strip().lower() for h in [line for line in lines[0].split(',')]]
        get_idx = lambda key: headers.index(key) if key in headers else -1

        channels = []
        for line in lines[1:]:
            if 'total' in line.lower():
                continue
            parts = line.split(',')
            if len(parts) < len(headers):
                continue

            uuid = parts[get_idx('uuid')] if get_idx('uuid') != -1 else ""
            direction = parts[get_idx('direction')] if get_idx('direction') != -1 else ""
            idx_cid = get_idx('cid_num') if get_idx('cid_num') != -1 else get_idx('caller')
            idx_dest = get_idx('dest') if get_idx('dest') != -1 else get_idx('callee_num')

            number = parts[idx_dest] if (direction == 'inbound' and idx_dest != -1) else (parts[idx_cid] if idx_cid != -1 else "")
            other = parts[idx_cid] if (direction == 'inbound' and idx_cid != -1) else (parts[idx_dest] if idx_dest != -1 else "")

            channels.append({
                'uuid': uuid,
                'direction': direction,
                'number': number,
                'other': other or ""
            })

        return channels

    async def hangup_call(self, call_id: str) -> bool:
        """挂断通话
"""
        cmd = f"uuid_kill {call_id}"
        result = await self._exec_cli(cmd)
        if result['success']:
            logger.info(f"通话已挂断: {call_id}")
        return result['success']

    async def _exec_cli(self, command: str) -> dict:
        """通过 fs_cli 执行命令"""
        try:
            process = await asyncio.create_subprocess_exec(
                self.cli_path, '-x', command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await process.communicate()
            return {
                'success': process.returncode == 0,
                'output': stdout.decode('utf-8', errors='ignore'),
                'error': stderr.decode('utf-8', errors='ignore')
            }
        except Exception as e:
            logger.error(f"CLI 执行错误: {e}")
            return {'success': False, 'error': str(e)}

    async def _exec_esl(self, command: str) -> str:
        """通过 ESL 执行命令"""
        if not self._socket or not self._connected:
            return "ERROR: Not connected"

        try:
            full_cmd = f"api {command}\n\n".encode('utf-8')
            self._socket.send(full_cmd)

            header = b""
            while b"\n\n" not in header:
                header += self._socket.recv(1)

            cl = re.search(rb"Content-Length:\s*(\d+)", header)
            if cl:
                body_len = int(cl.group(1))
                body = self._socket.recv(body_len).decode('utf-8', errors='ignore')
                return body
            return ""
        except Exception as e:
            logger.error(f"ESL 执行错误: {e}")
            return f"ERROR: {str(e)}"

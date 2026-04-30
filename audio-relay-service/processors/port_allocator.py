"""
端口分配器
"""

import socket
import threading
from typing import Tuple, Optional


class PortAllocator:
    """端口范围分配器"""

    def __init__(self, rtmp_range: Tuple[int, int], ws_range: Tuple[int, int]):
        self.rtmp_range = rtmp_range
        self.ws_range = ws_range
        self.used_rtmp = set()
        self.used_ws = set()
        self.lock = threading.Lock()

    def allocate(self) -> Optional[Tuple[int, int]]:
        """分配一个 RTMP 和 WebSocket 端口对"""
        with self.lock:
            rtmp_port = self._find_available(self.rtmp_range, self.used_rtmp)
            if not rtmp_port:
                return None

            ws_port = self._find_available(self.ws_range, self.used_ws)
            if not ws_port:
                return None

            self.used_rtmp.add(rtmp_port)
            self.used_ws.add(ws_port)
            return rtmp_port, ws_port

    def allocate_rtmp(self) -> Optional[int]:
        """只分配 RTMP 端口"""
        with self.lock:
            port = self._find_available(self.rtmp_range, self.used_rtmp)
            if port:
                self.used_rtmp.add(port)
            return port

    def allocate_ws(self) -> Optional[int]:
        """只分配 WebSocket 端口"""
        with self.lock:
            port = self._find_available(self.ws_range, self.used_ws)
            if port:
                self.used_ws.add(port)
            return port

    def release(self, rtmp_port: int, ws_port: int):
        """释放端口"""
        with self.lock:
            self.used_rtmp.discard(rtmp_port)
            self.used_ws.discard(ws_port)

    def _find_available(self, port_range: Tuple[int, int], used: set) -> Optional[int]:
        """在范围内查找可用端口"""
        start, end = port_range
        for port in range(start, end + 1):
            if port not in used and self._is_port_available(port):
                return port
        return None

    @staticmethod
    def _is_port_available(port: int) -> bool:
        """检查端口是否真的可用"""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(1)
                result = s.connect_ex(('127.0.0.1', port))
                return result != 0
        except:
            return True

"""
配置管理
"""

import os
import logging
from typing import Dict, Any
from dataclasses import dataclass, field
import yaml

logger = logging.getLogger(__name__)


@dataclass
class ExchangeConfig:
    """电话交换系统配置"""
    type: str = 'freeswitch'  # freeswitch, asterisk
    cli_path: str = 'C:/Program Files/FreeSWITCH/fs_cli'
    host: str = '127.0.0.1'
    port: int = 8021
    password: str = 'ClueCon'
    rtmp_host: str = '127.0.0.1'


@dataclass
class AudioConfig:
    """音频处理配置"""
    sample_rate: int = 16000
    energy_threshold: int = 600  # 保留用于向后兼容
    energy_threshold_left: int = 600   # 左声道能量阈值 (customer)
    energy_threshold_right: int = 600  # 右声道能量阈值 (agent)
    silence_timeout: float = 1.5
    vad_aggressiveness: int = 3
    max_speech_sec: float = 10.0
    rtmp_port_range: tuple = (41300, 41500)
    ws_port_range: tuple = (41600, 41800)


@dataclass
class MiddlewareConfig:
    """中间层配置"""
    url: str = 'http://localhost:8080/api'
    use_grpc: bool = False
    grpc_url: str = 'localhost:50051'
    timeout: int = 30


@dataclass
class ServerConfig:
    """服务器配置"""
    host: str = '0.0.0.0'
    web_port: int = 8080
    log_level: str = 'INFO'
    log_file: str = 'logs/audio-relay.log'


@dataclass
class Config:
    """总配置"""
    exchange: ExchangeConfig = field(default_factory=ExchangeConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    middleware: MiddlewareConfig = field(default_factory=MiddlewareConfig)
    server: ServerConfig = field(default_factory=ServerConfig)


class ConfigManager:
    """配置管理器"""

    DEFAULT_CONFIG_PATH = 'config/config.yaml'

    def __init__(self, config_path: str = None):
        self.config_path = config_path or self.DEFAULT_CONFIG_PATH
        self.config = Config()

    def load(self) -> Config:
        """加载配置文件"""
        if not os.path.exists(self.config_path):
            logger.info(f"配置文件不存在，使用默认配置: {self.config_path}")
            self.save()
            return self.config

        try:
            with open(self.config_path, 'r', encoding='utf-8') as f:
                data = yaml.safe_load(f)

                if data is None:
                    return self.config

                # 加载各个配置段
                if 'exchange' in data:
                    self.config.exchange = ExchangeConfig(**data['exchange'])
                if 'audio' in data:
                    self.config.audio = AudioConfig(**data['audio'])
                if 'middleware' in data:
                    self.config.middleware = MiddlewareConfig(**data['middleware'])
                if 'server' in data:
                    self.config.server = ServerConfig(**data['server'])

                logger.info(f"配置文件加载成功: {self.config_path}")
                return self.config
        except Exception as e:
            logger.error(f"配置文件加载失败: {e}，使用默认配置")
            return self.config

    def save(self) -> bool:
        """保存配置文件"""
        try:
            # 确保目录存在
            os.makedirs(os.path.dirname(self.config_path), exist_ok=True)

            data = {
                'exchange': {
                    'type': self.config.exchange.type,
                    'cli_path': self.config.exchange.cli_path,
                    'host': self.config.exchange.host,
                    'port': self.config.exchange.port,
                    'password': self.config.exchange.password,
                    'rtmp_host': self.config.exchange.rtmp_host
                },
                'audio': {
                    'sample_rate': self.config.audio.sample_rate,
                    'energy_threshold': self.config.audio.energy_threshold,
                    'energy_threshold_left': self.config.audio.energy_threshold_left,
                    'energy_threshold_right': self.config.audio.energy_threshold_right,
                    'silence_timeout': self.config.audio.silence_timeout,
                    'vad_aggressiveness': self.config.audio.vad_aggressiveness,
                    'max_speech_sec': self.config.audio.max_speech_sec,
                    'rtmp_port_range': self.config.audio.rtmp_port_range,
                    'ws_port_range': self.config.audio.ws_port_range
                },
                'middleware': {
                    'url': self.config.middleware.url,
                'use_grpc': self.config.middleware.use_grpc,
                    'grpc_url': self.config.middleware.grpc_url,
                    'timeout': self.config.middleware.timeout
                },
                'server': {
                    'host': self.config.server.host,
                    'web_port': self.config.server.web_port,
                    'log_level': self.config.server.log_level,
                    'log_file': self.config.server.log_file
                }
            }

            with open(self.config_path, 'w', encoding='utf-8') as f:
                yaml.safe_dump(data, f, default_flow_style=False, allow_unicode=True)

            logger.info(f"配置文件保存成功: {self.config_path}")
            return True
        except Exception as e:
            logger.error(f"配置文件保存失败: {e}")
            return False

    def update(self, section: str, **kwargs) -> bool:
        """更新配置"""
        try:
            if section == 'exchange':
                for key, value in kwargs.items():
                    setattr(self.config.exchange, key, value)
            elif section == 'audio':
                for key, value in kwargs.items():
                    setattr(self.config.audio, key, value)
            elif section == 'middleware':
                for key, value in kwargs.items():
                    setattr(self.config.middleware, key, value)
            elif section == 'server':
                for key, value in kwargs.items():
                    setattr(self.config.server, key, value)
            else:
                logger.warning(f"未知的配置段: {section}")
                return False

            return self.save()
        except Exception as e:
            logger.error(f"配置更新失败: {e}")
            return False

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            'exchange': {
                'type': self.config.exchange.type,
                'cli_path': self.config.exchange.cli_path,
                'host': self.config.exchange.host,
                'port': self.config.exchange.port,
                'password': '***',  # 不返回密码
                'rtmp_host': self.config.exchange.rtmp_host
            },
            'audio': {
                'sample_rate': self.config.audio.sample_rate,
                'energy_threshold': self.config.audio.energy_threshold,
                'energy_threshold_left': self.config.audio.energy_threshold_left,
                'energy_threshold_right': self.config.audio.energy_threshold_right,
                'silence_timeout': self.config.audio.silence_timeout,
                'vad_aggressiveness': self.config.audio.vad_aggressiveness,
                'max_speech_sec': self.config.audio.max_speech_sec,
                'rtmp_port_range': self.config.audio.rtmp_port_range,
                'ws_port_range': self.config.audio.ws_port_range
            },
            'middleware': {
                'url': self.config.middleware.url,
                'use_grpc': self.config.middleware.use_grpc,
                'grpc_url': self.config.middleware.grpc_url,
                'timeout': self.config.middleware.timeout
            },
            'server': {
                'host': self.config.server.host,
                'web_port': self.config.server.web_port,
                'log_level': self.config.server.log_level,
                'log_file': self.config.server.log_file
            }
        }


# 全局单例
_settings_manager: ConfigManager = None

# 别名用于兼容
Settings = ConfigManager


def get_settings() -> ConfigManager:
    """获取全局配置管理器"""
    global _settings_manager
    if _settings_manager is None:
        _settings_manager = ConfigManager()
        _settings_manager.load()
    return _settings_manager


def reload_settings():
    """重新加载配置"""
    global _settings_manager
    if _settings_manager:
        _settings_manager.load()

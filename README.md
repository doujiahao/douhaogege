# TRMP 接收服务

## 功能

- 🎯 **格式自动识别**: 支持 WAV、MP3、AAC、PCM 等多种格式
- 🔍 **详细解析**: 提取采样率、声道数、时长等关键信息
- 🚀 **高性能**: 基于 FFmpeg 的实时流处理
- 🎛️ **可扩展**: 模块化设计，易于添加新格式支持

## 快速开始

### 安装依赖

```bash
pip install webrtcvad websockets
```

### 启动服务

```bash
python main.py --port 41234
```

### 推流测试

```bash
ffmpeg -i input.mp4 -c:v libx264 -c:a aac -f flv rtmp://localhost:41234/live/stream
```

## 支持格式

| 格式 | 检测方式 | 解析信息 |
|------|----------|----------|
| WAV | RIFF 头 | 采样率、声道数、时长 |
| MP3 | ID3 标签 | 版本、标签大小 |
| AAC | ADTS 头 | 配置文件、采样率 |
| PCM | 字节长度 | 采样数、时长 |

## 项目结构

```
.
├── trmp_receiver.py    # TRMP 接收服务主类
├── format_parser.py    # 格式解析模块
├── main.py             # 主程序入口
└── asr.proto           # Protobuf 定义
```

## API 接口

### TRMPReceiver 类

```python
from trmp_receiver import TRMPReceiver

def on_audio(data, info):
    print(f"接收到音频: {info['format']}")

receiver = TRMPReceiver(port=41234, on_audio_received=on_audio)
receiver.start()
```

### FormatParser 类

```python
from format_parser import FormatParser

with open('audio.wav', 'rb') as f:
    data = f.read()

result = FormatParser.parse_wav(data)
print(result)
```

## 配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| --port | 41234 | 服务端口 |
| --ffmpeg-path | ffmpeg | FFmpeg 可执行文件路径 |

## 示例输出

```
2026-04-28 10:00:00 - INFO - 🚀 TRMP 服务启动: rtmp://0.0.0.0:41234/live/stream
2026-04-28 10:00:05 - INFO - ✅ 检测到格式: wav | 详细信息: {'sample_rate': 16000, 'channels': 1, 'sample_width': 2, 'duration': 1.234}
2026-04-28 10:00:05 - INFO - 📥 接收到音频: 格式=wav, 大小=39488字节
2026-04-28 10:00:05 - INFO - 📊 格式详情: {'sample_rate': 16000, 'channels': 1, 'sample_width': 2, 'duration': 1.234}
2026-04-28 10:00:05 - INFO - 🔍 解析结果: {'format': 'wav', 'sample_rate': 16000, 'channels': 1, 'sample_width': 2, 'n_frames': 19744, 'duration': 1.234, 'compression_type': 'NONE', 'compression_name': 'not compressed'}
```

## 技术栈

- Python 3.8+
- FFmpeg
- WebRTC VAD
- Protobuf

## 许可证

MIT
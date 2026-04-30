# Audio Relay Service

音频中转服务 - 连接电话交换系统，采集音频流，通过 Protobuf 封装后发送到中间层 (jeegc)

## 🏗️ 架构

```
电话交换系统 → 适配器层 → 音频处理层 → 中间层 → ASR服务
```

### 模块说明

| 模块 | 说明 |
|------|------|
| `adapters/` | 电话交换系统适配器（FreeSWITCH、Asterisk）|
| `processors/` | 音频处理（RTMP接收、VAD、断句）|
| `middleware/` | 中间层客户端（HTTP/gRPC）|
| `api/` | Web API + WebSocket |
| `managers/` | 服务管理（通话生命周期）|
| `config/` | 配置管理 |
| `web/` | Web 管理界面 |

## 🚀 快速开始

### 使用 Docker Compose

```bash
# 启动服务（包括中间层）
docker-compose up -d

# 查看日志
docker-compose logs -f audio-relay

# 访问 Web 界面
http://localhost:8080
```

### 本地运行

```bash
# 安装依赖
pip install -r requirements.txt

# 生成 Protobuf
python -m grpc_tools.protoc -I./proto --python_out=. proto/*.proto

# 启动服务
python main.py
```

## 🔌 API 接口

### HTTP API

| 端点 | 方法 | 说明 |
|------|------|------|
| `/health` | GET | 健康检查 |
| `/api/v1/stats` | GET | 获取统计信息 |
| `/api/v1/calls/active` | GET | 获取活跃通话 |
| `/api/v1/calls/action` | POST | 通话操作（挂断）|
| `/api/v1/config` | GET/POST | 配置管理 |
| `/api/v1/audio/config` | GET/POST | 音频配置 |

### WebSocket

```
ws://localhost:9877
```

订阅事件：
```javascript
ws.send(JSON.stringify({
  action: 'subscribe',
  events: ['call_started', 'call_ended', 'audio_segment']
}));
```

## ⚙️ 配置

默认配置文件：`config/config.yaml`

```yaml
exchange:
  type: freeswitch
  host: 127.0.0.1
  port: 8021
  password: ClueCon
  rtmp_host: 127.0.0.1

audio:
  sample_rate: 16000
  energy_threshold: 600
  silence_timeout: 1.5
  vad_aggressiveness: 3
  max_speech_sec: 10.0
  rtmp_port_range: [41300, 41500]
  ws_port_range: [41600, 41800]

middleware:
  url: http://localhost:8080/api
  use_grpc: false
  grpc_url: localhost:50051
  timeout: 30

server:
  host: 0.0.0.0
  web_port: 8080
  log_level: INFO
  log_file: logs/audio-relay.log
```

## 📊 Protobuf 消息格式

### CallEvent

```protobuf
message CallEvent {
  string call_id = 1;
  string session_id = 2;
  CallEventType event_type = 3;
  CallDirection direction = 4;
  string caller_number = 5;
  string callee_number = 7;
  int64 timestamp = 16;
}
```

### AudioFrame

```protobuf
message AudioFrame {
  string call_id = 1;
  bytes audio_data = 3;
  string speaker_role = 4;
  string speaker_id = 5;
  int32 sequence_number = 8;
  bool is_last = 9;
  int32 sample_rate = 10;
  int32 duration_ms = 11;
}
```

## 🐛 Docker 部署

```bash
# 构建镜像
docker build -t audio-relay-service:latest .

# 运行容器
docker run -d \
  --name audio-relay \
  -p 8080:8080 \
  -p 9877:9877 \
  -p 41300-41800:41300-41800 \
  -v ./config:/app/config \
  audio-relay-service:latest
```

## 🔧 开发

### 添加新的适配器

1. 在 `adapters/` 下创建新文件
2. 继承 `AbstractExchangeAdapter`
3. 实现所有抽象方法
4. 在 `config/settings.py` 中添加类型支持

### 扩展音频处理

修改 `processors/audio_processor.py` 中的处理逻辑。

## 📝 许可证

MIT License

## 🤝 联系

- 中间层接口规范：查看 `proto/` 目录
- 问题反馈：创建 GitHub Issue

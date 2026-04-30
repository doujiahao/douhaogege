FROM python:3.12-slim

# 设置工作目录
WORKDIR /app

# 系统依赖
RUN apt-get update && apt-get install -y \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# 复制依赖文件
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制 Protobuf 定义
COPY proto/ ./proto/
RUN python -m grpc_tools.protoc -I./proto \
    --python_out=. \
    --grpc_python_out=. \
    proto/service.proto \
    proto/audio_frame.proto \
    proto/call_event.proto

# 复制应用代码
COPY adapters/ ./adapters/
COPY processors/ ./processors/
COPY middleware/ ./middleware/
COPY managers/ ./managers/
COPY api/ ./api/
COPY web/ ./web/
COPY config/ ./config/
COPY main.py .

# 创建非 root 用户
RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app
USER appuser

# 暴露端口
EXPOSE 8080 9877 41300-41800

# 健康检查
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health')"

# 启动命令
CMD ["python", "main.py"]

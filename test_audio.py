import asyncio
import websockets

async def test_audio():
    uri = "ws://127.0.0.1:61239"
    try:
        async with websockets.connect(uri) as ws:
            print("WebSocket 连接成功!")
            print("等待音频数据...")
            # 尝试接收10个音频帧
            for i in range(10):
                try:
                    # 设置1秒超时
                    data = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    print(f"收到音频帧 #{i+1}，大小: {len(data)} 字节")
                except asyncio.TimeoutError:
                    print(f"超时等待音频帧 #{i+1}")
            print("测试完成")
    except Exception as e:
        print(f"WebSocket 错误: {e}")

if __name__ == "__main__":
    asyncio.run(test_audio())
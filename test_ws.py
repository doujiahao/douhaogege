import asyncio
import websockets

async def test_websocket():
    uri = "ws://127.0.0.1:62139"
    try:
        async with websockets.connect(uri) as ws:
            print("WebSocket 连接成功!")
            # 保持连接3秒
            await asyncio.sleep(3)
            print("WebSocket 连接正常")
    except Exception as e:
        print(f"WebSocket 连接失败: {e}")

if __name__ == "__main__":
    asyncio.run(test_websocket())
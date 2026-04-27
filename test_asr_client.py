#!/usr/bin/env python3
"""
健壮的 WAV 客户端，连接 WebSocket 接收 Protobuf AudioFrame（每个帧是一个微型 WAV 文件），
支持指数退避重连，接收与处理解耦，防止队列爆满。
用法: python robust_asr_client_wav.py [--uri ws://...] [--save-pcm-dir ./pcm_frames]
"""

import asyncio
import websockets
import sys
import argparse
import os
import io
import wave
from datetime import datetime

try:
    import asr_pb2
except ImportError:
    print("错误: 未找到 asr_pb2.py，请先生成: protoc --python_out=. asr.proto")
    sys.exit(1)


def extract_pcm_from_wav(wav_bytes: bytes) -> bytes:
    """
    从微型 WAV 文件中提取 PCM 数据（s16le）。
    返回纯 PCM 字节，如果解析失败则返回空字节。
    """
    try:
        with wave.open(io.BytesIO(wav_bytes), 'rb') as wf:
            # 可以顺便获取参数供调试
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            pcm_data = wf.readframes(nframes)
            # 可选：打印参数验证（调试用）
            # print(f"  WAV: {nchannels}ch, {sampwidth*8}bit, {framerate}Hz, {nframes} frames")
            return pcm_data
    except Exception as e:
        print(f"WAV 解析失败: {e}")
        return b''


class WavAudioProcessor:
    """可扩展的音频处理器，默认只打印信息，可继承后实现自定义处理（如调用 ASR）"""
    def __init__(self, save_pcm_dir=None):
        self.save_pcm_dir = save_pcm_dir
        if save_pcm_dir:
            os.makedirs(save_pcm_dir, exist_ok=True)
        self.frame_count = 0

    async def process(self, frame: asr_pb2.AudioFrame):
        """处理单个 AudioFrame，frame.data 是 WAV 格式"""
        self.frame_count += 1
        seq = frame.sequence_number
        speaker = frame.speaker_id
        role = frame.speaker_role
        is_last = frame.is_last

        # 提取 PCM
        pcm_data = extract_pcm_from_wav(frame.data)
        pcm_len = len(pcm_data)
        duration_ms = int(pcm_len / 2 / 16000 * 1000)  # 16kHz, 16bit

        print(f"[帧 {self.frame_count}] 序号={seq}, 说话人={speaker}, 角色={role}, "
              f"is_last={is_last}, WAV大小={len(frame.data)}字节, PCM大小={pcm_len}字节, "
              f"时长≈{duration_ms}ms")

        # 可选：保存 PCM 到文件
        if self.save_pcm_dir:
            filename = os.path.join(self.save_pcm_dir, f"frame_{seq:06d}.pcm")
            with open(filename, 'wb') as f:
                f.write(pcm_data)
            # print(f"  已保存 PCM: {filename}")

        # 在这里可以扩展：将 pcm_data 喂给 VAD/ASR 服务
        # 例如调用 rtmp_server.py 中的 ASRClient 进行识别


async def robust_websocket_client(uri, processor, max_retries=20, base_delay=1.0, max_pending_frames=200):
    """
    带重连的 WebSocket 客户端
    :param uri: WebSocket 地址，例如 ws://127.0.0.1:9876
    :param processor: 处理器实例，需要实现 process(frame) 协程或普通函数
    :param max_retries: 最大重试次数
    :param base_delay: 基础退避延迟（秒）
    :param max_pending_frames: 接收队列最大长度
    """
    attempt = 0
    while True:
        attempt += 1
        try:
            async with websockets.connect(
                uri,
                ping_interval=20,
                ping_timeout=20,
                close_timeout=5,
                max_queue=128
            ) as ws:
                print(f"✅ 连接成功 (尝试 #{attempt})")
                frame_queue = asyncio.Queue(maxsize=max_pending_frames)

                async def receiver():
                    try:
                        async for message in ws:
                            try:
                                await frame_queue.put(message)
                            except asyncio.QueueFull:
                                print("⚠️ 警告: 接收队列已满，丢弃一个帧")
                    except websockets.exceptions.ConnectionClosedOK:
                        print("连接正常关闭 (1000)")
                    except websockets.exceptions.ConnectionClosedError as e:
                        print(f"连接异常关闭: {e}")
                    except Exception as e:
                        print(f"接收器未知异常: {e}")
                    finally:
                        print("接收循环结束")

                async def processor_loop():
                    while True:
                        data = await frame_queue.get()
                        frame = asr_pb2.AudioFrame()
                        try:
                            frame.ParseFromString(data)
                            # 调用用户处理器（支持协程和普通函数）
                            if asyncio.iscoroutinefunction(processor.process):
                                await processor.process(frame)
                            else:
                                processor.process(frame)
                            frame_queue.task_done()
                        except Exception as e:
                            print(f"处理帧时出错: {e}")

                await asyncio.gather(receiver(), processor_loop())
                # 正常退出则重置尝试计数（当服务端主动关闭时，重新连接）
                attempt = 0
                continue  # 重新连接

        except (websockets.exceptions.ConnectionClosedError,
                websockets.exceptions.ConnectionClosedOK,
                websockets.exceptions.InvalidStatusCode,
                ConnectionRefusedError,
                OSError) as e:
            print(f"连接失败 (尝试 #{attempt}): {type(e).__name__}: {e}")
            if attempt >= max_retries:
                print("已达最大重试次数，退出。")
                break
            delay = base_delay * (2 ** min(attempt, 6)) + (0.1 * attempt)
            print(f"将在 {delay:.2f} 秒后重试...")
            await asyncio.sleep(delay)

        except Exception as e:
            print(f"未预料的错误: {e}，停止重连。")
            break


def parse_args():
    parser = argparse.ArgumentParser(description="WebSocket 客户端，接收 Protobuf + WAV 音频帧")
    parser.add_argument("--uri", default="ws://127.0.0.1:41600", help="WebSocket 服务地址")
    parser.add_argument("--save-pcm-dir", default=None, help="保存解码后的 PCM 文件的目录（可选）")
    return parser.parse_args()


async def main():
    args = parse_args()
    processor = WavAudioProcessor(save_pcm_dir=args.save_pcm_dir)
    await robust_websocket_client(args.uri, processor)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n👋 客户端已停止")
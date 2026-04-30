#!/usr/bin/env python3
"""
模拟中间层服务 - 用于测试音频中转服务
替代真实的 jeegc 中间层，接收数据但不做实际处理
"""

import asyncio
import logging
from datetime import datetime
from typing import Dict, Any
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
import uvicorn

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# 创建 FastAPI 应用
app = FastAPI(
    title="模拟中间层服务",
    description="用于测试音频中转服务的模拟中间层",
    version="1.0.0"
)

# 存储数据（内存中）
received_data = {
    "call_events": [],
    "audio_segments": [],
    "stats": {
        "total_calls": 0,
        "total_segments": 0,
        "last_received": None
    }
}


@app.get("/")
async def root():
    """根路径"""
    return {
        "service": "mock-middleware",
        "version": "1.0.0",
        "description": "模拟中间层服务，用于测试音频中转",
        "endpoints": {
            "/health": "健康检查",
            "/api/v1/call/events": "接收通话事件 (POST)",
            "/api/v1/audio/segment": "接收音频段 (POST)",
            "/api/v1/audio/batch": "批量接收音频段 (POST)",
            "/api/v1/call/{call_id}/status": "查询通话状态 (GET)",
            "/stats": "查看接收统计 (GET)",
            "/clear": "清空数据 (POST)"
        }
    }


@app.get("/health")
async def health_check():
    """健康检查"""
    return {"status": "healthy", "timestamp": datetime.now().isoformat()}


@app.post("/api/v1/call/events")
async def receive_call_event(event: Dict[str, Any]):
    """接收通话事件"""
    event["received_at"] = datetime.now().isoformat()
    received_data["call_events"].append(event)
    received_data["stats"]["total_calls"] += 1
    received_data["stats"]["last_received"] = datetime.now().isoformat()

    logger.info(f"收到通话事件: {event.get('call_id', 'unknown')}, 类型: {event.get('event_type', 'unknown')}")

    # 模拟处理延迟
    await asyncio.sleep(0.01)

    return {
        "success": True,
        "message": "事件接收成功",
        "event_id": event.get("call_id", "")
    }


@app.post("/api/v1/audio/segment")
async def receive_audio_segment(segment: Dict[str, Any]):
    """接收单个音频段"""
    segment["received_at"] = datetime.now().isoformat()
    # 解码 base64 音频数据（如果有）
    if "audio_data" in segment:
        import base64
        try:
            audio_bytes = base64.b64decode(segment["audio_data"])
            segment["audio_size_bytes"] = len(audio_bytes)
            segment["audio_data"] = "[base64_encoded]"  # 替换为标记，避免日志过大
        except Exception as e:
            segment["audio_decode_error"] = str(e)

    received_data["audio_segments"].append(segment)
    received_data["stats"]["total_segments"] += 1
    received_data["stats"]["last_received"] = datetime.now().isoformat()

    logger.info(f"收到音频段: call_id={segment.get('call_id', 'unknown')}, "
                f"speaker={segment.get('speaker_role', 'unknown')}, "
                f"seq={segment.get('metadata', {}).get('sequence', '?')}")

    # 模拟处理延迟
    await asyncio.sleep(0.005)

    return {
        "success": True,
        "message": "音频段接收成功",
        "segment_received": True
    }


@app.post("/api/v1/audio/batch")
async def receive_audio_batch(batch: Dict[str, Any]):
    """批量接收音频段"""
    segments = batch.get("segments", [])
    received_count = 0

    for segment in segments:
        segment["received_at"] = datetime.now().isoformat()
        if "audio_data" in segment:
            import base64
            try:
                audio_bytes = base64.b64decode(segment["audio_data"])
                segment["audio_size_bytes"] = len(audio_bytes)
                segment["audio_data"] = "[base64_encoded]"  # 替换为标记
            except Exception as e:
                segment["audio_decode_error"] = str(e)

        received_data["audio_segments"].append(segment)
        received_count += 1

    received_data["stats"]["total_segments"] += received_count
    received_data["stats"]["last_received"] = datetime.now().isoformat()

    logger.info(f"批量收到 {received_count} 个音频段")

    return {
        "success": True,
        "message": f"批量接收成功，共 {received_count} 个音频段",
        "received_count": received_count
    }


@app.get("/api/v1/call/{call_id}/status")
async def get_call_status(call_id: str):
    """查询通话状态（模拟）"""
    # 查找该通话的事件
    call_events = [e for e in received_data["call_events"] if e.get("call_id") == call_id]
    call_segments = [s for s in received_data["audio_segments"] if s.get("call_id") == call_id]

    if not call_events and not call_segments:
        raise HTTPException(status_code=404, detail=f"未找到通话 {call_id}")

    # 找出开始和结束事件
    start_events = [e for e in call_events if e.get("event_type") == "CALL_STARTED"]
    end_events = [e for e in call_events if e.get("event_type") == "CALL_ENDED"]

    status = "unknown"
    if end_events:
        status = "ended"
    elif start_events:
        status = "active"

    return {
        "call_id": call_id,
        "status": status,
        "event_count": len(call_events),
        "segment_count": len(call_segments),
        "last_event": call_events[-1] if call_events else None,
        "last_segment": call_segments[-1] if call_segments else None
    }


@app.get("/stats")
async def get_stats():
    """获取接收统计"""
    return {
        "stats": received_data["stats"],
        "summary": {
            "total_call_events": len(received_data["call_events"]),
            "total_audio_segments": len(received_data["audio_segments"]),
            "recent_calls": [
                {
                    "call_id": e.get("call_id"),
                    "event_type": e.get("event_type"),
                    "received_at": e.get("received_at")
                }
                for e in received_data["call_events"][-5:]
            ],
            "recent_segments": [
                {
                    "call_id": s.get("call_id"),
                    "speaker_role": s.get("speaker_role"),
                    "sequence": s.get("metadata", {}).get("sequence"),
                    "received_at": s.get("received_at")
                }
                for s in received_data["audio_segments"][-10:]
            ]
        }
    }


@app.post("/clear")
async def clear_data():
    """清空所有接收的数据"""
    received_data["call_events"].clear()
    received_data["audio_segments"].clear()
    received_data["stats"]["total_calls"] = 0
    received_data["stats"]["total_segments"] = 0
    received_data["stats"]["last_received"] = None

    logger.info("已清空所有接收数据")

    return {"success": True, "message": "数据已清空"}


if __name__ == "__main__":
    logger.info("启动模拟中间层服务...")
    logger.info("服务地址: http://localhost:8083")
    logger.info("API 根路径: http://localhost:8083/api/v1/")
    logger.info("管理界面: http://localhost:8083/docs")

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8083,
        log_level="info"
    )
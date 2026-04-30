"""
FastAPI HTTP API
"""

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import logging
from typing import Optional, List
from pydantic import BaseModel
import uvicorn

import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from managers import get_service_manager
from config import get_settings

logger = logging.getLogger(__name__)

# 获取项目根目录
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(PROJECT_ROOT, 'web', 'static')

# 创建 FastAPI 应用
app = FastAPI(
    title="Audio Relay Service API",
    description="音频中转服务管理 API",
    version="1.0.0"
)

# 挂载静态文件目录
if os.path.exists(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    logger.info(f"静态文件目录已挂载: {STATIC_DIR}")


# ========== Pydantic 模型 ==========
class ConfigUpdate(BaseModel):
    """配置更新模型"""
    section: str
    params: dict


class CallAction(BaseModel):
    """通话操作模型"""
    call_id: str
    action: str


class AudioConfigUpdate(BaseModel):
    """音频配置更新模型"""
    energy_threshold: Optional[int] = None
    silence_timeout: Optional[float] = None
    vad_aggressiveness: Optional[int] = None


# ========== 首页和静态文件 ==========
@app.get("/")
async def index():
    """首页 - 返回 Web 管理界面"""
    index_path = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    else:
        return JSONResponse({
            "service": "Audio Relay Service",
            "version": "1.0.0",
            "status": "running",
            "message": "Web interface not found. API available at /api/",
            "endpoints": {
                "health": "/health",
                "stats": "/api/v1/stats",
                "calls": "/api/v1/calls/active",
                "config": "/api/v1/config"
            }
        })


# ========== 健康检查 ==========
@app.get("/health")
async def health_check():
    """健康检查"""
    return {
        "status": "healthy",
        "service": "audio-relay"
    }


# ========== 统计信息 ==========
@app.get("/api/v1/stats")
async def get_stats():
    """获取服务统计信息"""
    manager = get_service_manager()
    stats = manager.get_stats()
    return JSONResponse(stats)


# ========== 活跃通话 ==========
@app.get("/api/v1/calls/active")
async def get_active_calls():
    """获取活跃通话列表"""
    manager = get_service_manager()
    calls = manager.get_active_calls()
    return JSONResponse({"calls": calls, "count": len(calls)})


# ========== 通话操作 ==========
@app.post("/api/v1/calls/action")
async def call_action(action: CallAction):
    """执行通话操作"""
    manager = get_service_manager()

    if action.action == "hangup":
        success = await manager.hangup_call(action.call_id)
        return JSONResponse({
            "success": success,
            "message": "通话已挂断" if success else "挂断失败"
        })
    else:
        raise HTTPException(status_code=400, detail=f"未知操作: {action.action}")


# ========== 配置管理 ==========
@app.get("/api/v1/config")
async def get_config():
    """获取当前配置（隐藏敏感信息）"""
    settings = get_settings()
    config = settings.to_dict()
    return JSONResponse(config)


@app.post("/api/v1/config")
async def update_config(update: ConfigUpdate):
    """更新配置"""
    settings = get_settings()

    success = settings.update(update.section, **update.params)

    if success:
        return JSONResponse({
            "success": True,
            "message": "配置已更新"
        })
    else:
        raise HTTPException(status_code=400, detail="配置更新失败")


# ========== 音频配置 ==========
@app.get("/api/v1/audio/config")
async def get_audio_config():
    """获取音频配置"""
    settings = get_settings()
    return JSONResponse({
        "energy_threshold": settings.config.audio.energy_threshold,
        "silence_timeout": settings.config.audio.silence_timeout,
        "vad_aggressiveness": settings.config.audio.vad_aggressiveness,
        "max_speech_sec": settings.config.audio.max_speech_sec
    })


@app.post("/api/v1/audio/config")
async def update_audio_config(config: AudioConfigUpdate):
    """更新音频配置（实时生效）"""
    manager = get_service_manager()
    settings = get_settings()

    updates = {}
    if config.energy_threshold is not None:
        updates['energy_threshold'] = config.energy_threshold
        settings.config.audio.energy_threshold = config.energy_threshold
    if config.silence_timeout is not None:
        updates['silence_timeout'] = config.silence_timeout
        settings.config.audio.silence_timeout = config.silence_timeout
    if config.vad_aggressiveness is not None:
        updates['vad_aggressiveness'] = config.vad_aggressiveness
        settings.config.audio.vad_aggressiveness = config.vad_aggressiveness

    # 应用到所有活跃通话
    manager.update_audio_config(**updates)

    # 保存配置
    settings.save()

    return JSONResponse({
        "success": True,
        "message": "音频配置已更新",
        "updates": updates
    })


# ========== 启动 API 服务 ==========
def start_api_server(host: str = "0.0.0.0", port: int = 8080):
    """启动 FastAPI 服务器"""
    logger.info(f"启动 HTTP API 服务: http://{host}:{port}")

    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="info"
    )

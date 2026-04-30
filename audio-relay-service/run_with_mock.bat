@echo off
REM 音频中转服务 + 模拟中间层启动脚本
REM 作者: Claude
REM 日期: 2026-04-30

echo ========================================
echo   音频中转服务启动脚本 (带模拟中间层)
echo ========================================

REM 检查Python
python --version >nul 2>&1
if errorlevel 1 (
    echo 错误: 未找到Python，请确保Python已安装并添加到PATH
    pause
    exit /b 1
)

REM 检查依赖
echo.
echo 1. 检查Python依赖...
if not exist "requirements.txt" (
    echo 错误: 未找到 requirements.txt
    pause
    exit /b 1
)

REM 安装依赖（如果尚未安装）
echo   正在检查/安装依赖...
pip install -r requirements.txt > pip_install.log 2>&1
if errorlevel 1 (
    echo 警告: 依赖安装可能有问题，查看 pip_install.log 了解详情
) else (
    echo   依赖检查完成
)

REM 检查配置文件
echo.
echo 2. 检查配置文件...
if not exist "config\config.yaml" (
    echo 错误: 未找到配置文件 config\config.yaml
    pause
    exit /b 1
)

echo   配置文件存在，中间层URL已指向: http://localhost:8081/api

REM 启动模拟中间层（后台）
echo.
echo 3. 启动模拟中间层服务 (端口: 8081)...
start "模拟中间层" cmd /c "python mock_middleware.py"

echo   模拟中间层启动中，等待3秒...
timeout /t 3 /nobreak >nul

REM 启动音频中转服务
echo.
echo 4. 启动音频中转服务 (端口: 8080)...
echo   Web管理界面: http://localhost:8080
echo   WebSocket: ws://localhost:9877
echo   模拟中间层管理: http://localhost:8081/docs
echo.
echo ========================================
echo   按 Ctrl+C 停止所有服务
echo ========================================
echo.

REM 启动主服务
python main.py

REM 清理（如果主服务退出）
echo.
echo 主服务已停止，正在清理...
taskkill /F /FI "WINDOWTITLE eq 模拟中间层" >nul 2>&1
echo 所有服务已停止
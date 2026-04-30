@echo off
REM Audio Relay Service Startup Script (English only)
REM Author: Claude
REM Date: 2026-04-30

echo ========================================
echo   Audio Relay Service Startup Script
echo   (with Mock Middleware)
echo ========================================

REM Check Python
echo.
echo 1. Checking Python...
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python not found. Please ensure Python is installed and in PATH.
    pause
    exit /b 1
)

REM Check dependencies
echo.
echo 2. Checking Python dependencies...
if not exist "requirements.txt" (
    echo ERROR: requirements.txt not found
    pause
    exit /b 1
)

REM Install dependencies if needed
echo    Installing/checking dependencies...
pip install -r requirements.txt > pip_install.log 2>&1
if errorlevel 1 (
    echo    Warning: There may be issues with dependency installation
    echo    Check pip_install.log for details
) else (
    echo    Dependencies check completed
)

REM Check config file
echo.
echo 3. Checking configuration file...
if not exist "config\config.yaml" (
    echo ERROR: config\config.yaml not found
    pause
    exit /b 1
)

echo    Config file exists. Middleware URL points to: http://localhost:8083/api

REM Start mock middleware
echo.
echo 4. Starting Mock Middleware (port: 8083)...
start "Mock Middleware" cmd /c "python mock_middleware.py"

echo    Mock middleware starting, waiting 3 seconds...
timeout /t 3 /nobreak >nul

REM Start main service
echo.
echo 5. Starting Audio Relay Service (port: 8080)...
echo    Web Admin: http://localhost:8080
echo    WebSocket: ws://localhost:9877
echo    Mock Middleware API Docs: http://localhost:8083/docs
echo.
echo ========================================
echo    Press Ctrl+C to stop all services
echo ========================================
echo.

REM Start main service
python main.py

REM Cleanup (if main service exits)
echo.
echo Main service stopped. Cleaning up...
taskkill /F /FI "WINDOWTITLE eq Mock Middleware" >nul 2>&1
echo All services stopped.
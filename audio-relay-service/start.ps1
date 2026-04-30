# PowerShell script to start Audio Relay Service with Mock Middleware
# Author: Claude
# Date: 2026-04-30

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "   Audio Relay Service Startup Script" -ForegroundColor Cyan
Write-Host "   (with Mock Middleware)" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan

# Check Python
Write-Host ""
Write-Host "1. Checking Python..."
try {
    $pythonVersion = python --version 2>&1
    Write-Host "   Python found: $pythonVersion" -ForegroundColor Green
} catch {
    Write-Host "ERROR: Python not found. Please ensure Python is installed and in PATH." -ForegroundColor Red
    Read-Host "Press Enter to exit"
    exit 1
}

# Check dependencies
Write-Host ""
Write-Host "2. Checking Python dependencies..."
if (-not (Test-Path "requirements.txt")) {
    Write-Host "ERROR: requirements.txt not found" -ForegroundColor Red
    Read-Host "Press Enter to exit"
    exit 1
}

# Install dependencies if needed
Write-Host "   Installing/checking dependencies..."
pip install -r requirements.txt 2>&1 | Out-Null
if ($LASTEXITCODE -eq 0) {
    Write-Host "   Dependencies check completed" -ForegroundColor Green
} else {
    Write-Host "   Warning: There may be issues with dependency installation" -ForegroundColor Yellow
    Write-Host "   Check pip_install.log for details" -ForegroundColor Yellow
}

# Check config file
Write-Host ""
Write-Host "3. Checking configuration file..."
if (-not (Test-Path "config\config.yaml")) {
    Write-Host "ERROR: config\config.yaml not found" -ForegroundColor Red
    Read-Host "Press Enter to exit"
    exit 1
}

Write-Host "   Config file exists. Middleware URL points to: http://localhost:8083/api" -ForegroundColor Green

# Start mock middleware
Write-Host ""
Write-Host "4. Starting Mock Middleware (port: 8083)..."

# Start mock middleware in background
$mockMiddlewareJob = Start-Job -ScriptBlock {
    cd $using:PWD
    python mock_middleware.py
} -Name "MockMiddleware"

Write-Host "   Mock middleware starting, waiting 3 seconds..."
Start-Sleep -Seconds 3

# Start main service
Write-Host ""
Write-Host "5. Starting Audio Relay Service (port: 8080)..." -ForegroundColor Yellow
Write-Host "   Web Admin: http://localhost:8080" -ForegroundColor Yellow
Write-Host "   WebSocket: ws://localhost:9877" -ForegroundColor Yellow
Write-Host "   Mock Middleware API Docs: http://localhost:8083/docs" -ForegroundColor Yellow
Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "   Press Ctrl+C to stop all services" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# Start main service
try {
    python main.py
} finally {
    # Cleanup
    Write-Host ""
    Write-Host "Main service stopped. Cleaning up..." -ForegroundColor Yellow

    # Stop mock middleware job
    if ($mockMiddlewareJob.State -eq "Running") {
        Stop-Job -Job $mockMiddlewareJob -Force
        Remove-Job -Job $mockMiddlewareJob
    }

    Write-Host "All services stopped." -ForegroundColor Green
}
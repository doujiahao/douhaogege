# Manual Startup Instructions

If the batch files have encoding issues, follow these manual steps:

## Option 1: Simple Manual Start

### Step 1: Start Mock Middleware (in Terminal 1)
```powershell
# In PowerShell or Command Prompt
python mock_middleware.py
```

### Step 2: Start Audio Relay Service (in Terminal 2)
```powershell
# In a NEW PowerShell or Command Prompt window
python main.py
```

## Option 2: Using PowerShell Script

### Step 1: Run PowerShell Script
```powershell
# Make sure you're in the correct directory
cd "C:\Users\adad\Documents\trae_projects\audio-relay-service"

# Run the PowerShell script
.\start.ps1
```

**Note**: If you get a security error, you may need to change execution policy:
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

## Option 3: Using English Batch File

### Step 1: Run English Batch File
```powershell
# Make sure you're in the correct directory
cd "C:\Users\adad\Documents\trae_projects\audio-relay-service"

# Run the English batch file
.\start.bat
```

## Access Services

Once started, access these URLs:

1. **Audio Relay Web Interface**: http://localhost:8080
2. **Mock Middleware API Docs**: http://localhost:8083/docs
3. **Mock Middleware Health Check**: http://localhost:8083/health
4. **WebSocket**: ws://localhost:9877

## Troubleshooting

### If ports are already in use:
- Check which ports are in use: `netstat -ano | findstr :8080`
- Kill the process: `taskkill /PID <PID> /F`
- Or change ports in `config/config.yaml`

### If FreeSWITCH connection fails:
- Make sure FreeSWITCH is running
- Check `config/config.yaml` connection settings
- Default ESL password is `ClueCon`

### If Python dependencies fail:
```powershell
# Create virtual environment (recommended)
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

## Quick Test Commands

### Test Mock Middleware is working:
```powershell
curl http://localhost:8083/health
```

### Test Audio Relay Service is working:
```powershell
curl http://localhost:8080/health
```

### View received data on Mock Middleware:
```powershell
curl http://localhost:8083/stats
```
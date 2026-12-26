@echo off
cd /d "%~dp0"
if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo Created .env from .env.example (starts safely in DRY_RUN=true mode).
)
echo Starting Auto-Post ^& Content Rewards Hub on http://127.0.0.1:8787 ...
start "" "http://127.0.0.1:8787"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8787

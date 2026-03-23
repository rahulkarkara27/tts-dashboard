@echo off
setlocal

set PROJECT_DIR=C:\Users\rahulkarkara\Projects\TTS dashboard
set LOG_FILE=%PROJECT_DIR%\refresh.log

echo [%date% %time%] Starting TTS Dashboard refresh >> "%LOG_FILE%"

cd /d "%PROJECT_DIR%"

:: Refresh data from Kusto for each time window
python fetch_data.py --days 7  --output data-7d.json  >> "%LOG_FILE%" 2>&1
if %errorlevel% neq 0 (
    echo [%date% %time%] ERROR: fetch_data.py failed (7d) >> "%LOG_FILE%"
    exit /b 1
)

python fetch_data.py --days 30 --output data-30d.json >> "%LOG_FILE%" 2>&1
if %errorlevel% neq 0 (
    echo [%date% %time%] ERROR: fetch_data.py failed (30d) >> "%LOG_FILE%"
    exit /b 1
)

python fetch_data.py --days 90 --output data-90d.json >> "%LOG_FILE%" 2>&1
if %errorlevel% neq 0 (
    echo [%date% %time%] ERROR: fetch_data.py failed (90d) >> "%LOG_FILE%"
    exit /b 1
)

:: Commit and push to GitHub
git add data-7d.json data-30d.json data-90d.json >> "%LOG_FILE%" 2>&1
git diff --staged --quiet
if %errorlevel% neq 0 (
    git commit -m "chore: daily data refresh" >> "%LOG_FILE%" 2>&1
    git push m365core main >> "%LOG_FILE%" 2>&1
    echo [%date% %time%] SUCCESS: data files pushed to GitHub >> "%LOG_FILE%"
) else (
    echo [%date% %time%] No changes in data files, skipping push >> "%LOG_FILE%"
)

echo [%date% %time%] Done >> "%LOG_FILE%"
endlocal

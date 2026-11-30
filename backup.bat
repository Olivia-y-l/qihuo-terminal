@echo off
chcp 65001 >nul
cd /d "%~dp0"
python backup_db.py
pause

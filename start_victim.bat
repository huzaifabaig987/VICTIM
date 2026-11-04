@echo off
cd /d D:\FYP\VICTIM

start "" "C:\Users\NAT\AppData\Local\Programs\Python\Python314\pythonw.exe" "D:\FYP\VICTIM\web_app.py"

timeout /t 4 /nobreak >nul

start "" msedge --app=http://127.0.0.1:5000
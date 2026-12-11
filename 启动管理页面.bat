@echo off
setlocal
set "APP_PORT=8512"
cd /d "%~dp0"
echo ============================================
echo   Examsys Admin Launcher
echo ============================================
echo.
echo Starting standalone admin app...
echo URL: http://localhost:%APP_PORT%
echo This is independent of the exam app login.
echo.
"C:\Users\wanli\AppData\Local\Python\pythoncore-3.14-64\python.exe" -m streamlit run admin_web.py --server.port %APP_PORT%
endlocal
pause

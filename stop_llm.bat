@echo off
REM Tat llama-server cua TFT VN Coach (server do run.bat khoi dong).
REM Chi tat tien trinh llama-server.exe; khong anh huong game hay coach.
taskkill /F /IM llama-server.exe >nul 2>&1
if %ERRORLEVEL%==0 (
  echo Da tat llama-server.
) else (
  echo Khong co llama-server nao dang chay.
)
pause
exit /b 0

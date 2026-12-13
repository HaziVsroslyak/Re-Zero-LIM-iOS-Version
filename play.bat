@echo off
rem Re:Zero Lost in Memories - standalone portable launcher (no Python or Node.js required).
rem Copy the entire viewer\ folder to any Windows 10/11 PC and double-click play.bat to play.
setlocal
cd /d "%~dp0"
title Re:Zero Lost in Memories
set "URL=http://127.0.0.1:5180/"
set "CHROME="
for %%P in ("%ProgramFiles%\Google\Chrome\Application\chrome.exe" "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" "%LocalAppData%\Google\Chrome\Application\chrome.exe") do (
  if not defined CHROME if exist "%%~P" set "CHROME=%%~P"
)

rem If already running on 5180, just open the browser
"%SystemRoot%\System32\curl.exe" -s -f -o nul --max-time 2 "%URL%data/index.json" && (
  if defined CHROME ( start "" "%CHROME%" "%URL%" ) else ( start "" "%URL%" )
  exit /b 0
)

if not exist "dist\index.html" (
  echo Missing dist\index.html. If developing from source, run "npm run build" in viewer\.
  pause
  exit /b 1
)
if not exist "public\data\index.json" (
  echo Missing public\data\index.json. Make sure the full viewer\ folder ^(including public\^) was copied.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0serve.ps1" -Port 5180
if errorlevel 1 (
  echo.
  echo The viewer server stopped with an error.
  pause
)

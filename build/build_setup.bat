@echo off
rem G-PDF 설치 파일 만들기: dist\G-PDF_Setup_버전.exe
cd /d "%~dp0\.."
py -3.13 -m pip install -U nuitka ordered-set zstandard
if errorlevel 1 goto end
py -3.13 build\build.py %*
:end
pause

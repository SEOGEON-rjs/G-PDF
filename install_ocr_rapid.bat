@echo off
cd /d "%~dp0"
echo RapidOCR (PaddleOCR 한국어 모델) 설치 - 약 100MB
echo Windows 내장 OCR만 쓸 거면 설치하지 않아도 됩니다.
py -3.13 -m pip install rapidocr onnxruntime
pause

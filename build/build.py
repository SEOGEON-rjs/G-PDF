# -*- coding: utf-8 -*-
r"""
G-PDF 설치 파일 만들기  (Windows)

  py -3.13 build\build.py              exe 빌드(Nuitka) + 설치 파일(Inno Setup)
  py -3.13 build\build.py --exe-only   exe 폴더까지만 (dist\main.dist)
  py -3.13 build\build.py --setup-only 이미 만든 exe 폴더로 설치 파일만

결과: dist\G-PDF_Setup_<버전>.exe + dist\G-PDF_Setup.exe(고정 이름)
필요: pip install nuitka ordered-set zstandard / Inno Setup 6.3 이상 (https://jrsoftware.org/isdl.php)
GitHub 저장소에 v1.0.0 같은 태그를 올리면 .github/workflows/release.yml 이 같은 일을 자동으로 한다.
"""
import glob
import os
import shutil
import subprocess
import sys

try:                                    # 영어 Windows(빌드 서버) 콘솔에서도 한글 출력이 멈추지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app_info import APP_NAME, APP_VERSION, SOURCE_URL  # noqa: E402


def nuitka():
    cmd = [sys.executable, "-m", "nuitka",
           "--standalone", "--msvc=latest", "--assume-yes-for-downloads",
           "--enable-plugin=pyside6",
           # Qt6 은 인쇄 지원이 플러그인이 아니라 QtPrintSupport 안에 들어 있음 ('printsupport' 플러그인 없음)
           "--include-qt-plugins=sensible,styles,imageformats",
           # Windows 내장 OCR 연결 (설치돼 있으면 함께 넣음)
           *(["--include-package=winrt", "--include-package-data=winrt"] if _has("winrt") else []),
           # RapidOCR 은 크기가 커서(약 100MB) 설치판에서 뺌 — 설치판은 Windows 내장 OCR 사용
           "--nofollow-import-to=rapidocr,onnxruntime,cv2,numpy,tkinter,pytest,pandas,matplotlib,scipy,IPython",
           # PyMuPDF 의 자동 생성 파일(mupdf.py 2.6MB)은 C 로 바꾸면 컴파일러 메모리가 모자람(C1002)
           # → 바이트코드로 넣음 (실제 처리는 C 확장 _mupdf.pyd 가 하므로 속도 차이 거의 없음)
           "--noinclude-custom-mode=pymupdf:bytecode",
           "--include-windows-runtime-dlls=yes",
           "--windows-console-mode=disable",
           f"--windows-icon-from-ico={os.path.join(ROOT, 'assets', 'G-PDF.ico')}",
           "--company-name=SEOGEON", f"--product-name={APP_NAME}",
           f"--file-version={APP_VERSION}", f"--product-version={APP_VERSION}",
           "--file-description=G-PDF PDF viewer and editor",
           "--copyright=Copyright (C) SEOGEON. AGPL-3.0",
           f"--include-data-dir={os.path.join(ROOT, 'assets')}=assets",
           f"--output-dir={os.path.join(ROOT, 'dist')}",
           "--output-filename=G-PDF.exe",
           os.path.join(ROOT, "main.py")]
    print(">", " ".join(cmd))
    subprocess.check_call(cmd, cwd=ROOT)


def _has(mod):
    import importlib.util
    try:
        return importlib.util.find_spec(mod) is not None
    except Exception:
        return False


def find_iscc():
    p = shutil.which("iscc") or shutil.which("ISCC")
    if p:
        return p
    for base in (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        for c in sorted(glob.glob(os.path.join(base, "Inno Setup*", "ISCC.exe")), reverse=True):
            return c
    return None


def setup():
    if not os.path.isfile(os.path.join(ROOT, "dist", "main.dist", "G-PDF.exe")):
        sys.exit("dist\\main.dist\\G-PDF.exe 가 없습니다. 먼저 exe 를 빌드하세요.")
    iscc = find_iscc()
    if not iscc:
        sys.exit("Inno Setup(ISCC.exe)을 찾지 못했습니다. https://jrsoftware.org/isdl.php 에서 설치하세요.")
    cmd = [iscc, f"/DAppVersion={APP_VERSION}", f"/DSourceUrl={SOURCE_URL}",
           os.path.join(ROOT, "build", "G-PDF.iss")]
    print(">", " ".join(cmd))
    subprocess.check_call(cmd, cwd=os.path.join(ROOT, "build"))
    out = os.path.join(ROOT, "dist", f"G-PDF_Setup_{APP_VERSION}.exe")
    shutil.copyfile(out, os.path.join(ROOT, "dist", "G-PDF_Setup.exe"))     # GitHub 최신 링크용 고정 이름
    print("\n완료:", out)


if __name__ == "__main__":
    if SOURCE_URL.rstrip("/").count("/") < 4:
        print("※ app_info.SOURCE_URL 이 저장소 주소가 아닙니다. AGPL 배포 전에 실제 GitHub 저장소 주소로 바꾸세요.\n")
    args = set(sys.argv[1:])
    if "--setup-only" not in args:
        nuitka()
    if "--exe-only" not in args:
        setup()

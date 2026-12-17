# -*- coding: utf-8 -*-
"""
사용 현황 보내기 / 새 버전 안내 — G-Folder 와 같은 구글 시트 서버(Apps Script)를 함께 씀

서버의 '프로그램' 시트에 G-PDF 줄이 처음 실행 때 자동으로 생김.
  최신버전·다운로드URL·안내문구 칸을 채워 두면 낮은 버전 사용자에게 업데이트 안내가 뜸.
  최소버전·상태(중지) 칸은 G-PDF 에서 쓰지 않음 — 막는 기능 없음 (서버가 거부해도 그대로 실행)

보내는 값 (설치 화면의 개인정보 처리 안내와 같아야 함):
  무작위 설치 ID(GP-XXXX-XXXX-XXXX), 프로그램 이름·버전, 윈도우 버전,
  실행 / 실행 중 신호(10분마다) / 종료
보내지 않는 값: PC 이름, 윈도우 계정, 열어 본 파일·문서 내용

끄기: [파일] 메뉴의 '사용 현황 보내기' 체크 해제 (끄면 새 버전 안내도 받지 않음)
환경 변수 GPDF_NO_USAGE=1 이면 보내지 않음 (점검·개발용)
이 모듈은 Qt 를 import 하지 않는다 (작업 스레드에서 호출).
"""
import json
import os
import platform
import re
import secrets
import sys
import urllib.request

from app_info import APP_ID, APP_VERSION

USAGE_URL = ("https://script.google.com/macros/s/AKfycbyI846IOxTahRR8ACNaZjUNjL32169Gs_bEyWj-"
             "Sxuqf_qnwHRn7hwKIgN4um3HrPpY/exec")
USAGE_TOKEN = "SEOGEON-rjs"      # 서버 스크립트의 API_TOKEN 과 같게
HEARTBEAT_MIN = 10               # 실행 중 신호 주기(분)
DOWNLOAD_URL = "https://github.com/SEOGEON-rjs/G-PDF/releases/latest/download/G-PDF_Setup.exe"

_ID_RE = re.compile(r"GP-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}")
_INSTALL_ID = None


def disabled_by_env():
    return os.environ.get("GPDF_NO_USAGE", "").strip() not in ("", "0")


def data_dir():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, APP_ID)
    os.makedirs(d, exist_ok=True)
    return d


def install_id():
    """무작위 설치 ID. 처음 실행할 때 한 번 만들어 %LOCALAPPDATA%\\G-PDF\\G-PDF.id 에 저장"""
    global _INSTALL_ID
    if _INSTALL_ID:
        return _INSTALL_ID
    p = os.path.join(data_dir(), "G-PDF.id")
    try:
        with open(p, encoding="utf-8") as f:
            v = f.read().strip()
        if _ID_RE.fullmatch(v):
            _INSTALL_ID = v
            return v
    except OSError:
        pass
    chars = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"                 # 헷갈리는 0/O/1/I 제외
    v = "GP-" + "-".join("".join(secrets.choice(chars) for _ in range(4)) for _ in range(3))
    try:
        with open(p, "w", encoding="utf-8") as f:
            f.write(v)
    except OSError:
        pass
    _INSTALL_ID = v
    return v


def _edition():
    """설치판(exe)인지 소스 실행인지 — 시트의 OS 칸 끝에 표시"""
    import __main__
    if "__compiled__" in vars(__main__) or getattr(sys, "frozen", False):
        return ""
    return " (source)"


def post(event, timeout=5):
    """event: start | heartbeat | exit. 응답 dict, 실패하면 None (조용히)"""
    if not USAGE_URL or disabled_by_env():
        return None
    data = {"token": USAGE_TOKEN, "event": event, "app_id": APP_ID, "version": APP_VERSION,
            "key": "", "master": True, "pc": install_id(), "os": platform.platform() + _edition(), "user": ""}
    try:
        req = urllib.request.Request(USAGE_URL, data=json.dumps(data).encode("utf-8"),
                                     headers={"Content-Type": "text/plain;charset=utf-8"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def ver_tuple(v):
    out = []
    for p in str(v).split("."):
        try:
            out.append(int(re.match(r"\d*", p).group() or 0))
        except Exception:
            out.append(0)
    while len(out) < 3:
        out.append(0)
    return tuple(out)


def newer_version(res):
    """응답에 지금보다 새 버전이 있으면 (버전, 다운로드 주소, 안내문구), 없으면 None"""
    if not res:
        return None
    latest = str(res.get("latest") or "").strip()
    if latest and ver_tuple(latest) > ver_tuple(APP_VERSION):
        return latest, (res.get("url") or DOWNLOAD_URL), (res.get("note") or "")
    return None

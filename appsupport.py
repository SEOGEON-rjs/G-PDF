# -*- coding: utf-8 -*-
"""프로그램 공용 지원: 오류 기록(로그 파일 + 알림), 한 창에서 열기(단일 실행)"""
import datetime
import faulthandler
import getpass
import json
import os
import re
import sys
import threading
import time
import traceback

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from app_info import APP_ID, APP_NAME, APP_VERSION


# ====================================================================== 로그 폴더
def log_dir():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, APP_ID, "logs")
    os.makedirs(d, exist_ok=True)
    return d


def _log_path():
    return os.path.join(log_dir(), f"error_{datetime.date.today():%Y%m%d}.log")


def write_log(text):
    try:
        with open(_log_path(), "a", encoding="utf-8") as f:
            f.write(f"\n===== {datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {APP_NAME} {APP_VERSION} =====\n")
            f.write(text)
            f.write("\n")
    except Exception:
        pass


def _cleanup_old_logs(days=30):
    try:
        d = log_dir()
        limit = time.time() - days * 86400
        for fn in os.listdir(d):
            p = os.path.join(d, fn)
            if os.path.isfile(p) and os.path.getmtime(p) < limit:
                os.remove(p)
    except Exception:
        pass


class ErrorReporter(QObject):
    """처리되지 않은 오류를 로그 파일에 남기고 화면에 알린다 (같은 오류가 쏟아져도 알림은 몇 초에 한 번)"""
    show = Signal(str)

    def __init__(self):
        super().__init__()
        self._last = 0.0
        self._handler = None
        self.show.connect(self._show)

    def install(self, handler):
        """handler(요약 문구, 로그 경로) — 메인 창이 알림을 띄우는 함수"""
        self._handler = handler
        _cleanup_old_logs()
        try:
            self._fault = open(os.path.join(log_dir(), "crash.log"), "a", encoding="utf-8")
            faulthandler.enable(self._fault)           # 프로그램이 통째로 죽는 경우까지 기록
        except Exception:
            pass
        sys.excepthook = self._hook
        threading.excepthook = lambda a: self._hook(a.exc_type, a.exc_value, a.exc_traceback)

    def _hook(self, et, ev, tb):
        text = "".join(traceback.format_exception(et, ev, tb))
        write_log(text)
        try:
            sys.__stderr__.write(text)
        except Exception:
            pass
        summary = f"{et.__name__}: {ev}"
        self.show.emit(summary[:300])

    def _show(self, summary):
        now = time.time()
        if now - self._last < 5 or self._handler is None:
            return
        self._last = now
        self._handler(summary, _log_path())


# ====================================================================== 한 창에서 열기
class SingleInstance(QObject):
    """이미 G-PDF 가 실행 중이면 파일 경로만 넘기고 끝낸다. 받은 쪽은 새 탭으로 연다"""
    filesReceived = Signal(list)

    def __init__(self):
        super().__init__()
        user = re.sub(r"[^A-Za-z0-9_.-]", "_", getpass.getuser() or "user")
        self.key = f"{APP_ID}-{user}-single"
        self.server = None
        self._bufs = {}

    def forward(self, files):
        sock = QLocalSocket()
        sock.connectToServer(self.key)
        if not sock.waitForConnected(400):
            return False
        if sys.platform == "win32":
            try:   # 이미 떠 있는 창이 앞으로 나올 수 있게 허락
                import ctypes
                ctypes.windll.user32.AllowSetForegroundWindow(-1)
            except Exception:
                pass
        sock.write(json.dumps({"files": files}).encode("utf-8"))
        sock.flush()
        sock.waitForBytesWritten(1500)
        sock.disconnectFromServer()
        return True

    def listen(self):
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        if not self.server.listen(self.key):
            QLocalServer.removeServer(self.key)        # 이전에 비정상 종료돼 남은 이름 정리
            self.server.listen(self.key)
        self.server.newConnection.connect(self._new)

    def _new(self):
        while self.server.hasPendingConnections():
            s = self.server.nextPendingConnection()
            self._bufs[s] = b""
            s.readyRead.connect(lambda s=s: self._read(s))
            s.disconnected.connect(lambda s=s: self._done(s))

    def _read(self, s):
        self._bufs[s] = self._bufs.get(s, b"") + bytes(s.readAll())

    def _done(self, s):
        data = self._bufs.pop(s, b"") + bytes(s.readAll())
        s.deleteLater()
        try:
            files = json.loads(data.decode("utf-8")).get("files", [])
        except Exception:
            files = []
        QTimer.singleShot(0, lambda: self.filesReceived.emit(files))

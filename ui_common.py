# -*- coding: utf-8 -*-
"""공용 UI 부품: 백그라운드 작업 실행(진행률/취소), 알림 토스트, 탐색기 열기"""
import os
import subprocess
import sys
import traceback

from PySide6.QtCore import QEventLoop, QPropertyAnimation, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                               QMessageBox, QProgressDialog, QPushButton)

from engine import Cancelled


# ====================================================================== 작업 스레드
class JobThread(QThread):
    progress = Signal(int, int, str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn
        self.cancel_flag = False
        self.result = None
        self.error = None
        self.cancelled = False

    def run(self):
        try:
            self.result = self.fn(report=lambda a, b, m: self.progress.emit(a, b, m),
                                  cancelled=lambda: self.cancel_flag)
        except Cancelled:
            self.cancelled = True
        except Exception as e:
            traceback.print_exc()
            self.error = str(e) or e.__class__.__name__


def run_job(parent, title, fn):
    """fn(report, cancelled) 를 작업 스레드에서 실행. 진행 창을 띄우고 끝날 때까지 기다린다.
    반환: (성공여부, 결과)  — 취소/실패면 (False, None)"""
    dlg = QProgressDialog(title, "취소", 0, 0, parent)
    dlg.setWindowTitle(title)
    dlg.setWindowModality(Qt.WindowModal)
    dlg.setMinimumDuration(250)
    dlg.setMinimumWidth(420)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    job = JobThread(fn, parent)
    loop = QEventLoop()

    def on_progress(a, b, msg):
        if b > 0:
            dlg.setMaximum(b)
            dlg.setValue(min(a, b))
        dlg.setLabelText(msg)

    job.progress.connect(on_progress)
    job.finished.connect(loop.quit)
    dlg.canceled.connect(lambda: setattr(job, "cancel_flag", True))
    job.start()
    loop.exec()
    dlg.close()
    dlg.deleteLater()
    if job.cancelled:
        return False, None
    if job.error:
        QMessageBox.critical(parent, title, f"작업 중 오류가 발생했습니다.\n\n{job.error}")
        return False, None
    return True, job.result


def run_tasks(parent, title, tasks, total=0):
    """작업 프로세스에서 tasks=[(함수, 인자)] 실행. 진행 창 표시, 취소 가능.
    반환: (성공여부, [결과...])"""
    import procpool

    def fn(report, cancelled):
        return procpool.run(tasks, lambda done, msg: report(done, total, msg), cancelled)
    return run_job(parent, title, fn)


def flatten(results):
    out = []
    for r in results or []:
        if isinstance(r, (list, tuple)):
            out.extend(r)
        elif r is not None:
            out.append(r)
    return out


# ====================================================================== 탐색기
def reveal(path):
    """파일이면 탐색기에서 선택된 상태로, 폴더면 그 폴더를 연다"""
    path = os.path.abspath(path)
    if sys.platform == "win32" and os.path.isfile(path):
        subprocess.Popen(["explorer", "/select,", path])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(path if os.path.isdir(path) else os.path.dirname(path)))


# ====================================================================== 토스트 알림
class Toast(QFrame):
    """창 아래쪽에 잠깐 떴다 사라지는 알림 (버튼 1~2개 가능)"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("Toast")
        self.hide()
        self.label = QLabel()
        self.label.setObjectName("ToastText")
        self.btns = []
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(16, 10, 10, 10)
        self.lay.setSpacing(8)
        self.lay.addWidget(self.label)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade)
        self._fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fx)
        self._anim = QPropertyAnimation(self._fx, b"opacity", self)
        self._anim.finished.connect(self._anim_done)

    def show_message(self, text, actions=(), msec=5000):
        for b in self.btns:
            self.lay.removeWidget(b)
            b.deleteLater()
        self.btns = []
        self.label.setText(text)
        for name, fn in actions:
            b = QPushButton(name)
            b.setObjectName("ToastButton")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda checked=False, fn=fn: (fn(), self.hide()))
            self.lay.addWidget(b)
            self.btns.append(b)
        self.lay.invalidate()
        self.lay.activate()
        self.resize(self.lay.sizeHint())
        self._place()
        self._anim.stop()
        self._fx.setOpacity(1.0)
        self.show()
        self.raise_()
        self._timer.start(msec)

    def _place(self):
        p = self.parentWidget()
        if p is None:
            return
        sb = p.statusBar().height() if hasattr(p, "statusBar") and p.statusBar().isVisible() else 0
        self.move((p.width() - self.width()) // 2, p.height() - sb - self.height() - 24)

    def _fade(self):
        if self.underMouse():
            self._timer.start(1500)
            return
        self._anim.setDuration(400)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _anim_done(self):
        if self._fx.opacity() < 0.05:
            self.hide()

# -*- coding: utf-8 -*-
"""
G-PDF — 실행 진입점

Copyright (C) 2026 서건
This program is free software: you can redistribute it and/or modify it under the terms of
the GNU Affero General Public License as published by the Free Software Foundation,
either version 3 of the License, or (at your option) any later version.
See LICENSE for details.

주의: 작업 프로세스(procpool)는 이 파일을 다시 import 하므로, 맨 위에서는 Qt 등 무거운 모듈을
import 하지 않는다. 모든 준비는 main() 안에서 한다.
"""
import multiprocessing
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    if sys.platform == "win32" and "QT_QPA_PLATFORM" not in os.environ:
        # 윈도우 다크 모드에서도 제목 표시줄·기본 위젯을 밝은 모양으로
        os.environ["QT_QPA_PLATFORM"] = "windows:darkmode=0"

    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QFont, QGuiApplication
    from PySide6.QtWidgets import QApplication

    from app_info import APP_ID, APP_NAME, APP_VERSION, ORG_NAME
    from appsupport import ErrorReporter, SingleInstance
    from style import build_qss, light_palette

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName(ORG_NAME)

    files = [os.path.abspath(a) for a in sys.argv[1:] if os.path.isfile(a)]
    single = SingleInstance()
    if single.forward(files):
        return 0                                   # 이미 실행 중인 창에서 열림

    app.setStyle("Fusion")
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)   # Qt 6.8 이상
    except AttributeError:
        pass
    app.setPalette(light_palette())      # 윈도우 다크 모드여도 밝은 화면 유지
    app.setStyleSheet(build_qss())
    if sys.platform == "win32":
        app.setFont(QFont("Malgun Gothic", 9))
        try:   # 작업 표시줄 아이콘을 python.exe 대신 이 앱으로 묶기
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{ORG_NAME}.{APP_ID}")
        except Exception:
            pass

    from mainwindow import MainWindow
    import procpool

    reporter = ErrorReporter()
    win = MainWindow()
    reporter.install(win.show_error)
    single.filesReceived.connect(win.receive_files)
    single.listen()
    win.show()
    if files:
        win.open_files(files)
    QTimer.singleShot(1500, procpool.warm_up)       # 작업 프로세스를 미리 띄워 둠
    QTimer.singleShot(3000, win.start_usage)          # 사용 현황 보내기·새 버전 확인 (켜져 있을 때)
    code = app.exec()
    procpool.shutdown()
    return code


if __name__ == "__main__":
    multiprocessing.freeze_support()               # exe(Nuitka/PyInstaller)에서 작업 프로세스 실행용
    sys.exit(main())

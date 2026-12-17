# -*- coding: utf-8 -*-
"""전체 화면 스타일 (밝은 테마) — 색은 여기서만 바꾼다"""
import os
import tempfile

ACCENT = "#d93a2b"          # G-PDF 대표 색 (빨강) — 체크·라디오·주 버튼·강조선
SELECT_BG = "#cfe0f8"       # 선택 배경은 눈이 편한 파랑 계열 유지

QSS = """
QMainWindow, QDialog { background: #f4f5f7; }
QWidget { color: #1f2328; }
QToolTip { background: #2b2f36; color: #ffffff; border: none; padding: 5px 8px; border-radius: 4px; }

/* ---------- 리본 ---------- */
QTabWidget#Ribbon::pane { border: none; border-bottom: 1px solid #d9dce1; background: #ffffff; top: 0px; }
QTabWidget#Ribbon > QTabBar { background: #f4f5f7; }
QTabWidget#Ribbon > QTabBar::tab { background: transparent; border: none; padding: 6px 16px 5px 16px;
    margin-left: 2px; color: #4b5563; font-weight: 500; }
QTabWidget#Ribbon > QTabBar::tab:selected { background: #ffffff; color: #111827;
    border: 1px solid #d9dce1; border-bottom: 1px solid #ffffff; border-top-left-radius: 6px;
    border-top-right-radius: 6px; }
QTabWidget#Ribbon > QTabBar::tab:hover:!selected { color: #111827; }
QToolBar#RibbonBar { background: #ffffff; border: none; padding: 4px 6px; spacing: 2px; }
QToolBar#RibbonBar QToolButton { padding: 4px 6px; border-radius: 6px; min-width: 52px; color: #1f2328; }
QToolBar#RibbonBar QToolButton:hover { background: #eef2f7; }
QToolBar#RibbonBar QToolButton:pressed, QToolBar#RibbonBar QToolButton:checked { background: #dbe8fa; }
QToolBar#RibbonBar QToolButton:disabled { color: #a0a6ae; }
QToolBar#RibbonBar::separator { background: #e3e6ea; width: 1px; margin: 6px 6px; }

/* ---------- 문서 탭 ---------- */
QTabWidget#DocTabs::pane { border: none; }
QTabWidget#DocTabs > QTabBar { background: #e9ebee; }
QTabWidget#DocTabs > QTabBar::tab { background: #e9ebee; border: none; border-right: 1px solid #d6d9dd;
    padding: 6px 10px 6px 12px; color: #4b5563; max-width: 260px; }
QTabWidget#DocTabs > QTabBar::tab:selected { background: #ffffff; color: #111827; border-top: 2px solid %(accent)s; }
QTabWidget#DocTabs > QTabBar::tab:hover:!selected { background: #f2f3f5; }

/* ---------- 왼쪽 패널 ---------- */
QTabWidget#SideTabs::pane { border: none; border-right: 1px solid #d9dce1; background: #f7f8fa; }
QTabWidget#SideTabs > QTabBar::tab { background: transparent; border: none; padding: 6px 10px; color: #6b7280; }
QTabWidget#SideTabs > QTabBar::tab:selected { color: #111827; border-bottom: 2px solid %(accent)s; }
QTabWidget#SideTabs > QTabBar::tab:disabled { color: #c0c4ca; }

QListWidget#PageThumbs, QTreeWidget#TocTree { background: #f7f8fa; border: none; }
QListWidget#PageGrid { background: #e8eaed; border: none; }
QListWidget#PageThumbs::item, QListWidget#PageGrid::item { color: #4b5563; border-radius: 6px; padding: 4px; }
QListWidget#PageThumbs::item:hover, QListWidget#PageGrid::item:hover { background: #e6edf7; }
QListWidget#PageThumbs::item:selected, QListWidget#PageGrid::item:selected {
    background: #cfe0f8; color: #0b3d91; }
QTreeWidget#TocTree::item { padding: 3px 0; }
QTreeWidget#TocTree::item:selected { background: #cfe0f8; color: #0b3d91; }

QListWidget#SearchList { background: #ffffff; border: 1px solid #dcdfe3; border-radius: 4px; }
QListWidget#SearchList::item { padding: 4px; border-bottom: 1px solid #f0f1f3; color: #1f2328; }
QListWidget#SearchList::item:selected { background: #cfe0f8; color: #0b3d91; }
QLabel#Muted { color: #6b7280; }

/* ---------- 입력 ---------- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { background: #ffffff; border: 1px solid #cfd3d8;
    border-radius: 4px; padding: 3px 6px; min-height: 20px; selection-background-color: %(accent)s; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border: 1px solid %(accent)s; }
QComboBox { padding-right: 22px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right; width: 20px; border: none; }
QComboBox::down-arrow { image: url(%(down)s); width: 10px; height: 10px; }
QComboBox QAbstractItemView { background: #ffffff; border: 1px solid #cfd3d8; selection-background-color: #dbe8fa;
    selection-color: #0b3d91; outline: none; }
QSpinBox, QDoubleSpinBox { padding-right: 18px; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right;
    width: 18px; border: none; border-left: 1px solid #e3e6ea; border-top-right-radius: 4px; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right;
    width: 18px; border: none; border-left: 1px solid #e3e6ea; border-bottom-right-radius: 4px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover,
QDoubleSpinBox::down-button:hover { background: #eef2f7; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url(%(up)s); width: 8px; height: 8px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url(%(down)s); width: 8px; height: 8px; }
QPushButton { background: #ffffff; border: 1px solid #cfd3d8; border-radius: 5px; padding: 5px 14px; min-height: 20px; }
QPushButton:hover { background: #f2f5f9; border-color: #b9c0c8; }
QPushButton:pressed { background: #e5ebf3; }
QPushButton:disabled { color: #a0a6ae; background: #f4f5f7; }
QPushButton#Primary { background: %(accent)s; color: #ffffff; border: 1px solid %(accent)s; font-weight: bold; }
QPushButton#Primary:hover { background: #c42f21; }
QPushButton#Primary:disabled { background: #eba59e; border-color: #eba59e; }
QGroupBox { border: 1px solid #dcdfe3; border-radius: 6px; margin-top: 10px; padding: 10px 8px 8px 8px; background: #ffffff; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #374151; font-weight: bold; }
QTreeWidget#FileList { background: #ffffff; border: 1px solid #dcdfe3; border-radius: 4px; }
QTreeWidget#FileList::item { padding: 3px 0; }
QTreeWidget#FileList::item:selected { background: #cfe0f8; color: #0b3d91; }
QHeaderView::section { background: #f4f5f7; border: none; border-bottom: 1px solid #dcdfe3; padding: 4px 6px; color: #4b5563; }

/* ---------- 체크박스 / 라디오 (윈도우 다크 모드에서도 잘 보이도록 직접 그림) ---------- */
QCheckBox, QRadioButton { spacing: 7px; }
QCheckBox::indicator, QRadioButton::indicator { width: 16px; height: 16px; }
QCheckBox::indicator:unchecked { image: url(%(cb_off)s); }
QCheckBox::indicator:unchecked:hover { image: url(%(cb_off_hover)s); }
QCheckBox::indicator:checked { image: url(%(cb_on)s); }
QCheckBox::indicator:unchecked:disabled { image: url(%(cb_off_dis)s); }
QCheckBox::indicator:checked:disabled { image: url(%(cb_on_dis)s); }
QRadioButton::indicator:unchecked { image: url(%(rb_off)s); }
QRadioButton::indicator:unchecked:hover { image: url(%(rb_off_hover)s); }
QRadioButton::indicator:checked { image: url(%(rb_on)s); }
QRadioButton::indicator:unchecked:disabled { image: url(%(rb_off_dis)s); }
QRadioButton::indicator:checked:disabled { image: url(%(rb_on_dis)s); }
QCheckBox:disabled, QRadioButton:disabled { color: #a0a6ae; }

/* ---------- 메뉴 ---------- */
QMenu { background: #ffffff; border: 1px solid #d6d9dd; padding: 4px; }
QMenu::item { padding: 6px 24px 6px 10px; border-radius: 4px; color: #1f2328; }
QMenu::item:selected { background: #eef2f7; }
QMenu::item:disabled { color: #a0a6ae; }
QMenu::separator { height: 1px; background: #e6e8eb; margin: 4px 6px; }
QMenu::icon { padding-left: 6px; }

/* ---------- 스크롤바 ---------- */
QScrollBar:vertical { background: transparent; width: 12px; margin: 0; }
QScrollBar::handle:vertical { background: #c4c9cf; border-radius: 4px; min-height: 30px; margin: 2px; }
QScrollBar::handle:vertical:hover { background: #a9b0b8; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 0; }
QScrollBar::handle:horizontal { background: #c4c9cf; border-radius: 4px; min-width: 30px; margin: 2px; }
QScrollBar::handle:horizontal:hover { background: #a9b0b8; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---------- 상태바 ---------- */
QStatusBar { background: #f4f5f7; border-top: 1px solid #d9dce1; }
QStatusBar QLabel { color: #4b5563; }
QStatusBar QToolButton { border: none; padding: 2px; border-radius: 4px; }
QStatusBar QToolButton:hover { background: #e3e7ec; }
QSlider::groove:horizontal { height: 4px; background: #d5d9de; border-radius: 2px; }
QSlider::sub-page:horizontal { background: %(accent)s; border-radius: 2px; }
QSlider::handle:horizontal { background: #ffffff; border: 1px solid #9aa3ad; width: 12px; height: 12px;
    margin: -5px 0; border-radius: 6px; }

/* ---------- 시작 화면 ---------- */
QWidget#StartPage { background: #f4f5f7; }
QLabel#StartTitle { font-size: 24px; font-weight: bold; color: #111827; }
QToolButton#StartTool { background: #ffffff; border: 1px solid #dcdfe3; border-radius: 10px; padding: 12px 6px 8px 6px;
    min-width: 108px; min-height: 84px; color: #1f2328; }
QToolButton#StartTool:hover { border-color: %(accent)s; background: #fff6f5; }
QListWidget#RecentList { background: #ffffff; border: 1px solid #dcdfe3; border-radius: 8px; padding: 4px; }

/* ---------- 토스트 ---------- */
QFrame#Toast { background: #2b2f36; border-radius: 8px; }
QLabel#ToastText { color: #ffffff; }
QPushButton#ToastButton { background: transparent; color: #8cc0ff; border: none; font-weight: bold; padding: 4px 8px; }
QPushButton#ToastButton:hover { color: #b9d8ff; background: #3a4049; }
"""


def _arrow(path, up):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
    pm = QPixmap(40, 40)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor("#5b6470"), 5)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    pts = [QPointF(8, 26), QPointF(20, 14), QPointF(32, 26)] if up else \
        [QPointF(8, 14), QPointF(20, 26), QPointF(32, 14)]
    p.drawPolyline(QPolygonF(pts))
    p.end()
    pm.save(path, "PNG")


def _indicator(path, kind, checked, state):
    """체크박스/라디오 그림. state: normal | hover | disabled"""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
    S = 48
    pm = QPixmap(S, S)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    acc = QColor(ACCENT if state != "disabled" else "#e9a79f")
    border = QColor("#8a929c" if state == "normal" else (ACCENT if state == "hover" else "#c5cad0"))
    box = QRectF(3, 3, S - 6, S - 6)
    if kind == "cb":
        if checked:
            p.setPen(Qt.NoPen)
            p.setBrush(acc)
            p.drawRoundedRect(box, 8, 8)
            pen = QPen(QColor("#ffffff"), 6)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPolyline(QPolygonF([QPointF(12, 25), QPointF(20.5, 33), QPointF(36, 15)]))
        else:
            p.setPen(QPen(border, 3))
            p.setBrush(QColor("#ffffff" if state != "disabled" else "#f1f2f4"))
            p.drawRoundedRect(box.adjusted(1.5, 1.5, -1.5, -1.5), 7, 7)
    else:
        if checked:
            p.setPen(QPen(acc, 3.5))
            p.setBrush(QColor("#ffffff"))
            p.drawEllipse(box.adjusted(1.5, 1.5, -1.5, -1.5))
            p.setPen(Qt.NoPen)
            p.setBrush(acc)
            p.drawEllipse(QPointF(S / 2, S / 2), 10, 10)
        else:
            p.setPen(QPen(border, 3))
            p.setBrush(QColor("#ffffff" if state != "disabled" else "#f1f2f4"))
            p.drawEllipse(box.adjusted(1.5, 1.5, -1.5, -1.5))
    p.end()
    pm.save(path, "PNG")


def light_palette():
    """윈도우가 다크 모드여도 프로그램은 항상 밝은 화면으로"""
    from PySide6.QtGui import QColor, QPalette
    pal = QPalette()
    roles = {
        QPalette.Window: "#f4f5f7", QPalette.WindowText: "#1f2328", QPalette.Base: "#ffffff",
        QPalette.AlternateBase: "#f7f8fa", QPalette.ToolTipBase: "#2b2f36", QPalette.ToolTipText: "#ffffff",
        QPalette.PlaceholderText: "#9aa1a9", QPalette.Text: "#1f2328", QPalette.Button: "#ffffff",
        QPalette.ButtonText: "#1f2328", QPalette.BrightText: "#ffffff", QPalette.Highlight: SELECT_BG,
        QPalette.HighlightedText: "#0b3d91", QPalette.Link: ACCENT, QPalette.Light: "#ffffff",
        QPalette.Midlight: "#e9ebee", QPalette.Mid: "#c9ced4", QPalette.Dark: "#a3aab2", QPalette.Shadow: "#7d858f",
    }
    for role, c in roles.items():
        pal.setColor(QPalette.All, role, QColor(c))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor("#a0a6ae"))
    return pal


STYLE_VERSION = "3"     # 그림을 바꾸면 숫자를 올려 임시 폴더 그림을 새로 만들게 함


def build_qss():
    """콤보/스핀 화살표 이미지를 임시 폴더에 만들고 스타일시트 완성 (QApplication 생성 후 호출)"""
    folder = os.path.join(tempfile.gettempdir(), "G-PDF_style_" + STYLE_VERSION)
    os.makedirs(folder, exist_ok=True)
    files = {}

    def make(key, fn, *args):
        path = os.path.join(folder, key + ".png")
        if not os.path.exists(path):
            fn(path, *args)
        files[key] = path.replace("\\", "/")

    make("up", _arrow, True)
    make("down", _arrow, False)
    for kind in ("cb", "rb"):
        make(f"{kind}_off", _indicator, kind, False, "normal")
        make(f"{kind}_off_hover", _indicator, kind, False, "hover")
        make(f"{kind}_on", _indicator, kind, True, "normal")
        make(f"{kind}_off_dis", _indicator, kind, False, "disabled")
        make(f"{kind}_on_dis", _indicator, kind, True, "disabled")
    return QSS % dict(accent=ACCENT, **files)

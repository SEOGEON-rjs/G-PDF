# -*- coding: utf-8 -*-
"""메인 창: 리본(홈/페이지/변환), 문서 탭, 하단 상태바(페이지 이동·배율), 저장 흐름, 도구 실행"""
import os
import re
import sys

from PySide6.QtCore import QRect, QRectF, QSettings, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QFont, QIcon, QIntValidator, QKeySequence, QPainter
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                               QPlainTextEdit, QProgressDialog, QSplitter, QStackedWidget, QStyle,
                               QStyledItemDelegate, QTabWidget, QToolBar, QToolButton, QVBoxLayout,
                               QWidget)

import engine as E
import usage
import pymupdf
import icons
from app_info import APP_ID, APP_NAME, APP_VERSION, AUTHOR, COPYRIGHT_YEAR, OLD_APP_IDS, ORG_NAME, SOURCE_URL
from dialogs import (CompareDialog, CompressDialog, ExtractDialog, OcrDialog, HeaderFooterDialog, ImagesToPdfDialog, MergeDialog,
                     PrintOptionsDialog, ScaleDialog, ToImageDialog, WatermarkDialog)
from pages import OPEN_DOCS, PagePanel
from renderer import Renderer
from sidebar import LayerPanel, SearchPanel, TocPanel
from ui_common import Toast, reveal, run_job, run_tasks
from viewer import DocView

MAX_RECENT = 12
ZOOM_PRESETS = ["폭 맞춤", "쪽 맞춤", "25%", "50%", "75%", "100%", "125%", "150%", "200%", "300%", "400%", "800%"]


# ================================================================ 문서 탭
class DocTab(QWidget):
    def __init__(self, doc, renderer, win, grid_w=160):
        super().__init__()
        self.doc = doc
        self.win = win
        self.view = DocView(doc, renderer)
        self.thumbs = PagePanel(doc, renderer, grid=False, thumb_w=104)
        self.grid = PagePanel(doc, renderer, grid=True, thumb_w=grid_w)
        self.toc = TocPanel(doc)
        self.search = SearchPanel(doc)

        self.side = QTabWidget()
        self.side.setObjectName("SideTabs")
        self.side.setDocumentMode(True)
        self.side.addTab(self.thumbs, "페이지")
        self.side.addTab(self.toc, "목차")
        self.side.addTab(self.search, "검색")
        self.layers = LayerPanel(doc)
        if not self.layers.empty:              # 레이어가 있는 도면 PDF만
            self.side.addTab(self.layers, "레이어")
        self.layers.changed.connect(self._layers_changed)
        self._update_toc_tab()

        self.center = QStackedWidget()
        self.center.addWidget(self.view)
        self.center.addWidget(self.grid)

        self.split = QSplitter(Qt.Horizontal)
        self.split.setHandleWidth(1)
        self.split.addWidget(self.side)
        self.split.addWidget(self.center)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([170, 1000])
        self.split.setCollapsible(1, False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.split)

        self.view.pageChanged.connect(self.thumbs.set_current)
        self.thumbs.pageActivated.connect(self.view.go_to_page)
        self.grid.pageActivated.connect(self._grid_open)
        self.toc.entryClicked.connect(self.view.go_to_page)
        self.search.hitsChanged.connect(self.view.set_search_hits)
        self.search.gotoHit.connect(self._goto_hit)
        for panel in (self.thumbs, self.grid):
            panel.moveRequested.connect(lambda rows, t: win.move_pages(self, rows, t))
            panel.insertFilesRequested.connect(lambda paths, at: win.insert_files(self, paths, at))
            panel.insertRefsRequested.connect(lambda src, rows, at: win.insert_from_doc(self, src, rows, at))
            panel.deleteRequested.connect(win.delete_pages)
            panel.contextRequested.connect(lambda pos, p=panel: win.page_menu(self, p, pos))
            panel.copyRequested.connect(lambda: win.copy_pages(self))
            panel.pasteRequested.connect(lambda: win.paste_pages(self))
        self.grid.sizeChangeRequested.connect(self._grid_size)

    # ---------- 보기 전환
    def is_grid(self):
        return self.center.currentWidget() is self.grid

    def show_grid(self, on):
        if on == self.is_grid():
            return
        if on:
            self.center.setCurrentWidget(self.grid)
            self.grid.clearSelection()
            self.grid.set_current(self.view.cur_page)
            self.grid.setFocus()
        else:
            self.center.setCurrentWidget(self.view)
            self.view.setFocus()
        self.win._update_state()

    def _grid_open(self, i):
        self.show_grid(False)
        self.view.go_to_page(i)

    def _grid_size(self, w):
        self.grid.set_thumb_width(w)
        self.win.settings.setValue("grid_w", self.grid.thumb_w)

    def _goto_hit(self, page, rect):
        if self.is_grid():
            self.show_grid(False)
        self.view.center_on_text_rect(page, rect)

    def _layers_changed(self):
        self.view.invalidate_renders()
        for panel in (self.thumbs, self.grid):
            panel._cache.clear()
            panel.rebuild(keep_selection=True)

    def _update_toc_tab(self):
        self.side.setTabEnabled(1, not self.toc.empty)
        self.side.setTabToolTip(1, "목차(책갈피)가 없는 문서입니다" if self.toc.empty else "")

    # ---------- 선택
    def active_panel(self):
        return self.grid if self.is_grid() else self.thumbs

    def selected_rows(self):
        rows = self.active_panel().selected_rows()
        return rows or [self.view.cur_page]

    def explicit_selection(self):
        rows = self.active_panel().selected_rows()
        return rows if len(rows) > 1 else []

    # ---------- 편집 후 갱신
    def after_edit(self, select_rows=None, keep_page=None):
        if keep_page is None and select_rows:
            keep_page = select_rows[0]
        self.view.rebuild(keep_page)
        self.thumbs.rebuild(select_rows=select_rows or [])
        self.grid.rebuild(select_rows=select_rows or [])
        self.toc.reload()
        self._update_toc_tab()
        self.search.reset()
        self.win.doc_changed(self)

    def rotate_view(self, delta):
        self.view.rotate_view(delta)
        self.thumbs.set_view_rotation(self.view.rot)
        self.grid.set_view_rotation(self.view.rot)

    def replace_doc(self, newdoc):
        """저장 후 새로 연 문서로 교체 (화면 위치·배율 유지)"""
        old = self.doc
        page = self.view.cur_page
        self.doc = newdoc
        for w in (self.view, self.thumbs, self.grid, self.toc, self.search):
            w.doc = newdoc
        self.after_edit(keep_page=min(page, newdoc.page_count - 1))
        old.close()

    def sidebar_visible(self):
        return self.side.isVisible()

    def set_sidebar_visible(self, v):
        self.side.setVisible(v)

    def show_search(self):
        self.set_sidebar_visible(True)
        self.side.setCurrentWidget(self.search)
        sel = self.view.selected_text().strip()
        self.search.focus(sel if sel and "\n" not in sel and len(sel) < 80 else None)

    def shutdown(self):
        self.search.shutdown()
        self.thumbs.shutdown()
        self.grid.shutdown()
        self.view.shutdown()
        self.doc.close()


# ================================================================ 시작 화면
class RecentDelegate(QStyledItemDelegate):
    """최근 파일 한 줄: 아이콘 + 파일 이름(굵게) + 폴더 경로(흐리게, 길면 가운데 생략)"""
    H = 50

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), self.H)

    def paint(self, p, option, index):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = option.rect.adjusted(2, 2, -2, -2)
        if option.state & QStyle.State_Selected:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#fde7e4"))
            p.drawRoundedRect(r, 6, 6)
        elif option.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#f3f5f8"))
            p.drawRoundedRect(r, 6, 6)
        path = index.data(Qt.UserRole) or ""
        parts = re.split(r"[\\/]", path)
        name, folder = parts[-1], path[:max(0, len(path) - len(parts[-1]) - 1)]
        icon = index.data(Qt.DecorationRole)
        ic = 30
        if icon is not None:
            icon.paint(p, QRect(r.left() + 10, r.center().y() - ic // 2, ic, ic))
        x = r.left() + 10 + ic + 12
        w = r.right() - x - 10
        f1 = QFont(option.font)
        f1.setPointSizeF(option.font.pointSizeF() + 1)
        f1.setBold(True)
        f2 = QFont(option.font)
        p.setFont(f1)
        p.setPen(QColor("#1f2328"))
        name = p.fontMetrics().elidedText(name, Qt.ElideMiddle, w)
        p.drawText(QRect(x, r.top() + 6, w, r.height() // 2 - 4), Qt.AlignLeft | Qt.AlignBottom, name)
        p.setFont(f2)
        p.setPen(QColor("#7a828c"))
        folder = p.fontMetrics().elidedText(folder, Qt.ElideMiddle, w)
        p.drawText(QRect(x, r.center().y() + 2, w, r.height() // 2 - 4), Qt.AlignLeft | Qt.AlignTop, folder)
        p.restore()


class StartPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.setObjectName("StartPage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        logo = QLabel()
        logo.setPixmap(icons.icon("app").pixmap(72, 72))
        title = QLabel(APP_NAME)
        title.setObjectName("StartTitle")
        sub = QLabel("PDF 파일을 이 창에 끌어다 놓아도 열립니다.")
        sub.setObjectName("Muted")

        tools = QHBoxLayout()
        tools.setSpacing(12)
        for text, ic, fn in (("파일 열기", "open", win.open_dialog),
                             ("PDF 병합", "merge", lambda: win.merge_dialog()),
                             ("이미지 → PDF", "from_image", lambda: win.images_to_pdf_dialog())):
            b = QToolButton()
            b.setObjectName("StartTool")
            b.setText(text)
            b.setIcon(icons.icon(ic))
            b.setIconSize(QSize(34, 34))
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(fn)
            tools.addWidget(b)

        self.win = win
        self.recent = QListWidget()
        self.recent.setObjectName("RecentList")
        self.recent.setItemDelegate(RecentDelegate(self.recent))
        self.recent.setFixedWidth(620)
        self.recent.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.recent.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.recent.setMouseTracking(True)
        self.recent.setCursor(Qt.PointingHandCursor)
        self.recent.setContextMenuPolicy(Qt.CustomContextMenu)
        self.recent.customContextMenuRequested.connect(self._menu)
        self.recent.itemClicked.connect(lambda it: win.open_files([it.data(Qt.UserRole)]))
        self.recent_label = QLabel("최근 파일")
        self.recent_label.setStyleSheet("font-weight:bold;color:#374151;margin-top:18px;")

        box = QVBoxLayout()
        box.addStretch(1)
        box.addWidget(logo, 0, Qt.AlignHCenter)
        box.addSpacing(6)
        box.addWidget(title, 0, Qt.AlignHCenter)
        box.addWidget(sub, 0, Qt.AlignHCenter)
        box.addSpacing(18)
        box.addLayout(tools)
        box.addWidget(self.recent_label, 0, Qt.AlignHCenter)
        box.addWidget(self.recent, 0, Qt.AlignHCenter)
        box.addStretch(2)
        tools.setAlignment(Qt.AlignHCenter)
        outer = QHBoxLayout(self)
        outer.addStretch(1)
        outer.addLayout(box, 3)
        outer.addStretch(1)

    def refresh(self, paths):
        self.recent.clear()
        file_icon = icons.icon("pdf_file")
        for p in paths:
            it = QListWidgetItem(file_icon, os.path.basename(p))
            it.setData(Qt.UserRole, p)
            it.setToolTip(p)
            self.recent.addItem(it)
        self.recent.setVisible(bool(paths))
        self.recent_label.setVisible(bool(paths))
        # 7개까지는 스크롤 없이 다 보이게, 넘으면 스크롤
        rows = min(7, max(1, len(paths)))
        self.recent.setFixedHeight(rows * RecentDelegate.H + 2 * self.recent.frameWidth() + 10)

    def _menu(self, pos):
        it = self.recent.itemAt(pos)
        m = QMenu(self)
        if it is not None:
            p = it.data(Qt.UserRole)
            m.addAction("열기", lambda: self.win.open_files([p]))
            m.addAction("파일 위치 열기", lambda: reveal(p))
            m.addAction("목록에서 제거", lambda: self.win._remove_recent(p))
            m.addSeparator()
        m.addAction("목록 모두 지우기", self.win._clear_recent)
        m.exec(self.recent.viewport().mapToGlobal(pos))


# ================================================================ 메인 창
class MainWindow(QMainWindow):
    usageReply = Signal(object)          # 사용 현황 서버 응답 (작업 스레드 → 화면)

    def __init__(self):
        super().__init__()
        self.settings = QSettings(ORG_NAME, APP_ID)
        self._migrate_settings()
        self.renderer = Renderer(self)
        self.renderer.start()
        self._usage_started = False
        self._usage_timer = QTimer(self)
        self._usage_timer.setInterval(usage.HEARTBEAT_MIN * 60 * 1000)
        self._usage_timer.timeout.connect(lambda: self._usage_send("heartbeat"))
        self.usageReply.connect(self._on_usage_reply)
        self.page_clip = None            # 페이지 복사/붙여넣기용 (refs 목록)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(icons.icon("app"))
        self.setAcceptDrops(True)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("DocTabs")
        self.tabs.setDocumentMode(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setElideMode(Qt.ElideMiddle)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.start = StartPage(self)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.start)
        self.stack.addWidget(self.tabs)

        self._make_actions()
        self._make_ribbon()
        central = QWidget()
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self.ribbon)
        v.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self._make_statusbar()
        self._sync_style_controls()
        self.toast = Toast(self)
        self._update_recent_ui()
        self._update_state()

        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1320, 880)

    def _migrate_settings(self):
        """예전 이름(PdfViewer)으로 저장된 최근 파일·창 위치 등을 한 번만 옮겨 온다"""
        if self.settings.value("migrated", False, type=bool) or self.settings.allKeys():
            return
        for old_id in OLD_APP_IDS:
            old = QSettings(ORG_NAME, old_id)
            keys = old.allKeys()
            if keys:
                for k in keys:
                    self.settings.setValue(k, old.value(k))
                break
        self.settings.setValue("migrated", True)

    # ------------------------------------------------------------ 액션
    def _act(self, text, slot, shortcut=None, icon=None, tip=None, checkable=False, short=None):
        a = QAction(text, self)
        a.setIconText(short or text)
        if icon:
            a.setIcon(icons.icon(icon))
        if shortcut:
            if isinstance(shortcut, (list, tuple)):
                a.setShortcuts([QKeySequence(s) for s in shortcut])
            else:
                a.setShortcut(QKeySequence(shortcut))
        sc = a.shortcut().toString(QKeySequence.NativeText)
        a.setToolTip(f"{tip or text}" + (f"  ({sc})" if sc else ""))
        a.setCheckable(checkable)
        a.triggered.connect(slot)
        self.addAction(a)            # 리본 탭이 숨어 있어도 단축키가 동작하도록
        return a

    def _make_actions(self):
        A = self._act
        T = lambda: self.cur
        self.a_open = A("열기…", self.open_dialog, QKeySequence.Open, "open", short="열기")
        self.a_save = A("저장", lambda: self.save(), QKeySequence.Save, "save")
        self.a_save_as = A("다른 이름으로 저장…", lambda: self.save_as(), "Ctrl+Shift+S", "save_as", short="다른 이름")
        self.a_close = A("닫기", lambda: self.close_tab(self.tabs.currentIndex()), "Ctrl+W")
        self.a_print = A("인쇄…", self.print_doc, QKeySequence.Print, "print", short="인쇄")
        self.a_props = A("문서 속성…", self.show_properties, "Ctrl+D", "info", short="속성")
        self.a_quit = A("끝내기", self.close)
        self.a_undo = A("실행 취소", self.undo, QKeySequence.Undo, "undo")
        self.a_redo = A("다시 실행", self.redo, ["Ctrl+Y", "Ctrl+Shift+Z"], "redo")

        self.a_find = A("찾기", lambda: T() and T().show_search(), QKeySequence.Find, "search")
        self.a_find_next = A("다음 찾기", lambda: T() and T().search.next_hit(), "F3")
        self.a_find_prev = A("이전 찾기", lambda: T() and T().search.prev_hit(), "Shift+F3")

        self.a_zin = A("확대", lambda: T() and T().view.zoom_in(), ["Ctrl++", "Ctrl+="], "zoom_in")
        self.a_zout = A("축소", lambda: T() and T().view.zoom_out(), "Ctrl+-", "zoom_out")
        self.a_actual = A("실제 크기", lambda: T() and T().view.set_zoom(1.0), "Ctrl+1")
        self.a_fitw = A("폭 맞춤", lambda: T() and T().view.set_fit("width"), "Ctrl+2", "fit_width")
        self.a_fitp = A("쪽 맞춤", lambda: T() and T().view.set_fit("page"), "Ctrl+0", "fit_page")
        self.a_vrcw = A("보기 오른쪽 회전", lambda: T() and T().rotate_view(90), "Ctrl+Shift+R", "rot_cw",
                        tip="화면만 오른쪽으로 회전 (파일은 바뀌지 않음)", short="오른쪽")
        self.a_vrccw = A("보기 왼쪽 회전", lambda: T() and T().rotate_view(-90), "Ctrl+Shift+L", "rot_ccw",
                         tip="화면만 왼쪽으로 회전 (파일은 바뀌지 않음)", short="왼쪽")
        self.a_side = A("사이드바", self.toggle_sidebar, "F4", "sidebar", checkable=True)
        self.a_side.setChecked(True)
        self.a_full = A("전체 화면", self.toggle_fullscreen, "F11")
        self.a_select = A("텍스트 선택", lambda: self.set_mode("select"), "V", "select", checkable=True, short="선택")
        self.a_hand = A("손 도구", lambda: self.set_mode("hand"), "H", "hand", checkable=True, short="손")
        grp = QActionGroup(self)
        grp.addAction(self.a_select)
        grp.addAction(self.a_hand)
        self.a_select.setChecked(True)

        # ---- 주석 도구 (선택·손 도구와 같은 묶음: 하나만 켜짐)
        self.tool_actions = {"select": self.a_select, "hand": self.a_hand}
        for key, text, ic, sc, tip in (
                ("textedit", "글자 고치기", "textedit", "Ctrl+T",
                 "PDF의 글자를 그 자리에서 고치기 — 글자를 누르면 한 덩어리, 끌면 여러 줄 (Ctrl+T)"),
                ("highlight", "형광펜", "highlight", None, "글자를 끌어서 형광펜 (글자를 먼저 선택한 뒤 눌러도 됨)"),
                ("underline", "밑줄", "underline", None, "글자를 끌어서 밑줄"),
                ("strike", "취소선", "strike", None, "글자를 끌어서 취소선"),
                ("note", "메모", "note", None, "누른 곳에 메모(말풍선) 붙이기"),
                ("text", "텍스트", "textbox", None, "끌어서 텍스트 상자 (누르기만 하면 기본 크기)"),
                ("rect", "사각형", "shape_rect", None, "끌어서 사각형"),
                ("ellipse", "타원", "shape_ellipse", None, "끌어서 타원"),
                ("line", "선", "shape_line", None, "끌어서 직선"),
                ("arrow", "화살표", "shape_arrow", None, "끌어서 화살표"),
                ("ink", "펜", "pen", None, "자유롭게 그리기"),
                ("redact", "가림", "redact", None,
                 "끌어서 가릴 영역 지정 — 저장할 때 그 아래 글자·그림을 실제로 지움 (되돌릴 수 없음)")):
            a = A(text, lambda checked=False, k=key: self.set_tool(k), sc, ic, tip=tip, checkable=True)
            grp.addAction(a)
            self.tool_actions[key] = a
        for key, text, ic, tip in (
                ("m_dist", "거리", "m_dist", "끌어서 거리 재기 (Shift: 45도 단위)"),
                ("m_area", "면적", "m_area", "꼭짓점을 차례로 누르고 더블클릭 또는 Enter로 마침 (Backspace: 한 점 취소)"),
                ("m_perim", "길이(꺾은선)", "m_perim", "여러 점을 이어 길이 재기, 더블클릭 또는 Enter로 마침"),
                ("m_cal", "두 점으로 맞추기", "m_cal", "도면에서 실제 길이를 아는 두 점을 끌어 축척 맞추기")):
            a = A(text, lambda checked=False, k=key: self.set_tool(k), None, ic, tip=tip, checkable=True)
            grp.addAction(a)
            self.tool_actions[key] = a
        self.a_scale = A("축척 설정", lambda: self.scale_dialog(), None, "m_cal", short="축척",
                         tip="도면 축척(1:N) 또는 두 점 길이로 측정 축척 지정")
        self.a_header = A("머리글·바닥글", lambda: self.decor_dialog("header"), None, "header_footer",
                          short="머리글·번호", tip="머리글·바닥글·페이지 번호 넣기")
        self.a_watermark = A("워터마크", lambda: self.decor_dialog("watermark"), None, "watermark",
                             tip="'대외비' 같은 글자를 모든 페이지에 비스듬히")
        self.a_redact_find = A("검색어로 가림…", self.redact_search, None, "redact_find", short="검색어 가림",
                               tip="주민번호·연락처 같은 글자를 찾아 모든 페이지에서 가림 영역으로 지정")
        self.a_compress = A("용량 줄이기…", self.compress_dialog, None, "compress", short="용량 줄이기",
                            tip="이미지 해상도·글꼴을 정리해 PDF 크기 줄이기")
        self.a_ocr = A("OCR (글자 인식)…", self.ocr_dialog, None, "ocr", short="OCR",
                       tip="스캔한 PDF의 글자를 인식해 검색·복사가 되게 하기")
        self.a_stamp = A("도장·서명", lambda: self.stamp_menu_show(), None, "stamp", checkable=True,
                         tip="도장·서명 이미지를 페이지에 넣기 (최근 쓴 이미지 목록)")
        grp.addAction(self.a_stamp)
        self.tool_actions["image"] = self.a_stamp
        self.a_color = A("색", self.pick_color, None, None, tip="주석 색 (선택한 주석이 있으면 그 주석에 적용)")
        self.a_annot_del = A("주석 삭제", lambda: self.cur and self.cur.view.delete_selected_annot(), None,
                             "delete", short="삭제", tip="선택한 주석 삭제 (Del)")
        self.annot_styles = self._load_styles()

        self.a_grid = A("페이지 모아보기", self.toggle_grid, "Ctrl+M", "grid", checkable=True, short="모아보기",
                        tip="페이지를 한눈에 보며 끌어서 순서 변경")
        self.a_insert = A("파일 삽입…", lambda: self.insert_dialog(after=True), "Ctrl+I", "insert", short="삽입",
                          tip="PDF·이미지 파일의 페이지를 선택한 페이지 뒤에 삽입")
        self.a_delete = A("페이지 삭제", self.delete_pages, None, "delete", short="삭제")
        self.a_prcw = A("페이지 오른쪽 회전", lambda: self.rotate_pages(90), "Ctrl+]", "page_cw", short="오른쪽 회전",
                        tip="선택한 페이지를 오른쪽으로 회전 (저장 시 반영)")
        self.a_prccw = A("페이지 왼쪽 회전", lambda: self.rotate_pages(-90), "Ctrl+[", "page_ccw", short="왼쪽 회전",
                         tip="선택한 페이지를 왼쪽으로 회전 (저장 시 반영)")
        self.a_extract = A("페이지 추출·분할…", lambda: self.extract_dialog("extract"), "Ctrl+E", "extract",
                           short="추출·분할",
                           tip="원하는 페이지를 새 PDF로 저장하거나, 페이지마다 / N쪽씩 나누어 저장")
        self.a_merge = A("PDF 병합…", lambda: self.merge_dialog(), None, "merge", short="PDF 병합",
                         tip="여러 PDF를 하나로 합치기")
        self.a_usage = A("사용 현황 보내기", self._toggle_usage, None, None, checkable=True,
                         tip="실행 기록(무작위 설치 ID·버전)을 보내고 새 버전 안내를 받음. 끄면 둘 다 하지 않음")
        self.a_usage.setChecked(self.settings.value("usage/enabled", True, type=bool))
        self.a_compare = A("두 PDF 비교…", lambda: self.compare_dialog(), None, "compare", short="PDF 비교",
                           tip="개정 전·후 PDF를 겹쳐 바뀐 곳 찾기 (빨강: 지워짐, 파랑: 추가)")
        self.a_toimg = A("PDF → 이미지…", self.to_image_dialog, None, "to_image", short="PDF → 이미지",
                         tip="페이지를 JPG / PNG / TIF / BMP 로 저장")
        self.a_fromimg = A("이미지 → PDF…", lambda: self.images_to_pdf_dialog(), None, "from_image",
                           short="이미지 → PDF", tip="이미지 파일을 PDF로 만들기")

        self.a_prev = A("이전 페이지", lambda: T() and T().view.prev_page(), None, "prev")
        self.a_next = A("다음 페이지", lambda: T() and T().view.next_page(), None, "next")
        self.a_goto = A("페이지로 이동…", self.goto_dialog, "Ctrl+G")
        self.a_about = A(f"{APP_NAME} 정보", self.show_about, None, "info")

        self.doc_actions = [self.a_save_as, self.a_close, self.a_print, self.a_props, self.a_find,
                            self.a_find_next, self.a_find_prev, self.a_zin, self.a_zout, self.a_actual,
                            self.a_fitw, self.a_fitp, self.a_vrcw, self.a_vrccw, self.a_grid, self.a_insert,
                            self.a_delete, self.a_prcw, self.a_prccw, self.a_extract,
                            self.a_toimg, self.a_prev, self.a_next, self.a_goto, self.a_select, self.a_hand,
                            self.a_stamp, self.a_scale, self.a_header, self.a_watermark, self.a_compress, self.a_ocr, self.a_redact_find] + \
            [a for k, a in self.tool_actions.items() if k not in ("select", "hand")]

    def _bar(self, groups):
        tb = QToolBar()
        tb.setObjectName("RibbonBar")
        tb.setMovable(False)
        tb.setIconSize(QSize(26, 26))
        tb.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        for k, g in enumerate(groups):
            if k:
                tb.addSeparator()
            for a in g:
                tb.addAction(a)
        return tb

    def _make_ribbon(self):
        self.ribbon = QTabWidget()
        self.ribbon.setObjectName("Ribbon")
        self.ribbon.setDocumentMode(False)
        self.ribbon.addTab(self._bar([
            [self.a_open, self.a_save, self.a_save_as, self.a_print],
            [self.a_undo, self.a_redo],
            [self.a_select, self.a_hand],
            [self.tool_actions["textedit"]],
            [self.a_zout, self.a_zin, self.a_fitw, self.a_fitp],
            [self.a_vrccw, self.a_vrcw],
            [self.a_find, self.a_props]]), "홈")
        bar = self._bar([
            [self.a_select, self.a_hand],
            [self.tool_actions["textedit"]],
            [self.tool_actions["highlight"], self.tool_actions["underline"], self.tool_actions["strike"]],
            [self.tool_actions["note"], self.tool_actions["text"]],
            [self.tool_actions["rect"], self.tool_actions["ellipse"], self.tool_actions["line"],
             self.tool_actions["arrow"], self.tool_actions["ink"]],
            [self.a_stamp],
            [self.tool_actions["redact"], self.a_redact_find]])
        bar.addSeparator()
        bar.addAction(self.a_color)
        self.w_width = QComboBox()
        for v in (0.5, 1, 1.5, 2, 3, 4, 6, 8):
            self.w_width.addItem(f"{v:g} pt", v)
        self.w_width.setToolTip("선 굵기")
        self.w_width.activated.connect(lambda *_: self._style_changed("width", self.w_width.currentData()))
        self.w_font = QComboBox()
        for v in (8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 36, 48, 72):
            self.w_font.addItem(f"{v} pt", v)
        self.w_font.setToolTip("텍스트 상자 글자 크기")
        self.w_font.activated.connect(lambda *_: self._style_changed("fontsize", self.w_font.currentData()))
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(4, 2, 4, 2)
        bl.setSpacing(3)
        for lab, w in (("굵기", self.w_width), ("글자", self.w_font)):
            row = QHBoxLayout()
            l = QLabel(lab)
            l.setFixedWidth(28)
            row.addWidget(l)
            row.addWidget(w)
            bl.addLayout(row)
        bar.addWidget(box)
        bar.addSeparator()
        bar.addAction(self.a_annot_del)
        self.ribbon.addTab(bar, "주석")
        mbar = self._bar([
            [self.a_select, self.a_hand],
            [self.tool_actions["m_dist"], self.tool_actions["m_area"], self.tool_actions["m_perim"]],
            [self.tool_actions["m_cal"], self.a_scale]])
        mbar.addSeparator()
        self.scale_label = QLabel()
        self.scale_label.setStyleSheet("color:#374151;padding:0 10px;")
        mbar.addWidget(self.scale_label)
        self.ribbon.addTab(mbar, "측정")
        self.ribbon.addTab(self._bar([
            [self.a_grid],
            [self.a_insert, self.a_delete],
            [self.a_prccw, self.a_prcw],
            [self.a_extract],
            [self.a_header, self.a_watermark],
            [self.a_undo, self.a_redo]]), "페이지")
        self.ribbon.addTab(self._bar([
            [self.a_merge],
            [self.a_toimg, self.a_fromimg],
            [self.a_extract],
            [self.a_ocr],
            [self.a_compare],
            [self.a_compress]]), "변환")

        # 왼쪽 위 '파일' 메뉴
        fm = QMenu(self)
        fm.addAction(self.a_open)
        self.m_recent = fm.addMenu("최근 파일")
        fm.addSeparator()
        fm.addAction(self.a_save)
        fm.addAction(self.a_save_as)
        fm.addAction(self.a_close)
        fm.addSeparator()
        fm.addAction(self.a_print)
        fm.addAction(self.a_props)
        fm.addSeparator()
        fm.addAction(self.a_full)
        fm.addAction(self.a_usage)
        fm.addAction(self.a_about)
        fm.addSeparator()
        fm.addAction(self.a_quit)
        fb = QToolButton()
        fb.setText(" 파일 ")
        fb.setIcon(icons.icon("menu"))
        fb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        fb.setPopupMode(QToolButton.InstantPopup)
        fb.setMenu(fm)
        fb.setStyleSheet("QToolButton{border:none;padding:4px 10px;font-weight:bold;color:#1f2328;}"
                         "QToolButton:hover{background:#e6eaef;border-radius:5px;}"
                         "QToolButton::menu-indicator{image:none;}")
        self.ribbon.setCornerWidget(fb, Qt.TopLeftCorner)
        about = QToolButton()
        about.setDefaultAction(self.a_about)
        about.setAutoRaise(True)
        self.ribbon.setCornerWidget(about, Qt.TopRightCorner)
        h = self.ribbon.tabBar().sizeHint().height() + 74
        self.ribbon.setFixedHeight(h)

    def _make_statusbar(self):
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.st_file = QLabel("")
        self.st_file.setMinimumWidth(80)
        sb.addWidget(self.st_file, 1)

        def tbtn(action):
            b = QToolButton()
            b.setDefaultAction(action)
            b.setIconSize(QSize(16, 16))
            b.setAutoRaise(True)
            return b

        self.page_edit = QLineEdit()
        self.page_edit.setFixedWidth(46)
        self.page_edit.setAlignment(Qt.AlignCenter)
        self.page_edit.setValidator(QIntValidator(1, 999999))
        self.page_edit.returnPressed.connect(self._page_entered)
        self.page_total = QLabel(" / 0")
        self.zoom_combo = QComboBox()
        self.zoom_combo.setEditable(True)
        self.zoom_combo.addItems(ZOOM_PRESETS)
        self.zoom_combo.setFixedWidth(92)
        self.zoom_combo.setInsertPolicy(QComboBox.NoInsert)
        self.zoom_combo.activated.connect(lambda i: self._zoom_text(self.zoom_combo.itemText(i)))
        self.zoom_combo.lineEdit().returnPressed.connect(lambda: self._zoom_text(self.zoom_combo.currentText()))
        nav = QWidget()
        h = QHBoxLayout(nav)
        h.setContentsMargins(0, 0, 6, 0)
        h.setSpacing(2)
        for w in (tbtn(self.a_side), tbtn(self.a_grid), self._vsep(), tbtn(self.a_prev), self.page_edit,
                  self.page_total, tbtn(self.a_next), self._vsep(), tbtn(self.a_zout), self.zoom_combo,
                  tbtn(self.a_zin), tbtn(self.a_fitw), tbtn(self.a_fitp)):
            h.addWidget(w)
        sb.addPermanentWidget(nav)

    @staticmethod
    def _vsep():
        l = QLabel()
        l.setFixedSize(1, 16)
        l.setStyleSheet("background:#d0d4d9;margin:0 6px;")
        return l

    # ------------------------------------------------------------ 상태
    @property
    def cur(self):
        w = self.tabs.currentWidget()
        return w if isinstance(w, DocTab) else None

    def tab_list(self):
        return [self.tabs.widget(i) for i in range(self.tabs.count())]

    def _tab_changed(self, *_):
        t = self.cur
        if t:
            t.view.pending_image = self.pending_stamp
            t.view.set_mode(self.current_tool())
            t.set_sidebar_visible(self.a_side.isChecked())
            (t.grid if t.is_grid() else t.view).setFocus()
        self._update_state()

    def _update_state(self):
        t = self.cur
        has = t is not None
        for a in self.doc_actions:
            a.setEnabled(has)
        self.page_edit.setEnabled(has)
        self.zoom_combo.setEnabled(has)
        self.stack.setCurrentWidget(self.tabs if self.tabs.count() else self.start)
        if not has:
            self.a_save.setEnabled(False)
            self.a_undo.setEnabled(False)
            self.a_redo.setEnabled(False)
            self.a_grid.setChecked(False)
            self.setWindowTitle(APP_NAME)
            self.page_edit.clear()
            self.page_total.setText(" / 0")
            self.st_file.setText("")
            return
        d = t.doc
        self.a_save.setEnabled(d.modified or not d.is_pdf)
        self.a_undo.setEnabled(d.can_undo())
        self.a_redo.setEnabled(d.can_redo())
        self.a_grid.setChecked(t.is_grid())
        for a in (self.a_zin, self.a_zout, self.a_actual, self.a_fitw, self.a_fitp, self.a_vrcw, self.a_vrccw):
            a.setEnabled(not t.is_grid())
        mark = " *" if d.modified else ""
        self.setWindowTitle(f"{d.name}{mark} - {APP_NAME}")
        i = self.tabs.indexOf(t)
        self._mark_tab(i, d)
        self.st_file.setText(f"  {d.path}")
        self._update_scale_label()
        self._on_page(t.view.cur_page)
        self._on_zoom(t.view.zoom)

    def doc_changed(self, tab):
        if tab is self.cur:
            self._update_state()
        else:
            i = self.tabs.indexOf(tab)
            if i >= 0:
                self._mark_tab(i, tab.doc)

    def _mark_tab(self, i, d):
        """수정된 문서는 탭 이름 앞에 빨간 점"""
        self.tabs.setTabText(i, d.name)
        self.tabs.setTabIcon(i, icons.icon("dot") if d.modified else QIcon())

    def _on_page(self, i):
        t = self.cur
        if not t or self.sender() not in (None, t.view):
            return
        n = t.doc.page_count
        i = max(0, min(i, n - 1))
        self.page_edit.setText(str(i + 1))
        self.page_total.setText(f" / {n}")
        self.a_prev.setEnabled(i > 0)
        self.a_next.setEnabled(i < n - 1)

    def _on_zoom(self, z):
        t = self.cur
        if not t or self.sender() not in (None, t.view):
            return
        txt = {"width": "폭 맞춤", "page": "쪽 맞춤"}.get(t.view.fit_mode, f"{round(z * 100)}%")
        self.zoom_combo.setEditText(txt)
        self.zoom_combo.setToolTip(f"{round(z * 100)}%")

    def _page_entered(self):
        t = self.cur
        if t and self.page_edit.text():
            if t.is_grid():
                t.show_grid(False)
            t.view.go_to_page(int(self.page_edit.text()) - 1)
            t.view.setFocus()

    def _zoom_text(self, text):
        t = self.cur
        if not t:
            return
        if t.is_grid():
            t.show_grid(False)
        if text == "폭 맞춤":
            t.view.set_fit("width")
        elif text == "쪽 맞춤":
            t.view.set_fit("page")
        else:
            m = re.search(r"[\d.]+", text)
            if m:
                try:
                    t.view.set_zoom(float(m.group()) / 100.0)
                except ValueError:
                    pass
        t.view.setFocus()

    def set_mode(self, mode):
        if self.cur:
            self.cur.view.set_mode(mode)
        self._sync_style_controls()

    # ------------------------------------------------------------ 주석 도구
    DEFAULT_STYLES = {
        "highlight": {"color": [1.0, 0.83, 0.0]}, "underline": {"color": [0.18, 0.49, 0.88]},
        "strike": {"color": [0.85, 0.2, 0.15]}, "note": {"color": [1.0, 0.83, 0.0]},
        "text": {"color": [0.85, 0.2, 0.15], "fontsize": 14, "width": 1},
        "rect": {"color": [0.85, 0.2, 0.15], "width": 2}, "ellipse": {"color": [0.85, 0.2, 0.15], "width": 2},
        "line": {"color": [0.85, 0.2, 0.15], "width": 2}, "arrow": {"color": [0.85, 0.2, 0.15], "width": 2},
        "ink": {"color": [0.85, 0.2, 0.15], "width": 2}, "image": {}, "redact": {"color": [0.0, 0.0, 0.0]},
        "m_dist": {"color": [0.1, 0.35, 0.9], "width": 1.2, "fontsize": 9},
        "m_area": {"color": [0.1, 0.35, 0.9], "width": 1.2, "fontsize": 9},
        "m_perim": {"color": [0.1, 0.35, 0.9], "width": 1.2, "fontsize": 9},
        "m_cal": {"color": [0.85, 0.2, 0.15], "width": 1.2, "fontsize": 9},
    }

    def _load_styles(self):
        import json
        st = {k: dict(v) for k, v in self.DEFAULT_STYLES.items()}
        try:
            saved = json.loads(self.settings.value("annot_styles", "{}") or "{}")
            for k, v in saved.items():
                if k in st and isinstance(v, dict):
                    st[k].update(v)
        except Exception:
            pass
        self.pending_stamp = None
        return st

    def _save_styles(self):
        import json
        self.settings.setValue("annot_styles", json.dumps(self.annot_styles))

    def current_tool(self):
        for k, a in self.tool_actions.items():
            if a.isChecked():
                return k
        return "select"

    def set_tool(self, tool):
        t = self.cur
        if t and tool in ("highlight", "underline", "strike") and t.view.mode == "select" \
                and t.view.has_selection():
            # 글자를 먼저 골라 두고 형광펜을 누른 경우: 바로 적용하고 선택 도구 유지
            t.view.apply_markup_to_selection(tool)
            self.a_select.setChecked(True)
            return
        self.tool_actions[tool].setChecked(True)
        if tool == "redact":
            self.notify("가릴 영역을 끌어서 지정하세요. 저장할 때 그 아래 글자·그림이 실제로 지워집니다.", msec=6000)
        if t and t.is_grid():
            t.show_grid(False)
        self.set_mode(tool)

    def _tool_finished(self):
        self.a_select.setChecked(True)
        self.set_mode("select")

    def _style_key(self):
        """색·굵기 조절이 적용될 대상: 선택한 주석의 종류, 없으면 현재 도구"""
        t = self.cur
        a = t.view.selected_annot() if t else None
        if a is not None:
            if a["type"] == "measure":
                return "m_" + a["kind"], a
            return a["type"], a
        return self.current_tool(), None

    def _sync_style_controls(self, *_):
        key, a = self._style_key()
        st = dict(self.annot_styles.get(key, {}))
        if a is not None:
            st.update({k: a[k] for k in ("color", "width", "fontsize") if k in a})
        col = st.get("color")
        self.a_color.setIcon(icons.color_icon(col) if col else icons.color_icon([0.6, 0.6, 0.6]))
        self.a_color.setEnabled(bool(col) and key not in ("select", "hand", "image"))
        w = st.get("width")
        if a is not None and a.get("type") == "measure":
            key = "m_" + {"dist": "dist", "area": "area", "perim": "perim"}[a["kind"]]
        self.w_width.setEnabled(key in ("rect", "ellipse", "line", "arrow", "ink", "text", "m_dist", "m_area",
                                        "m_perim", "measure"))
        if w is not None:
            i = self.w_width.findData(w)
            if i < 0:
                self.w_width.addItem(f"{w:g} pt", w)
                i = self.w_width.count() - 1
            self.w_width.setCurrentIndex(i)
        self.w_font.setEnabled(key in ("text", "m_dist", "m_area", "m_perim"))
        fs = st.get("fontsize")
        if fs is not None:
            i = self.w_font.findData(fs)
            if i < 0:
                self.w_font.addItem(f"{fs:g} pt", fs)
                i = self.w_font.count() - 1
            self.w_font.setCurrentIndex(i)
        self.a_annot_del.setEnabled(a is not None)

    def _style_changed(self, field, value):
        key, a = self._style_key()
        if key in self.annot_styles:
            self.annot_styles[key][field] = value
            self._save_styles()
        if a is not None and self.cur:
            self.cur.view.update_selected_annot({field: value})
        self._sync_style_controls()

    def pick_color(self):
        from PySide6.QtWidgets import QColorDialog
        from PySide6.QtGui import QColor as _QC
        key, a = self._style_key()
        cur = (a or {}).get("color") or self.annot_styles.get(key, {}).get("color") or [1, 0, 0]
        c = QColorDialog.getColor(_QC.fromRgbF(*cur), self, "주석 색")
        if c.isValid():
            self._style_changed("color", [round(c.redF(), 4), round(c.greenF(), 4), round(c.blueF(), 4)])

    # ---- 측정 축척 (파일마다 기억)
    def _scale_key(self, tab):
        return "scale/" + os.path.normcase(tab.doc.path).replace("\\", "/").replace("/", "|")

    def scale_for(self, tab, page=None):
        """(실제 m / pt, 단위, 소수 자리, 축척 N)"""
        import json
        if not hasattr(tab, "scales"):
            tab.scales = {}
            try:
                v = json.loads(self.settings.value(self._scale_key(tab), "") or "null")
                if v:
                    tab.scales["all"] = tuple(v)
            except Exception:
                pass
        if page is not None and 0 <= page < tab.doc.page_count:
            s = tab.scales.get(tab.doc.refs[page].uid)
            if s:
                return s
        return tab.scales.get("all", (25.4 / 72 / 1000, "mm", 1, 1.0))

    def scale_dialog(self, tab=None, page=None, measured=None):
        import json
        t = tab or self.cur
        if not t:
            return
        page = t.view.cur_page if page is None else page
        dlg = ScaleDialog(self, self.scale_for(t, page), measured)
        if dlg.exec() == QDialog.Accepted and dlg.result_scale:
            sc = dlg.result_scale
            if dlg.all_pages.isChecked():
                t.scales = {"all": sc}
                self.settings.setValue(self._scale_key(t), json.dumps(list(sc)))
            else:
                t.scales[t.doc.refs[page].uid] = sc
            self._update_scale_label()
            self.notify(f"축척을 1 : {sc[3]:g} ({sc[1]})로 맞췄습니다. 이후 측정부터 적용됩니다.")
        if measured is not None:
            self._tool_finished()

    def _update_scale_label(self):
        t = self.cur
        if not t:
            self.scale_label.setText("")
            return
        f, unit, dec, n = self.scale_for(t, t.view.cur_page)
        self.scale_label.setText(f"현재 축척  1 : {n:g}   ·   단위 {unit}")

    # ---- 머리글·워터마크·용량
    def decor_dialog(self, kind):
        t = self.cur
        if not t:
            return
        cur = t.doc.decor.get(kind)
        dlg = (HeaderFooterDialog if kind == "header" else WatermarkDialog)(self, cur)
        if dlg.exec() != QDialog.Accepted:
            return
        val = None if dlg.removed else dlg.values()
        if val == cur:
            return
        t.doc.set_decor(kind, val)
        t.view._decor_key = None
        t.view.viewport().update()
        self.doc_changed(t)
        name = "머리글·바닥글" if kind == "header" else "워터마크"
        self.notify(f"{name}을(를) {'지웠습니다' if val is None else '넣었습니다 (저장할 때 페이지에 들어감)'}.",
                    [("실행 취소", self.undo)])

    def compress_dialog(self):
        t = self.cur
        if not t:
            return
        dlg = CompressDialog(self, t.doc)
        if dlg.exec() == QDialog.Accepted:
            before, after = dlg.summary
            pct = (1 - after / before) * 100 if before else 0
            from dialogs import _human_size
            self.notify(f"{_human_size(before)} → {_human_size(after)} ({pct:.0f}% 줄임)",
                        [("열기", lambda: self.open_files(dlg.outputs)),
                         ("폴더 열기", lambda: reveal(dlg.outputs[0]))], 9000)
            if dlg.open_after:
                self.open_files(dlg.outputs)

    # ---- 가림
    def redact_search(self):
        t = self.cur
        if not t:
            return
        from PySide6.QtWidgets import QInputDialog
        text, ok = QInputDialog.getText(self, "검색어로 가림",
                                        "가릴 글자 (모든 페이지에서 찾아 가림 영역으로 지정합니다)")
        text = (text or "").strip()
        if not ok or not text:
            return
        doc, v = t.doc, t.view
        found, pages = 0, []
        for i in range(doc.page_count):
            hits = doc.search_page(i, text)
            if not hits:
                continue
            lst = list(doc.annots_for(i))
            for r, _ctx in hits:
                rr = pymupdf.Rect(r)
                vertical = len(text) >= 2 and rr.height > rr.width * 1.5     # 세로 글줄 (도면의 세로 글씨)
                if not vertical:                   # 가로 글줄: 높이 가운데만 지움
                    m = rr.height * 0.28
                    cut = [rr.x0 + 0.2, rr.y0 + m, rr.x1 - 0.2, rr.y1 - m]
                else:                              # 세로 글줄
                    m = rr.width * 0.28
                    cut = [rr.x0 + m, rr.y0 + 0.2, rr.x1 - m, rr.y1 - 0.2]
                lst.append({"type": "redact", "rect": [rr.x0, rr.y0, rr.x1, rr.y1], "cut": cut,
                            "color": list(self.annot_styles.get("redact", {}).get("color", [0, 0, 0]))})
                found += 1
            doc.set_annots(i, lst, push=not pages)       # 실행 취소 한 번에 모두 되돌림
            pages.append(i)
        if not found:
            self.notify(f"'{text}' 을(를) 찾지 못했습니다.")
            return
        v.refresh_annots(pages)
        self.doc_changed(t)
        self.notify(f"{len(pages)}쪽에서 {found}곳을 가림 영역으로 지정했습니다. 저장할 때 실제로 지워집니다.",
                    [("실행 취소", self.undo)], 8000)

    # ---- 두 PDF 비교
    def compare_dialog(self):
        t = self.cur
        dlg = CompareDialog(self, t.doc if t else None)
        if dlg.exec() == QDialog.Accepted:
            st = dlg.summary or {}
            self.notify(f"비교 완료 — {st.get('pages', 0)}쪽 중 {st.get('changed', 0)}쪽이 다릅니다.",
                        [("열기", lambda: self.open_files(dlg.outputs)),
                         ("폴더 열기", lambda: reveal(dlg.outputs[0]))], 9000)
            if dlg.open_after:
                self.open_files(dlg.outputs)

    # ---- OCR
    def ocr_dialog(self):
        t = self.cur
        if not t:
            return
        dlg = OcrDialog(self, t.doc, t.active_panel().selected_rows())
        if dlg.exec() == QDialog.Accepted:
            st = dlg.summary or {}
            msg = f"OCR 완료 — {st.get('pages', 0)}쪽, 단어 {st.get('words', 0):,}개 ({st.get('engine', '')})"
            if st.get("skipped"):
                msg += f", 글자가 있어 건너뛴 쪽 {st['skipped']}"
            self.notify(msg, [("열기", lambda: self.open_files(dlg.outputs)),
                              ("폴더 열기", lambda: reveal(dlg.outputs[0]))], 9000)
            if dlg.open_after:
                self.open_files(dlg.outputs)

    def _hint_scanned(self, tab):
        """글자 없는 스캔 문서를 열면 OCR을 권함"""
        import ocr
        if tab in self.tab_list() and ocr.looks_scanned(tab.doc):
            self.notify("글자가 없는 스캔 문서입니다. OCR로 글자를 인식하면 검색·복사가 됩니다.",
                        [("OCR…", self.ocr_dialog)], 9000)

    # ---- 도장·서명
    def _recent_stamps(self):
        v = self.settings.value("recent_stamps", [])
        if isinstance(v, str):
            v = [v]
        return [p for p in (v or []) if p and os.path.isfile(p)]

    def stamp_menu_show(self):
        """도장·서명 버튼: 최근 이미지 목록 + 파일에서 고르기"""
        t = self.cur
        if not t:
            self.a_select.setChecked(True)
            return
        from PySide6.QtGui import QPixmap as _QP
        from PySide6.QtWidgets import QWidgetAction
        m = QMenu(self)
        # 최근 도장은 미리보기가 잘 보이도록 큰 그림 단추로 (QMenu 기본 아이콘은 16px라 작음)
        for p in self._recent_stamps()[:8]:
            pm = _QP(p)
            b = QToolButton(m)
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setAutoRaise(True)
            b.setIconSize(QSize(72, 44))
            if not pm.isNull():
                b.setIcon(QIcon(pm.scaled(72, 44, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
            b.setText("  " + os.path.basename(p))
            b.setToolTip(p)
            b.setMinimumWidth(280)
            b.setStyleSheet("QToolButton{text-align:left;padding:4px 8px;border-radius:4px;}"
                            "QToolButton:hover{background:#eef2f7;}")
            b.clicked.connect(lambda checked=False, p=p: (m.close(),
                                                           QTimer.singleShot(0, lambda: self.use_stamp(p, ask_clear=False))))
            wa = QWidgetAction(m)
            wa.setDefaultWidget(b)
            m.addAction(wa)
        if self._recent_stamps():
            m.addSeparator()
        m.addAction(icons.icon("open"), "파일에서 고르기…", self.choose_stamp_file)
        if self._recent_stamps():
            m.addAction("최근 목록 비우기", lambda: self.settings.setValue("recent_stamps", []))
        pos = self.ribbon.mapToGlobal(self.ribbon.rect().bottomLeft())
        btn = self.ribbon.currentWidget().widgetForAction(self.a_stamp) if hasattr(
            self.ribbon.currentWidget(), "widgetForAction") else None
        if btn is not None:
            pos = btn.mapToGlobal(btn.rect().bottomLeft())
        chosen = m.exec(pos)
        if chosen is None and t.view.mode != "image":
            self.tool_actions[t.view.mode if t.view.mode in self.tool_actions else "select"].setChecked(True)

    def choose_stamp_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "도장·서명 이미지", self.settings.value("stamp_dir", ""),
                                           "이미지 (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp)")
        if p:
            self.settings.setValue("stamp_dir", os.path.dirname(p))
            self.use_stamp(p, ask_clear=True)

    def use_stamp(self, path, ask_clear=True):
        t = self.cur
        if not t:
            return
        try:
            data, w, h = self._load_stamp(path, ask_clear)
        except Exception as e:
            QMessageBox.warning(self, APP_NAME, f"이미지를 읽지 못했습니다.\n{path}\n\n{e}")
            return
        iid = t.doc.add_image_data(data)
        self.pending_stamp = (iid, w, h)
        for tab in self.tab_list():
            tab.doc.images.setdefault(iid, data)
            tab.view.pending_image = self.pending_stamp
        lst = [path] + [p for p in self._recent_stamps() if os.path.normcase(p) != os.path.normcase(path)]
        self.settings.setValue("recent_stamps", lst[:8])
        self.a_stamp.setChecked(True)
        self.set_mode("image")
        self.notify("페이지에서 넣을 곳을 누르거나 끌어서 크기를 정하세요. (Esc: 취소)", msec=4000)

    def _load_stamp(self, path, ask_clear):
        """이미지 바이트·크기. 흰 배경 사진이면 투명하게 바꿀지 물어봄 (스캔한 도장용)"""
        import engine as _E
        with open(path, "rb") as f:
            data = f.read()
        if _E.HAS_PIL:
            import io
            from PIL import Image
            im = Image.open(io.BytesIO(data))
            im.load()
            has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
            key = "stamp_clear/" + os.path.normcase(path)
            clear = self.settings.value(key, None)
            if not has_alpha and ask_clear:
                r = QMessageBox.question(self, "도장·서명", "흰 배경을 투명하게 만들까요?\n(스캔한 도장·서명을 문서 위에 자연스럽게 겹칠 때)",
                                         QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
                clear = r == QMessageBox.Yes
                self.settings.setValue(key, clear)
            if not has_alpha and clear in (True, "true"):
                im = im.convert("RGBA")
                px = im.load()
                W, H = im.size
                for yy in range(H):
                    for xx in range(W):
                        r_, g_, b_, a_ = px[xx, yy]
                        m = min(r_, g_, b_)
                        if m > 235:
                            px[xx, yy] = (r_, g_, b_, 0)
                        elif m > 200:                      # 경계는 부드럽게
                            px[xx, yy] = (r_, g_, b_, int(255 * (235 - m) / 35))
                buf = io.BytesIO()
                im.save(buf, "PNG", optimize=False)
                data = buf.getvalue()
            elif _E.ext_of(path) not in (".png", ".jpg", ".jpeg"):
                buf = io.BytesIO()
                im.convert("RGBA" if has_alpha else "RGB").save(buf, "PNG")
                data = buf.getvalue()
            return data, im.size[0], im.size[1]
        from PySide6.QtGui import QImage as _QI
        img = _QI()
        if not img.loadFromData(data):
            raise ValueError("지원하지 않는 이미지 형식입니다.")
        return data, img.width(), img.height()

    def toggle_sidebar(self):
        if self.cur:
            self.cur.set_sidebar_visible(self.a_side.isChecked())

    def toggle_grid(self):
        t = self.cur
        if t:
            t.show_grid(self.a_grid.isChecked())

    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def notify(self, text, actions=(), msec=5000):
        self.toast.show_message(text, actions, msec)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.toast.isVisible():
            self.toast._place()

    # ------------------------------------------------------------ 열기 / 닫기
    def open_dialog(self):
        start = self.settings.value("last_dir", "")
        paths, _ = QFileDialog.getOpenFileNames(self, "열기", start, E.OPEN_FILTER)
        if paths:
            self.settings.setValue("last_dir", os.path.dirname(paths[0]))
            self.open_files(paths)

    def open_files(self, paths):
        for path in paths:
            path = os.path.abspath(path)
            for t in self.tab_list():
                if os.path.normcase(t.doc.path) == os.path.normcase(path):
                    self.tabs.setCurrentWidget(t)
                    break
            else:
                self._open_one(path)

    def _ask_password(self, name, retry):
        pw, ok = QInputDialog.getText(
            self, "암호로 보호된 문서",
            f"{name}\n\n문서를 열 암호를 입력하세요." + ("\n(암호가 틀렸습니다)" if retry else ""),
            QLineEdit.Password)
        return pw if ok else None

    def _load_doc(self, path, password=None):
        """PdfDoc 을 열고 (필요하면 암호를 물어) 페이지 정보까지 읽는다. 실패하면 None"""
        try:
            doc = E.PdfDoc(path)
        except Exception as e:
            QMessageBox.critical(self, APP_NAME, f"파일을 열 수 없습니다.\n{path}\n\n{e}")
            return None
        if doc.needs_pass:
            if not (password and doc.authenticate(password)):
                for n in range(3):
                    pw = self._ask_password(doc.name, n > 0)
                    if pw is None:
                        doc.close()
                        return None
                    if doc.authenticate(pw):
                        break
                else:
                    doc.close()
                    QMessageBox.warning(self, APP_NAME, "암호가 올바르지 않아 문서를 열지 못했습니다.")
                    return None
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            doc.load()
        finally:
            QApplication.restoreOverrideCursor()
        if doc.page_count == 0:
            doc.close()
            QMessageBox.warning(self, APP_NAME, "페이지가 없는 문서입니다.")
            return None
        return doc

    def _open_one(self, path):
        if not os.path.isfile(path):
            QMessageBox.warning(self, APP_NAME, f"파일을 찾을 수 없습니다.\n{path}")
            self._remove_recent(path)
            return
        doc = self._load_doc(path)
        if doc is None:
            return
        OPEN_DOCS[id(doc)] = doc
        tab = DocTab(doc, self.renderer, self, grid_w=int(self.settings.value("grid_w", 160)))
        tab.view.pageChanged.connect(self._on_page)
        tab.view.zoomChanged.connect(self._on_zoom)
        tab.view.style_for = lambda tool: self.annot_styles.get(tool, {})
        tab.view.annotsChanged.connect(lambda t=tab: self.doc_changed(t))
        tab.view.annotSelected.connect(self._sync_style_controls)
        tab.view.toolFinished.connect(self._tool_finished)
        tab.view.measure_scale = lambda page, t=tab: self.scale_for(t, page)
        tab.view.measureInfo.connect(lambda txt: self.st_file.setText(f"  측정: {txt}"))
        tab.view.calibrateMeasured.connect(lambda page, length, t=tab: self.scale_dialog(t, page, length))
        tab.view.notice.connect(lambda text: self.notify(text, msec=6000))
        tab.view.pending_image = self.pending_stamp
        tab.set_sidebar_visible(self.a_side.isChecked())
        idx = self.tabs.addTab(tab, doc.name)
        self.tabs.setTabToolTip(idx, doc.path)
        self.tabs.setCurrentIndex(idx)
        self._update_state()
        self._add_recent(path)
        last = self._last_page(path)
        QApplication.processEvents()
        tab.view.cur_page = last if 0 <= last < doc.page_count else 0
        tab.view.apply_fit()
        tab.view.go_to_page(tab.view.cur_page)
        tab.thumbs.set_current(tab.view.cur_page)
        tab.view.update_visible()
        QTimer.singleShot(400, lambda t=tab: self._hint_scanned(t))

    def close_tab(self, index):
        if index < 0:
            return True
        w = self.tabs.widget(index)
        if isinstance(w, DocTab):
            if w.doc.modified:
                self.tabs.setCurrentIndex(index)
                r = QMessageBox.question(
                    self, APP_NAME, f"'{w.doc.name}' 의 변경 내용을 저장할까요?",
                    QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
                if r == QMessageBox.Cancel:
                    return False
                if r == QMessageBox.Save and not self.save(w):
                    return False
            self._save_last_page(w.doc.path, w.view.cur_page)
            self.tabs.removeTab(self.tabs.indexOf(w))
            OPEN_DOCS.pop(id(w.doc), None)
            w.shutdown()
            w.deleteLater()
        self._update_state()
        return True

    # ------------------------------------------------------------ 저장
    def save(self, tab=None):
        t = tab or self.cur
        if not t:
            return False
        if not t.doc.is_pdf:
            return self.save_as(t)
        if not t.doc.modified:
            return True
        return self._save_to(t, t.doc.path)

    def save_as(self, tab=None):
        t = tab or self.cur
        if not t:
            return False
        d = t.doc
        base = os.path.splitext(d.path)[0] + ".pdf"
        path, _ = QFileDialog.getSaveFileName(self, "다른 이름으로 저장", base, "PDF 파일 (*.pdf)")
        if not path:
            return False
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        return self._save_to(t, os.path.abspath(path))

    def _save_to(self, t, path):
        d = t.doc
        n_red = sum(1 for lst in d.annots.values() for a in lst if a.get("type") == "redact")
        if n_red:
            same = os.path.normcase(os.path.abspath(path)) == os.path.normcase(d.path)
            r = QMessageBox.warning(
                self, APP_NAME,
                f"가림 영역 {n_red}곳 아래의 글자·그림이 영구히 지워집니다."
                + ("\n원본 파일에 덮어쓰므로 되돌릴 수 없습니다. 다른 이름으로 저장하는 것을 권합니다." if same else "")
                + "\n\n계속할까요?", QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if r != QMessageBox.Yes:
                return False
        pw = d.primary.password
        ok, res = run_tasks(self, "저장", [(E.job_write_temp, (d.plan(), path))], total=0)
        if not ok:
            return False
        try:
            E.finalize_replace(res[0], path)          # 원본 핸들을 닫고 바꿔치기 (화면 쪽 프로세스)
        except Exception as e:
            QMessageBox.critical(self, APP_NAME, f"저장하지 못했습니다.\n{path}\n\n{e}")
            return False
        newdoc = self._load_doc(path, pw)
        if newdoc is None:
            return False
        OPEN_DOCS.pop(id(d), None)
        OPEN_DOCS[id(newdoc)] = newdoc
        t.replace_doc(newdoc)
        i = self.tabs.indexOf(t)
        self.tabs.setTabToolTip(i, newdoc.path)
        self._add_recent(path)
        self._update_state()
        self.notify(f"저장했습니다 — {os.path.basename(path)}")
        return True

    # ------------------------------------------------------------ 페이지 편집
    def move_pages(self, tab, rows, target):
        new = tab.doc.move_pages(rows, target)
        if new:
            tab.after_edit(select_rows=new)

    def _open_source(self, path):
        try:
            src = E.Source(path)
        except Exception as e:
            QMessageBox.warning(self, APP_NAME, f"파일을 열 수 없습니다.\n{path}\n\n{e}")
            return None
        if src.needs_pass:
            for n in range(3):
                pw = self._ask_password(src.name, n > 0)
                if pw is None:
                    src.close()
                    return None
                if src.authenticate(pw):
                    break
            else:
                src.close()
                return None
        return src

    def insert_files(self, tab, paths, at):
        total, first = 0, None
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for p in paths:
                src = self._open_source(p)
                if src is None:
                    continue
                rows = tab.doc.insert_source(src, at)
                if first is None and rows:
                    first = rows[0]
                at += len(rows)
                total += len(rows)
        finally:
            QApplication.restoreOverrideCursor()
        if total:
            tab.after_edit(select_rows=list(range(first, first + total)))
            self.notify(f"{total}쪽을 삽입했습니다.", [("실행 취소", self.undo)])

    def insert_from_doc(self, tab, src_doc, rows, at):
        refs = [src_doc.refs[r] for r in rows if 0 <= r < src_doc.page_count]
        new = tab.doc.insert_refs(refs, at, annots_from=src_doc)
        if new:
            tab.after_edit(select_rows=new)
            self.notify(f"'{src_doc.name}' 에서 {len(new)}쪽을 복사해 넣었습니다.", [("실행 취소", self.undo)])

    def insert_dialog(self, after=True, tab=None):
        t = tab or self.cur
        if not t:
            return
        start = self.settings.value("last_dir", "")
        paths, _ = QFileDialog.getOpenFileNames(self, "삽입할 파일", start, E.OPEN_FILTER)
        if not paths:
            return
        rows = t.selected_rows()
        at = (max(rows) + 1) if after else min(rows)
        self.insert_files(t, paths, at)

    def delete_pages(self):
        t = self.cur
        if not t:
            return
        rows = t.selected_rows()
        try:
            if t.doc.delete_pages(rows):
                t.after_edit(keep_page=min(rows))
                self.notify(f"{len(rows)}쪽을 삭제했습니다.", [("실행 취소", self.undo)])
        except ValueError as e:
            QMessageBox.information(self, APP_NAME, str(e))

    def rotate_pages(self, delta):
        t = self.cur
        if not t:
            return
        rows = t.selected_rows()
        if t.doc.rotate_pages(rows, delta):
            t.after_edit(select_rows=rows if len(rows) > 1 or t.is_grid() else None,
                         keep_page=t.view.cur_page)

    def undo(self):
        t = self.cur
        if t and t.doc.undo():
            t.after_edit()

    def redo(self):
        t = self.cur
        if t and t.doc.redo():
            t.after_edit()

    def copy_pages(self, tab):
        rows = tab.selected_rows()
        refs = [tab.doc.refs[r] for r in rows]
        if self.page_clip:
            for s in self.page_clip[1]:
                s.release()
        srcs = list({r.src for r in refs})
        for s in srcs:
            s.acquire()
        self.page_clip = (refs, srcs, tab.doc)
        self.notify(f"{len(refs)}쪽을 복사했습니다. 다른 위치나 문서에서 붙여넣기 하세요.")

    def paste_pages(self, tab, after=True):
        if not self.page_clip:
            return
        refs = [r for r in self.page_clip[0] if not r.src.closed]
        rows = tab.selected_rows()
        at = (max(rows) + 1) if after else min(rows)
        src_doc = self.page_clip[2]
        new = tab.doc.insert_refs(refs, at, annots_from=None if src_doc.closed else src_doc)
        if new:
            tab.after_edit(select_rows=new)

    def page_menu(self, tab, panel, pos):
        rows = panel.selected_rows()
        m = QMenu(self)
        if len(rows) == 1:
            m.addAction("이 페이지 보기", lambda: (tab.show_grid(False), tab.view.go_to_page(rows[0])))
            m.addSeparator()
        if rows:
            m.addAction(icons.icon("page_ccw"), "왼쪽으로 회전", lambda: self.rotate_pages(-90))
            m.addAction(icons.icon("page_cw"), "오른쪽으로 회전", lambda: self.rotate_pages(90))
            m.addAction(icons.icon("delete"), f"삭제 ({len(rows)}쪽)", self.delete_pages)
            m.addSeparator()
            m.addAction("복사", lambda: self.copy_pages(tab))
        a = m.addAction("붙여넣기 (뒤에)", lambda: self.paste_pages(tab, True))
        a.setEnabled(bool(self.page_clip))
        m.addSeparator()
        m.addAction(icons.icon("insert"), "앞에 파일 삽입…", lambda: self.insert_dialog(False, tab))
        m.addAction(icons.icon("insert"), "뒤에 파일 삽입…", lambda: self.insert_dialog(True, tab))
        m.addSeparator()
        if rows:
            m.addAction(icons.icon("extract"), "선택한 페이지 추출·분할…", lambda: self.extract_dialog("extract"))
            m.addAction(icons.icon("to_image"), "선택한 페이지를 이미지로…", self.to_image_dialog)
            m.addSeparator()
        m.addAction("모두 선택", panel.selectAll)
        m.exec(pos)

    # ------------------------------------------------------------ 도구
    def _after_outputs(self, outputs, open_after, folder=None, open_pdf=False):
        if not outputs:
            return
        target = folder or os.path.dirname(outputs[0])
        if open_after:
            if open_pdf and len(outputs) == 1 and E.is_pdf_path(outputs[0]):
                self.open_files(outputs)
            else:
                reveal(target if len(outputs) > 1 else outputs[0])
        msg = (f"{len(outputs)}개 파일을 저장했습니다." if len(outputs) > 1
               else f"저장했습니다 — {os.path.basename(outputs[0])}")
        acts = [("폴더 열기", lambda: reveal(target if len(outputs) > 1 else outputs[0]))]
        if len(outputs) == 1 and E.is_pdf_path(outputs[0]) and not (open_after and open_pdf):
            acts.insert(0, ("열기", lambda: self.open_files(outputs)))
        self.notify(msg, acts, 7000)

    def merge_dialog(self, files=()):
        if not files and self.tabs.count() > 1:
            files = [t.doc.path for t in self.tab_list() if t.doc.is_pdf]
        dlg = MergeDialog(self, files)
        if dlg.exec() == QDialog.Accepted:
            self._after_outputs(dlg.outputs, dlg.open_after, open_pdf=True)

    def extract_dialog(self, preset="extract"):
        t = self.cur
        if not t:
            return
        sel = t.active_panel().selected_rows()
        dlg = ExtractDialog(self, t.doc, sel, preset)
        if dlg.exec() == QDialog.Accepted:
            if dlg.delete_rows:
                try:
                    t.doc.delete_pages(dlg.delete_rows)
                    t.after_edit(keep_page=min(dlg.delete_rows))
                except ValueError:
                    pass
            self._after_outputs(dlg.outputs, dlg.open_after,
                                folder=getattr(dlg, "folder", None), open_pdf=(dlg.mode == "one"))

    def to_image_dialog(self):
        t = self.cur
        if not t:
            return
        dlg = ToImageDialog(self, t.doc, t.active_panel().selected_rows())
        if dlg.exec() == QDialog.Accepted:
            self._after_outputs(dlg.outputs, dlg.open_after, folder=dlg.folder)

    def images_to_pdf_dialog(self, files=()):
        dlg = ImagesToPdfDialog(self, files)
        if dlg.exec() == QDialog.Accepted:
            self._after_outputs(dlg.outputs, dlg.open_after, folder=getattr(dlg, "folder", None),
                                open_pdf=(dlg.mode == "one"))

    # ------------------------------------------------------------ 최근 파일 / 마지막 페이지
    def _recent(self):
        v = self.settings.value("recent", [])
        if isinstance(v, str):
            v = [v]
        return [p for p in (v or []) if p]

    def _add_recent(self, path):
        lst = [p for p in self._recent() if os.path.normcase(p) != os.path.normcase(path)]
        lst.insert(0, path)
        self.settings.setValue("recent", lst[:MAX_RECENT])
        self._update_recent_ui()

    def _remove_recent(self, path):
        lst = [p for p in self._recent() if os.path.normcase(p) != os.path.normcase(path)]
        self.settings.setValue("recent", lst)
        self._update_recent_ui()

    def _update_recent_ui(self):
        lst = self._recent()
        self.m_recent.clear()
        for n, p in enumerate(lst):
            a = self.m_recent.addAction(f"&{(n + 1) % 10}  {os.path.basename(p)}")
            a.setToolTip(p)
            a.triggered.connect(lambda checked=False, p=p: self.open_files([p]))
        if lst:
            self.m_recent.addSeparator()
            self.m_recent.addAction("목록 지우기", self._clear_recent)
        self.m_recent.setEnabled(bool(lst))
        self.start.refresh(lst)

    def _clear_recent(self):
        self.settings.setValue("recent", [])
        self._update_recent_ui()

    def _last_page(self, path):
        d = self.settings.value("last_pages", {}) or {}
        try:
            return int(d.get(os.path.normcase(path), 0))
        except (TypeError, ValueError, AttributeError):
            return 0

    def _save_last_page(self, path, page):
        d = self.settings.value("last_pages", {}) or {}
        if not isinstance(d, dict):
            d = {}
        key = os.path.normcase(path)
        d.pop(key, None)
        d[key] = int(page)
        while len(d) > 200:
            d.pop(next(iter(d)))
        self.settings.setValue("last_pages", d)

    # ------------------------------------------------------------ 이동 대화상자
    def goto_dialog(self):
        t = self.cur
        if not t:
            return
        n = t.doc.page_count
        i, ok = QInputDialog.getInt(self, "페이지로 이동", f"페이지 번호 (1 ~ {n})", t.view.cur_page + 1, 1, n)
        if ok:
            t.show_grid(False)
            t.view.go_to_page(i - 1)

    # ------------------------------------------------------------ 인쇄
    def print_doc(self):
        t = self.cur
        if not t:
            return
        od = PrintOptionsDialog(self)
        if od.exec() != QDialog.Accepted:
            return
        opt = od.values()
        n = t.doc.page_count
        printer = QPrinter(QPrinter.HighResolution)
        printer.setDocName(t.doc.name)
        printer.setFromTo(1, n)
        dlg = QPrintDialog(printer, self)
        dlg.setMinMax(1, n)
        dlg.setOption(QPrintDialog.PrintPageRange, True)
        dlg.setOption(QPrintDialog.PrintCurrentPage, True)
        sel = t.explicit_selection()
        dlg.setOption(QPrintDialog.PrintSelection, bool(sel))
        if dlg.exec() != QDialog.Accepted:
            return
        rng = printer.printRange()
        if rng == QPrinter.PageRange:
            pages = list(range(printer.fromPage() - 1, printer.toPage()))
        elif rng == QPrinter.CurrentPage:
            pages = [t.view.cur_page]
        elif rng == QPrinter.Selection and sel:
            pages = sel
        else:
            pages = list(range(n))
        self._print_pages(printer, t.doc, pages, opt)

    def _print_pages(self, printer, doc, pages, opt):
        """opt: scale(None=용지에 맞춤), tile, overlap_mm, rotate, gray, dpi"""
        import math
        res = printer.resolution()
        prog = QProgressDialog("인쇄 준비 중…", "취소", 0, len(pages), self)
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(300)
        painter = QPainter()
        if not painter.begin(printer):
            QMessageBox.warning(self, APP_NAME, "프린터를 시작하지 못했습니다.")
            return
        first = True

        def new_sheet():
            nonlocal first
            if not first:
                printer.newPage()
            first = False

        try:
            area = printer.pageLayout().paintRectPixels(res)
            aw, ah = area.width(), area.height()                 # 인쇄 가능 영역 (프린터 픽셀)
            pw_pt, ph_pt = aw / res * 72.0, ah / res * 72.0       # 같은 영역 (pt)
            for k, p in enumerate(pages):
                if prog.wasCanceled():
                    break
                prog.setValue(k)
                prog.setLabelText(f"{p + 1}쪽 인쇄 중… ({k + 1}/{len(pages)})")
                QApplication.processEvents()
                w, h = doc.page_size(p)
                rot = 0
                if opt["rotate"] and (w > h) != (pw_pt > ph_pt):
                    rot = 90
                    w, h = h, w
                scale = opt["scale"] if opt["scale"] is not None else min(pw_pt / w, ph_pt / h)
                out_w, out_h = w * scale, h * scale                # 종이에 찍힐 크기 (pt)
                ov = opt["overlap_mm"] * 72.0 / 25.4

                def sheets(ow, oh):
                    return (max(1, math.ceil((ow - ov) / (pw_pt - ov))) *
                            max(1, math.ceil((oh - ov) / (ph_pt - ov))))
                # 용지보다 10% 넘게 클 때만 나눠 찍음 (A4를 A4에 100%로 찍을 때 여백 때문에 4장으로 쪼개지지 않게)
                big = out_w > pw_pt * 1.1 or out_h > ph_pt * 1.1
                if opt["tile"] and big and opt["rotate"] and sheets(out_h, out_w) < sheets(out_w, out_h):
                    rot = (rot + 90) % 360                         # 장 수가 적게 나오는 방향으로
                    w, h, out_w, out_h = h, w, out_h, out_w
                # 렌더 해상도: 지정 dpi, 단 너무 큰 그림은 줄임 (최대 1.2억 픽셀)
                dpi = opt["dpi"] * scale
                if (w * dpi / 72) * (h * dpi / 72) > 120_000_000:
                    dpi = 72.0 * math.sqrt(120_000_000 / (w * h))
                img = doc.render(p, dpi / 72.0, rot, gray=opt["gray"], with_annots=True)
                if img is None:
                    continue
                px_per_pt = img.width() / w
                if opt["tile"] and big:
                    sx, sy = pw_pt - ov, ph_pt - ov
                    nx = max(1, math.ceil((out_w - ov) / sx))
                    ny = max(1, math.ceil((out_h - ov) / sy))
                    for iy in range(ny):
                        for ix in range(nx):
                            new_sheet()
                            x0, y0 = ix * sx, iy * sy                       # 출력 좌표 (pt)
                            tw, th = min(pw_pt, out_w - x0), min(ph_pt, out_h - y0)
                            src = QRectF(x0 / scale * px_per_pt, y0 / scale * px_per_pt,
                                         tw / scale * px_per_pt, th / scale * px_per_pt)
                            dst = QRectF(0, 0, tw / 72.0 * res, th / 72.0 * res)
                            painter.drawImage(dst, img, src)
                            painter.setPen(QColor(120, 120, 120))
                            f = QFont(self.font())
                            f.setPixelSize(max(8, int(res * 0.09)))
                            painter.setFont(f)
                            painter.drawText(QRectF(0, ah - res * 0.2, aw - res * 0.1, res * 0.2),
                                             Qt.AlignRight | Qt.AlignVCenter,
                                             f"{p + 1}쪽  {iy + 1}-{ix + 1} / {ny}×{nx}")
                else:
                    new_sheet()
                    tw, th = out_w / 72.0 * res, out_h / 72.0 * res
                    painter.drawImage(QRectF((aw - tw) / 2.0, (ah - th) / 2.0, tw, th), img)
                del img
            prog.setValue(len(pages))
        finally:
            painter.end()

    # ------------------------------------------------------------ 오류 / 다른 실행에서 받은 파일
    def show_error(self, summary, log_path):
        self.notify(f"오류가 발생했습니다 — {summary[:80]}",
                    [("로그 보기", lambda: reveal(log_path))], 12000)

    def receive_files(self, files):
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        if files:
            self.open_files(files)

    # ------------------------------------------------------------ 속성 / 정보
    def show_properties(self):
        t = self.cur
        if not t:
            return
        md = t.doc.metadata()
        w, h = t.doc.page_size(0)

        def fmt_date(s):
            m = re.match(r"D:(\d{4})(\d{2})(\d{2})(\d{2})?(\d{2})?", s or "")
            if not m:
                return s or ""
            y, mo, d, hh, mm = m.groups()
            return f"{y}-{mo}-{d}" + (f" {hh}:{mm or '00'}" if hh else "")

        size = md.get("_filesize", 0)
        size_txt = f"{size / 1024 / 1024:.2f} MB" if size >= 1024 * 1024 else f"{size / 1024:.1f} KB"
        rows = [
            ("파일", t.doc.path),
            ("크기", f"{size_txt} ({size:,} 바이트)"),
            ("페이지 수", f"{md.get('_pages', 0)}쪽" + ("  (저장하지 않은 변경 있음)" if t.doc.modified else "")),
            ("첫 페이지 크기", f"{w * 25.4 / 72:.1f} × {h * 25.4 / 72:.1f} mm  ({w:.0f} × {h:.0f} pt)"),
            ("PDF 버전", md.get("format", "")),
            ("제목", md.get("title", "")),
            ("작성자", md.get("author", "")),
            ("주제", md.get("subject", "")),
            ("키워드", md.get("keywords", "")),
            ("작성 프로그램", md.get("creator", "")),
            ("PDF 변환", md.get("producer", "")),
            ("만든 날짜", fmt_date(md.get("creationDate", ""))),
            ("수정한 날짜", fmt_date(md.get("modDate", ""))),
            ("암호화", "예" if md.get("_encrypted") else "아니요"),
        ]
        dlg = QDialog(self)
        dlg.setWindowTitle("문서 속성")
        form = QFormLayout()
        for k, v in rows:
            lab = QLabel(str(v) if v else "-")
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lab.setWordWrap(True)
            form.addRow(k + " :", lab)
        bb = QDialogButtonBox(QDialogButtonBox.Ok)
        bb.accepted.connect(dlg.accept)
        lay = QVBoxLayout(dlg)
        lay.addLayout(form)
        lay.addWidget(bb)
        dlg.resize(540, dlg.sizeHint().height())
        dlg.exec()

    # ------------------------------------------------------------ 사용 현황 · 새 버전 안내
    def usage_enabled(self):
        return self.a_usage.isChecked() and not usage.disabled_by_env()

    def start_usage(self):
        """프로그램을 띄운 뒤 한 번 호출 (main.py)"""
        if self.usage_enabled() and not self._usage_started:
            self._usage_started = True
            self._usage_send("start", reply=True)
            self._usage_timer.start()

    def _usage_send(self, event, reply=False):
        import threading

        def work():
            r = usage.post(event)
            if reply:
                self.usageReply.emit(r)
        threading.Thread(target=work, daemon=True).start()

    def _toggle_usage(self, on=None):
        on = self.a_usage.isChecked()
        self.settings.setValue("usage/enabled", on)
        if on:
            self.start_usage()
            self.notify("사용 현황 보내기를 켰습니다. 새 버전이 나오면 알려 드립니다.")
        else:
            self._usage_timer.stop()
            if self._usage_started:
                self._usage_send("exit")
            self._usage_started = False
            self.notify("사용 현황 보내기를 껐습니다. 새 버전 안내도 받지 않습니다.")

    def _on_usage_reply(self, res):
        nv = usage.newer_version(res)
        if not nv:
            return
        latest, url, note = nv
        if self.settings.value("usage/skip_version", "") == latest:
            return
        from PySide6.QtGui import QDesktopServices
        text = f"새 버전 {latest} 이(가) 있습니다 (현재 {APP_VERSION})." + (f"  {note}" if note else "")
        self.notify(text, [("내려받기", lambda: QDesktopServices.openUrl(QUrl(url))),
                           ("이 버전 알리지 않기", lambda: self.settings.setValue("usage/skip_version", latest))],
                    20000)

    def show_about(self):
        dlg = QDialog(self)
        dlg.setWindowTitle(f"{APP_NAME} 정보")
        lab = QLabel(f"<b>{APP_NAME}</b> {APP_VERSION}<br>제작자 : {AUTHOR}<br><br>"
                     f"© {COPYRIGHT_YEAR} {AUTHOR} · AGPL-3.0 · 보증 없음")
        bb = QDialogButtonBox(QDialogButtonBox.Ok)
        b_lic = bb.addButton("라이선스", QDialogButtonBox.ActionRole)
        b_lic.clicked.connect(lambda: self.show_license(dlg))
        bb.accepted.connect(dlg.accept)
        lay = QVBoxLayout(dlg)
        lay.addWidget(lab)
        lay.addWidget(bb)
        dlg.exec()

    def show_license(self, parent=None):
        """라이선스·오픈소스 표기 (AGPL 이 요구하는 안내를 모아 둔 창)"""
        text = None
        for d in (os.path.dirname(os.path.abspath(sys.argv[0])), os.path.dirname(os.path.abspath(__file__))):
            f = os.path.join(d, "LICENSE")
            if os.path.isfile(f):
                try:
                    with open(f, encoding="utf-8") as fh:
                        text = fh.read()
                    break
                except OSError:
                    pass
        dlg = QDialog(parent or self)
        dlg.setWindowTitle("라이선스")
        head = QLabel(
            f"{APP_NAME} © {COPYRIGHT_YEAR} {AUTHOR}<br>"
            "이 프로그램은 GNU Affero General Public License v3(AGPL-3.0)에 따라 누구나 사용·수정·배포할 수 있으며, "
            "어떠한 보증도 없습니다.<br>"
            f"소스 코드 : <a href='{SOURCE_URL}'>{SOURCE_URL}</a><br><br>"
            "사용한 오픈소스<br>"
            "· PDF 엔진: PyMuPDF / MuPDF (© Artifex Software, AGPL-3.0)<br>"
            "· UI: Qt for Python (PySide6, © The Qt Company, LGPL-3.0)<br>"
            + ("" if usage.disabled_by_env() else
               f"<br><span style='color:gray'>설치 ID : {usage.install_id()}</span>"))
        head.setWordWrap(True)
        head.setOpenExternalLinks(True)
        head.setTextInteractionFlags(Qt.TextBrowserInteraction)
        body = QPlainTextEdit()
        body.setReadOnly(True)
        body.setPlainText(text or "라이선스 전문: https://www.gnu.org/licenses/agpl-3.0.html")
        bb = QDialogButtonBox(QDialogButtonBox.Ok)
        bb.accepted.connect(dlg.accept)
        lay = QVBoxLayout(dlg)
        lay.addWidget(head)
        lay.addWidget(body, 1)
        lay.addWidget(bb)
        dlg.resize(640, 560)
        dlg.exec()

    # ------------------------------------------------------------ 드래그앤드롭
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        paths = [p for p in paths if os.path.isfile(p)]
        if not paths:
            return
        e.acceptProposedAction()
        imgs = [p for p in paths if E.is_image_path(p)]
        if len(imgs) > 1 and len(imgs) == len(paths):
            # 이미지 여러 장을 놓으면 PDF 만들기로 연결
            QTimer.singleShot(0, lambda: self.images_to_pdf_dialog(imgs))
        else:
            QTimer.singleShot(0, lambda: self.open_files(paths))

    # ------------------------------------------------------------ 종료
    def closeEvent(self, e):
        while self.tabs.count():
            if not self.close_tab(self.tabs.count() - 1):
                e.ignore()
                return
        self.settings.setValue("geometry", self.saveGeometry())
        if self.page_clip:
            for s in self.page_clip[1]:
                s.release()
            self.page_clip = None
        self.renderer.stop()
        if self._usage_started:              # 종료 기록 (최대 2초만 기다림)
            import threading
            self._usage_timer.stop()
            th = threading.Thread(target=lambda: usage.post("exit", timeout=2), daemon=True)
            th.start()
            th.join(2.5)
        super().closeEvent(e)

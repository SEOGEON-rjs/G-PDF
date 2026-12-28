# -*- coding: utf-8 -*-
"""
문서 보기 화면 (QGraphicsView)

- 페이지마다 PageItem 하나. 장면(scene) 단위 = PDF pt, 보기 배율 = zoom × 96/72
- 화면에 보이는 페이지만 백그라운드 스레드에서 렌더 (앞뒤 1쪽 미리 렌더)
- 크게 확대하면 페이지 전체(base, 저해상도) 위에 512px 타일(고해상도)을 겹쳐 그림
  → 이동할 때 새로 보이는 타일만 렌더하고, 이미 그린 타일은 캐시에서 재사용
- 렌더 결과는 바이트 기준 예산으로 관리 (멀리 있는 페이지·오래된 타일부터 버림)
- 텍스트 선택: 단어 단위, 페이지를 넘어서도 선택 가능. 글자가 없는 곳을 끌면 화면 이동
- 텍스트 편집: 글자를 누르거나 끌어서 고르면 그 자리에 편집 칸이 열림 (저장 때 원래 글자를 바꿔 씀)
"""
import bisect
import math
import os

import pymupdf
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtCore import QByteArray
from PySide6.QtGui import (QColor, QCursor, QFont, QFontDatabase, QKeySequence, QPainter, QPixmap,
                           QTransform)
from PySide6.QtWidgets import (QApplication, QFrame, QGraphicsItem, QGraphicsScene,
                               QGraphicsView, QMenu, QPlainTextEdit)

import annotations as A
import textedit as TE
from renderer import RenderRequest

ANNOT_TOOLS = ("highlight", "underline", "strike", "note", "text", "rect", "ellipse",
               "line", "arrow", "ink", "image", "redact")
MARKUP_TOOLS = ("highlight", "underline", "strike")
SHAPE_TOOLS = ("rect", "ellipse", "line", "arrow", "text", "image", "redact")
MEASURE_TOOLS = ("m_dist", "m_area", "m_perim", "m_cal")
UNIT_MUL = {"mm": 1000.0, "cm": 100.0, "m": 1.0, "km": 0.001}

SCREEN = 96.0 / 72.0          # 100% = 실제 크기 (96dpi 화면 기준)
GAP = 10.0                    # 페이지 사이 간격 (pt)
MAX_BASE_PX = 8_000_000       # 페이지 전체 렌더 최대 픽셀 수 (넘으면 타일 방식)
TILE = 512                    # 타일 한 변 (장치 픽셀)
BASE_BUDGET = 320 * 1024 * 1024   # 페이지 전체 렌더 결과 메모리 예산
TILE_BUDGET = 192 * 1024 * 1024   # 타일 메모리 예산
ZOOM_MIN, ZOOM_MAX = 0.08, 64.0

C_SEARCH = QColor(255, 214, 0, 110)
C_CURRENT = QColor(255, 120, 0, 150)
C_SELECT = QColor(0, 120, 215, 80)


def _qrect(r):
    return QRectF(r.x0, r.y0, r.x1 - r.x0, r.y1 - r.y0)


class PageItem(QGraphicsItem):
    def __init__(self, index, geom):
        super().__init__()
        self.index = index
        self.annots = []          # 이 페이지 주석 (doc.annots 의 목록 그대로)
        self.images = {}          # 이미지 id -> QPixmap (뷰가 공유)
        self.sel = None           # 선택된 주석 번호
        self.preview = None       # 그리는 중인 주석
        self.decor_cb = None      # 머리글·워터마크 미리보기 그리기 (뷰가 넣어 줌)
        self.te_sig = None        # 글자 고치기 상태 (렌더 결과가 어느 상태의 것인지 구분)
        self.set_geom(geom)

    def set_geom(self, geom):
        self.prepareGeometryChange()
        self.geom = geom
        self.T = A.transform_for(geom)      # 주석 text 좌표 → 아이템 좌표
        self.rect = QRectF(0, 0, geom.iw, geom.ih)
        self.clear_pixmaps()
        self.hl_search, self.hl_current, self.hl_select = [], None, []

    def clear_pixmaps(self):
        self.base, self.base_scale, self.want_base = None, 0.0, 0.0
        self.tiles = {}           # (scale, tx, ty) -> (QRectF 아이템 좌표, QPixmap)
        self.tile_asked = set()   # (scale, tx, ty)

    def boundingRect(self):
        return self.rect.adjusted(-1, -1, 3, 3)

    def paint(self, p, option, widget=None):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 45))
        p.drawRect(self.rect.translated(1.2, 1.2))
        p.setBrush(Qt.white)
        p.drawRect(self.rect)
        if self.base is not None:
            p.drawPixmap(self.rect, self.base, QRectF(self.base.rect()))
        if self.tiles:
            for (sc, tx, ty), (r, pm) in sorted(self.tiles.items(), key=lambda kv: kv[0][0]):
                p.drawPixmap(r, pm, QRectF(pm.rect()))
        if self.annots or self.preview is not None:
            p.save()
            p.setClipRect(self.rect)
            p.setTransform(self.T, True)
            wt = p.worldTransform()
            s = math.hypot(wt.m11(), wt.m12()) or 1.0
            px = 1.0 / s
            for k, a in enumerate(self.annots):
                A.paint(p, a, self.images, px, selected=(k == self.sel))
            if self.preview is not None:
                A.paint(p, self.preview, self.images, px)
            p.restore()
            p.setPen(Qt.NoPen)
        if self.decor_cb is not None:
            self.decor_cb(p, self)
            p.setPen(Qt.NoPen)
        if self.hl_search:
            p.setBrush(C_SEARCH)
            for r in self.hl_search:
                p.drawRect(r)
        if self.hl_current is not None:
            p.setBrush(C_CURRENT)
            p.drawRect(self.hl_current)
        if self.hl_select:
            p.setBrush(C_SELECT)
            for r in self.hl_select:
                p.drawRect(r)


_TE_FAMILIES = {}               # 미리보기 글꼴: (종류, 값) -> Qt 글꼴 이름
_BASE14_QT = {"helv": "Arial", "hebo": "Arial", "tiro": "Times New Roman", "tibo": "Times New Roman",
              "cour": "Courier New", "cobo": "Courier New"}


class _InlineEdit(QPlainTextEdit):
    """텍스트 편집 칸: Enter 확정, Shift+Enter 줄바꿈, Esc 취소, 다른 곳을 누르면 확정"""
    committed = Signal()
    cancelled = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet("QPlainTextEdit{background:#fffbe6;border:1.5px solid #d93a2b;"
                           "border-radius:2px;padding:0px;color:#111;}")
        self.document().setDocumentMargin(2)
        self.textChanged.connect(self._fit)
        self._done = False
        self.min_w = 60

    def _fit(self):
        fm = self.fontMetrics()
        lines = self.toPlainText().split("\n") or [""]
        w = max(fm.horizontalAdvance(l) for l in lines) + fm.horizontalAdvance("  ") + 12
        h = fm.lineSpacing() * len(lines) + 10
        self.resize(max(self.min_w, w), h)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not (e.modifiers() & Qt.ShiftModifier):
            self._finish(True)
            return
        if e.key() == Qt.Key_Escape:
            self._finish(False)
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self._finish(True)

    def _finish(self, ok):
        if self._done:
            return
        self._done = True
        (self.committed if ok else self.cancelled).emit()


class DocView(QGraphicsView):
    pageChanged = Signal(int)
    zoomChanged = Signal(float)
    selectionChanged = Signal(bool)
    annotsChanged = Signal()
    annotSelected = Signal(object)      # 선택된 주석 dict 또는 None
    toolFinished = Signal()             # 한 번 쓰고 선택 도구로 돌아가야 할 때
    measureInfo = Signal(str)           # 측정 중인 값 (상태바 표시)
    calibrateMeasured = Signal(int, float)   # 두 점 축척 맞추기: (페이지, 길이 pt)
    notice = Signal(str)                # 아래쪽 알림으로 보여 줄 안내

    def __init__(self, doc, renderer, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.renderer = renderer
        self.owner = ("view", id(self))
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setBackgroundBrush(QColor("#cfd2d6"))
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setViewportUpdateMode(QGraphicsView.SmartViewportUpdate)
        self.setOptimizationFlags(QGraphicsView.DontSavePainterState)
        self.setFrameShape(QFrame.NoFrame)
        self.setAcceptDrops(False)            # 드래그앤드롭은 메인 창이 받음
        self.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setFocusPolicy(Qt.StrongFocus)

        self.zoom = 1.0
        self.fit_mode = "page"                # "width" | "page" | None (파일 열 때 기본: 쪽 맞춤)
        self.rot = 0
        self.mode = "select"
        self.cur_page = 0
        self.items, self.tops = [], []
        self._loaded = set()
        from collections import OrderedDict
        self._tile_lru = OrderedDict()     # (page, scale, tx, ty) -> bytes
        self._tile_bytes = 0

        self.sel_anchor = self.sel_focus = None
        self._selecting = False
        self._pan_last = None
        self.search_hits = {}
        self.current_hit = None
        self.images = {}                 # 이미지 id -> QPixmap
        self.style_for = lambda tool: {}  # 메인 창이 도구별 색·굵기를 알려 줌
        self.pending_image = None        # 도장·서명 도구: (이미지 id, 가로px, 세로px)
        self.sel_annot = None            # (페이지, 번호)
        self._adrag = None               # 주석 옮기기/크기 조절 상태
        self._draw = None                # 도형 그리기 상태
        self._poly = None                # 면적·둘레 측정 중인 점들
        self._te = None                  # 텍스트 편집 중: {"page", "k"(기존 번호 또는 None), "edit", "editor"}
        self._markup = False
        # 측정 축척: page -> (실제 m / pt, 단위, 소수 자리)  — 메인 창이 바꿔 끼움
        self.measure_scale = lambda page: (25.4 / 72.0 / 1000.0, "mm", 1, 1.0)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self.update_visible)

        self._build_items()
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.horizontalScrollBar().valueChanged.connect(self.schedule)
        self.verticalScrollBar().valueChanged.connect(lambda *_: self.te_commit())
        self.horizontalScrollBar().valueChanged.connect(lambda *_: self.te_commit())
        self.zoomChanged.connect(lambda *_: self.te_commit())
        renderer.done.connect(self._on_rendered)
        self.set_mode("select")

    # ------------------------------------------------------------ 배치
    def _build_items(self):
        self._scene.clear()
        self.items = []
        for i in range(self.doc.page_count):
            it = PageItem(i, self.doc.geom(i, self.rot))
            it.key = self.doc.ref_key(i)
            it.images = self.images
            it.annots = self.doc.annots_for(i)
            it.te_sig = self.doc.textedit_sig(self.doc.refs[i].uid)
            it.decor_cb = self._paint_decor
            self._scene.addItem(it)
            self.items.append(it)
        self._layout()

    def rebuild(self, keep_page=None):
        """문서 편집(순서 변경/삭제/회전/삽입) 후 화면 다시 구성. 바뀌지 않은 페이지의 렌더 결과는 재사용"""
        if getattr(self, "_te", None) is not None:
            self._te_close()                  # 페이지 번호가 바뀔 수 있으므로 편집 칸은 닫음
        self.renderer.cancel(self.owner)
        old = {}
        for it in self.items:
            if it.base is not None:
                old[it.key] = (it.base, it.base_scale, it.te_sig)
        page = self.cur_page if keep_page is None else keep_page
        self.clear_selection()
        self.sel_annot = None
        self._adrag = self._draw = self._poly = None
        self.search_hits, self.current_hit = {}, None
        self._loaded.clear()
        self._tile_lru.clear()
        self._tile_bytes = 0
        self._build_items()
        for it in self.items:
            hit = old.get(it.key)
            if hit and hit[2] == it.te_sig:      # 고친 글자 상태가 같을 때만 다시 씀
                it.base, it.base_scale = hit[0], hit[1]
                it.want_base = hit[1]
                self._loaded.add(it.index)
        self.cur_page = -1
        if self.fit_mode:
            self.cur_page = max(0, min(page, len(self.items) - 1))
            self.apply_fit()
        self.go_to_page(page)
        self.schedule()

    def _layout(self):
        y, maxw = GAP, 1.0
        self.tops = []
        for it in self.items:
            maxw = max(maxw, it.geom.iw)
        for it in self.items:
            it.setPos(-it.geom.iw / 2.0, y)
            self.tops.append(y)
            y += it.geom.ih + GAP
        self.max_w = maxw
        # 폭 맞춤 기준: 가장 흔한(중간값) 페이지 폭 — 작은 이미지나 큰 도면이 섞여도 배율이 튀지 않게
        ws = sorted(it.geom.iw for it in self.items)
        self.typical_w = ws[len(ws) // 2] if ws else maxw
        self._scene.setSceneRect(-maxw / 2.0 - GAP, 0, maxw + 2 * GAP, y)

    def page_at_scene_y(self, y):
        if not self.tops:
            return 0
        i = bisect.bisect_right(self.tops, y) - 1
        return max(0, min(i, len(self.items) - 1))

    # ------------------------------------------------------------ 배율
    def scale_factor(self):
        return self.zoom * SCREEN

    def set_zoom(self, z, anchor="center", keep_fit=False, pos=None):
        z = max(ZOOM_MIN, min(ZOOM_MAX, z))
        if not keep_fit:
            self.fit_mode = None
        # 기준점(마우스 위치 또는 화면 가운데)의 문서 위치를 직접 계산해 확대 후에도 같은 자리에 둔다.
        # Qt 의 AnchorUnderMouse 는 '마지막으로 마우스가 움직인 위치'를 쓰므로, 손 도구·쪽 이동처럼
        # 마우스를 움직이지 않고 화면이 바뀐 뒤에는 엉뚱한 곳(예: 1쪽)을 기준으로 확대된다.
        vp = self.viewport()
        p = None
        if anchor == "mouse":
            p = pos if pos is not None else QPointF(vp.mapFromGlobal(QCursor.pos()))
            if not QRectF(vp.rect()).contains(p):
                p = None
        if p is None:
            p = QPointF(vp.rect().center())
        sp = self.viewportTransform().inverted()[0].map(p)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.zoom = z
        s = self.scale_factor()
        self.setTransform(QTransform.fromScale(s, s))
        d = self.viewportTransform().map(sp) - p
        hsb, vsb = self.horizontalScrollBar(), self.verticalScrollBar()
        hsb.setValue(hsb.value() + round(d.x()))
        vsb.setValue(vsb.value() + round(d.y()))
        self.zoomChanged.emit(z)
        self.schedule()

    def zoom_in(self):
        self.set_zoom(self.zoom * 1.25)

    def zoom_out(self):
        self.set_zoom(self.zoom / 1.25)

    def set_fit(self, mode):
        self.fit_mode = mode
        self.apply_fit()
        self.go_to_page(self.cur_page)

    def apply_fit(self):
        if not self.items or self.fit_mode is None:
            return
        vw = max(50, self.viewport().width() - 24)
        vh = max(50, self.viewport().height() - 16)
        it = self.items[self.cur_page]
        if self.fit_mode == "width":
            z = vw / (self.typical_w * SCREEN)
        else:
            z = min(vw / (it.geom.iw * SCREEN), vh / ((it.geom.ih + GAP) * SCREEN))
        self.set_zoom(z, keep_fit=True)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.fit_mode:
            page = self.cur_page
            self.apply_fit()
            if self.fit_mode == "page":
                self.go_to_page(page)
        self.schedule()

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            steps = e.angleDelta().y() / 120.0
            if steps:
                self.set_zoom(self.zoom * (1.15 ** steps), anchor="mouse", pos=e.position())
            e.accept()
            return
        super().wheelEvent(e)

    # ------------------------------------------------------------ 회전
    def rotate_view(self, delta):
        page = self.cur_page
        self.rot = (self.rot + delta) % 360
        self.renderer.cancel(self.owner)
        self._loaded.clear()
        self._tile_lru.clear()
        self._tile_bytes = 0
        for i, it in enumerate(self.items):
            it.set_geom(self.doc.geom(i, self.rot))
            it.key = self.doc.ref_key(i)
        self._layout()
        self._refresh_search_highlights()
        self._refresh_selection()
        if self.fit_mode:
            self.apply_fit()
        self.go_to_page(page)
        self.schedule()

    # ------------------------------------------------------------ 이동
    def go_to_page(self, i, y_text=None):
        if not self.items:
            return
        i = max(0, min(i, len(self.items) - 1))
        it = self.items[i]
        off = 0.0
        if y_text is not None:
            r = it.geom.text_to_item_rect(pymupdf.Rect(0, y_text, 1, y_text + 1))
            off = max(0.0, r.y0 - 20.0 / self.scale_factor())
        target = it.y() + off - (GAP / 2.0 if y_text is None else 0.0)
        # 가로: 페이지가 화면보다 좁으면 페이지 가운데로, 넓으면 현재 위치를 페이지 안으로 맞춤
        vis = self.mapToScene(self.viewport().rect()).boundingRect()
        left, right = it.x(), it.x() + it.geom.iw
        if right - left <= vis.width():
            cx = (left + right) / 2.0
        else:
            cx = min(max(vis.center().x(), left + vis.width() / 2.0), right - vis.width() / 2.0)
        pt = self.mapFromScene(QPointF(cx, target))
        vsb = self.verticalScrollBar()
        hsb = self.horizontalScrollBar()
        vsb.setValue(vsb.value() + pt.y())
        hsb.setValue(hsb.value() + pt.x() - self.viewport().width() // 2)
        self._set_cur_page(i)
        self.schedule()

    def center_on_text_rect(self, page, rect):
        it = self.items[page]
        r = _qrect(it.geom.text_to_item_rect(rect))
        self.centerOn(it.mapToScene(r.center()))
        self._set_cur_page(page)
        self.schedule()

    def next_page(self):
        self.go_to_page(self.cur_page + 1)

    def prev_page(self):
        self.go_to_page(self.cur_page - 1)

    def _set_cur_page(self, i):
        if i != self.cur_page:
            self.cur_page = i
            self.pageChanged.emit(i)

    def _on_scroll(self):
        vis = self.mapToScene(self.viewport().rect()).boundingRect()
        # 화면 위쪽 1/3 지점이 걸친 페이지를 '현재 페이지'로 본다
        self._set_cur_page(self.page_at_scene_y(vis.top() + vis.height() / 3.0))
        self.schedule()

    # ------------------------------------------------------------ 렌더링
    def schedule(self, *a):
        self._timer.start()

    def update_visible(self):
        if not self.items or self.doc.closed:
            return
        vis = self.mapToScene(self.viewport().rect()).boundingRect()
        first = self.page_at_scene_y(vis.top())
        last = self.page_at_scene_y(vis.bottom())
        dpr = self.devicePixelRatioF()
        s = self.scale_factor() * dpr
        visible = range(first, last + 1)
        prefetch = [j for j in (first - 1, last + 1) if 0 <= j < len(self.items)]
        # 다른 배율로 요청해 둔 타일은 버림
        self.renderer.cancel_where(lambda r: r.owner == self.owner and isinstance(r.kind, tuple)
                                   and abs(r.scale - s) > 1e-9)

        for i in list(visible) + prefetch:
            it = self.items[i]
            area = it.geom.iw * it.geom.ih
            base_s = s if area * s * s <= MAX_BASE_PX else math.sqrt(MAX_BASE_PX / area)
            is_vis = i in visible
            if abs(it.want_base - base_s) > 1e-9:
                it.want_base = base_s
                self.renderer.submit(RenderRequest(self.owner, "base", i, self.doc, base_s,
                                                   self.rot, prio=(0 if is_vis else 5)))
            if is_vis and base_s < s * 0.999:
                self._request_tiles(it, vis, s)
            elif it.tiles or it.tile_asked:
                self._drop_tiles(it)
        self._enforce_budget(first, last)

    def _request_tiles(self, it, vis, s):
        """보이는 영역을 덮는 타일 중 아직 없는 것만 요청 (가운데부터)"""
        item_vis = it.mapRectFromScene(vis).intersected(it.rect)
        if item_vis.isEmpty():
            return
        size = TILE / s                                   # 타일 한 변 (아이템 좌표, pt)
        tx0, ty0 = int(item_vis.left() // size), int(item_vis.top() // size)
        tx1, ty1 = int(item_vis.right() // size), int(item_vis.bottom() // size)
        cx, cy = (tx0 + tx1) / 2.0, (ty0 + ty1) / 2.0
        # 현재 배율이 아닌 타일은 새 타일이 다 오면 버림 (그 전까진 흐린 대신 보임)
        cur = [(tx, ty) for tx in range(tx0, tx1 + 1) for ty in range(ty0, ty1 + 1)]
        have_all = all((s, tx, ty) in it.tiles for tx, ty in cur)
        if have_all:
            stale = [k for k in it.tiles if abs(k[0] - s) > 1e-9]
            for k in stale:
                self._forget_tile(it, k)
            if stale:
                it.update()
        for tx, ty in sorted(cur, key=lambda t: abs(t[0] - cx) + abs(t[1] - cy)):
            key = (s, tx, ty)
            if key in it.tiles:
                self._tile_lru.move_to_end((it.index,) + key, last=True)
                continue
            if key in it.tile_asked:
                continue
            r = QRectF(tx * size, ty * size, size, size).intersected(it.rect)
            if r.isEmpty():
                continue
            it.tile_asked.add(key)
            clip = it.geom.item_to_disp_rect(pymupdf.Rect(r.left(), r.top(), r.right(), r.bottom()))
            self.renderer.submit(RenderRequest(
                self.owner, ("tile", tx, ty), it.index, self.doc, s, self.rot, clip_disp=clip, clip_item=r,
                prio=1 + abs(tx - cx) + abs(ty - cy)))

    def _forget_tile(self, it, key):
        r_pm = it.tiles.pop(key, None)
        lk = (it.index,) + key
        if lk in self._tile_lru:
            self._tile_bytes -= self._tile_lru.pop(lk)
        return r_pm

    def _drop_tiles(self, it):
        for k in list(it.tiles):
            self._forget_tile(it, k)
        it.tile_asked.clear()
        it.update()

    @staticmethod
    def _pm_bytes(pm):
        return pm.width() * pm.height() * 4 if pm is not None else 0

    def _enforce_budget(self, first, last):
        """바이트 예산을 넘으면 화면에서 먼 페이지부터 렌더 결과를 버림 (보이는 페이지는 유지)"""
        used = sum(self._pm_bytes(self.items[j].base) for j in self._loaded)
        if used > BASE_BUDGET:
            mid = (first + last) / 2.0
            for j in sorted(self._loaded, key=lambda j: -abs(j - mid)):
                if first <= j <= last or used <= BASE_BUDGET:
                    break
                used -= self._pm_bytes(self.items[j].base)
                self._drop_tiles(self.items[j])
                self.items[j].clear_pixmaps()
                self._loaded.discard(j)
        while self._tile_bytes > TILE_BUDGET and self._tile_lru:
            (page, sc, tx, ty), nb = next(iter(self._tile_lru.items()))
            it = self.items[page] if page < len(self.items) else None
            if it is not None and first <= page <= last and abs(sc - self.scale_factor() * self.devicePixelRatioF()) < 1e-9:
                # 지금 보이는 타일까지 버려야 하면 중단 (예산보다 화면이 우선)
                break
            self._tile_lru.popitem(last=False)
            self._tile_bytes -= nb
            if it is not None:
                it.tiles.pop((sc, tx, ty), None)
                it.update()

    def _on_rendered(self, req):
        if req.owner != self.owner or req.rot != self.rot or req.page >= len(self.items) \
                or req.ver != self.doc.version:
            return
        it = self.items[req.page]
        if req.te != it.te_sig:
            return                      # 글자를 고치기 전에 요청한 그림
        if req.kind == "base":
            if abs(req.scale - it.want_base) < 1e-9 or it.base is None:
                it.base = QPixmap.fromImage(req.image)
                it.base_scale = req.scale
                self._loaded.add(req.page)
                it.update()
        elif isinstance(req.kind, tuple):
            key = (req.scale, req.kind[1], req.kind[2])
            it.tile_asked.discard(key)
            if abs(req.scale - self.scale_factor() * self.devicePixelRatioF()) > 1e-9:
                return
            pm = QPixmap.fromImage(req.image)
            self._forget_tile(it, key)
            it.tiles[key] = (req.clip_item, pm)
            nb = self._pm_bytes(pm)
            self._tile_lru[(req.page,) + key] = nb
            self._tile_bytes += nb
            it.update(req.clip_item)

    def shutdown(self):
        self.renderer.cancel(self.owner)
        try:
            self.renderer.done.disconnect(self._on_rendered)
        except (RuntimeError, TypeError):
            pass

    # ------------------------------------------------------------ 검색 표시
    def set_search_hits(self, hits, current=None):
        """hits: {page: [text Rect, ...]}, current: (page, Rect) 또는 None"""
        self.search_hits = hits
        self.current_hit = current
        self._refresh_search_highlights()

    def _refresh_search_highlights(self):
        for it in self.items:
            if it.hl_search or it.hl_current is not None:
                it.hl_search, it.hl_current = [], None
                it.update()
        for p, rects in self.search_hits.items():
            it = self.items[p]
            it.hl_search = [_qrect(it.geom.text_to_item_rect(r)) for r in rects]
            it.update()
        if self.current_hit:
            p, r = self.current_hit
            it = self.items[p]
            it.hl_current = _qrect(it.geom.text_to_item_rect(r))
            it.update()

    # ------------------------------------------------------------ 도구 모드
    def set_mode(self, mode):
        self.cancel_poly()
        self.te_commit()
        self.mode = mode
        if mode != "select":
            self.select_annot(None)
        if mode == "hand":
            self.setDragMode(QGraphicsView.ScrollHandDrag)
            self.viewport().unsetCursor()
        else:
            self.setDragMode(QGraphicsView.NoDrag)
            if mode == "select" or mode in MARKUP_TOOLS or mode == "textedit":
                self.viewport().setCursor(Qt.IBeamCursor)
            else:
                self.viewport().setCursor(Qt.CrossCursor)

    # ------------------------------------------------------------ 주석
    def invalidate_renders(self):
        """레이어를 켜고 끄는 등 페이지 모양이 통째로 바뀌었을 때 모든 렌더를 새로"""
        self.renderer.cancel(self.owner)
        self._tile_lru.clear()
        self._tile_bytes = 0
        self._loaded.clear()
        for it in self.items:
            it.clear_pixmaps()
            it.update()
        self.schedule()

    def refresh_annots(self, pages=None):
        """문서의 주석이 바뀌었을 때 화면 갱신 (이미지 캐시도 채움)"""
        redraw = False
        for i in (range(len(self.items)) if pages is None else pages):
            if 0 <= i < len(self.items):
                it = self.items[i]
                it.annots = self.doc.annots_for(i)
                sig = self.doc.textedit_sig(self.doc.refs[i].uid)
                if sig != it.te_sig:            # 고친 글자가 바뀜 → 페이지 그림을 새로
                    it.te_sig = sig
                    it.want_base = -1.0
                    self._drop_tiles(it)
                    redraw = True
                for a in it.annots:
                    self._ensure_image(a.get("image_id"))
                if self.sel_annot and self.sel_annot[0] == i:
                    it.sel = self.sel_annot[1] if self.sel_annot[1] < len(it.annots) else None
                it.update()
        if redraw:
            self.schedule()

    def _ensure_image(self, image_id):
        if image_id and image_id not in self.images and image_id in self.doc.images:
            pm = QPixmap()
            pm.loadFromData(self.doc.images[image_id])
            self.images[image_id] = pm

    def select_annot(self, sel):
        """sel: (페이지, 번호) 또는 None"""
        if self.sel_annot and self.sel_annot[0] < len(self.items):
            it = self.items[self.sel_annot[0]]
            it.sel = None
            it.update()
        self.sel_annot = sel
        if sel:
            it = self.items[sel[0]]
            it.sel = sel[1]
            it.update()
        self.annotSelected.emit(self.selected_annot())

    def selected_annot(self):
        if not self.sel_annot:
            return None
        p, k = self.sel_annot
        lst = self.doc.annots_for(p) if p < len(self.items) else []
        return lst[k] if k < len(lst) else None

    def _set_page_annots(self, page, lst, push=True):
        self.doc.set_annots(page, lst, push=push)
        self.refresh_annots([page])
        self.annotsChanged.emit()

    def add_annot(self, page, a, select=False):
        self._ensure_image(a.get("image_id"))
        lst = list(self.doc.annots_for(page)) + [a]
        self._set_page_annots(page, lst)
        if select:
            self.select_annot((page, len(lst) - 1))

    def delete_selected_annot(self):
        if not self.sel_annot:
            return False
        p, k = self.sel_annot
        lst = list(self.doc.annots_for(p))
        if k < len(lst):
            del lst[k]
            self.sel_annot = None
            self.items[p].sel = None
            self._set_page_annots(p, lst)
            self.annotSelected.emit(None)
            return True
        return False

    def update_selected_annot(self, changes):
        """색·굵기·글자 크기 등을 선택한 주석에 적용"""
        a = self.selected_annot()
        if a is None:
            return False
        p, k = self.sel_annot
        lst = list(self.doc.annots_for(p))
        new = dict(a)
        new.update({key: v for key, v in changes.items() if key != "fontsize" or a["type"] == "text"})
        if a["type"] == "textedit" and "color" in changes:
            new["color_set"] = True              # 줄마다의 원래 색 대신 고른 색으로
        if new == a:
            return False
        lst[k] = new
        self._set_page_annots(p, lst)
        self.annotSelected.emit(new)
        return True

    def edit_annot_text(self, page, k):
        from PySide6.QtWidgets import QInputDialog
        lst = list(self.doc.annots_for(page))
        a = lst[k]
        title = "메모" if a["type"] == "note" else "텍스트"
        text, ok = QInputDialog.getMultiLineText(self, title, "내용", a.get("text", ""))
        if ok and text != a.get("text", ""):
            lst[k] = dict(a, text=text)
            self._set_page_annots(page, lst)

    # ------------------------------------------------------------ 텍스트 편집
    def _te_font(self, page, a):
        """미리보기·편집 칸에 쓸 Qt 글꼴 이름과 굵게 여부, 저장 때 쓸 글꼴 설명"""
        import engine as E
        try:
            with E.LOCK:
                pg = self.doc.source_page(page)
                label, kind, val = TE.resolve_font(pg, a.get("font", ""), a.get("flags", 0), a.get("text", ""))
        except Exception:
            label, kind, val = "대체 글꼴", "base14", "helv"
        st, bold = TE.style_of(a.get("font", ""), a.get("flags", 0))
        if kind == "base14":
            fam = _BASE14_QT.get(val, "Arial")
        else:
            key = (kind, val if kind == "file" else hash(val))
            fam = _TE_FAMILIES.get(key)
            if fam is None:
                fid = (QFontDatabase.addApplicationFont(val) if kind == "file"
                       else QFontDatabase.addApplicationFontFromData(QByteArray(val)))
                fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
                fam = fams[0] if fams else ("Batang" if st == "serif" else "Malgun Gothic")
                _TE_FAMILIES[key] = fam
        return label, fam, bold

    def _te_find(self, page, x0, y0, x1, y1):
        """누른 점(또는 끈 영역)의 조각들 → (지울 기존 편집 번호들, 새 편집 dict)
        - 누르기: 이미 고친 곳이면 그 편집을 다시 엶
        - 끌기: 걸친 조각으로 새 묶음을 만들고, 걸친 기존 편집은 묶음에 합침(고친 글자 유지)"""
        lst = self.doc.annots_for(page)
        click = abs(x1 - x0) < 2 * self._px() and abs(y1 - y0) < 2 * self._px()
        r = pymupdf.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        if click:
            for k in range(len(lst) - 1, -1, -1):
                a = lst[k]
                if a.get("type") == "textedit" and \
                        pymupdf.Rect(A.textedit_bbox(a)).contains(pymupdf.Point(x0, y0)):
                    return [k], a
        segs = self.doc.text_segments(page)
        if click:
            sg = TE.segment_at(segs, x0, y0)
            sel = [sg] if sg else []
        else:
            sel = TE.segments_in(segs, r)
        # 걸친 기존 편집: 그 편집이 덮던 조각도 묶음에 넣는다
        merged = []
        for k, a in enumerate(lst):
            if a.get("type") != "textedit":
                continue
            boxes = [pymupdf.Rect(b) for b in a.get("segs") or [a["rect"]]]
            hit = any(pymupdf.Rect(sg["bbox"]).intersects(b) for sg in sel for b in boxes) or \
                (not click and pymupdf.Rect(A.textedit_bbox(a)).intersects(r))
            if hit:
                merged.append(k)
                for b in boxes:
                    for sg in segs:
                        if sg not in sel and pymupdf.Rect(sg["bbox"]).intersects(b) and \
                                abs(pymupdf.Rect(sg["bbox"]).y0 - b.y0) < 0.5 and abs(pymupdf.Rect(sg["bbox"]).x0 - b.x0) < 0.5:
                            sel.append(sg)
        if not sel:
            if len(merged) == 1:
                return merged, lst[merged[0]]
            return [], None
        if merged:
            sel = TE.segments_in(sel, pymupdf.Rect(-1e9, -1e9, 1e9, 1e9))   # 읽는 순서로 다시 정렬
        e = TE.make_edit(sel)
        if len(merged) == 1 and lst[merged[0]].get("orig") == e["orig"]:
            return merged, lst[merged[0]]       # 같은 곳을 다시 고르면 그 편집 그대로
        text = e["orig"]
        for k in merged:                        # 이미 고친 줄은 고친 글자로 바꿔 넣음
            a = lst[k]
            if a.get("orig") and a["orig"] in text:
                text = text.replace(a["orig"], a.get("text", ""), 1)
        e["text"] = text
        return merged, e

    def te_open(self, page, k, edit):
        """편집 칸 열기. k: 바꿀(합칠) 기존 편집 번호 목록 또는 번호 하나 또는 None"""
        if k is None:
            k = []
        elif isinstance(k, int):
            k = [k]
        self.te_commit()
        it = self.items[page]
        label, fam, bold = self._te_font(page, edit)
        ed = _InlineEdit(self.viewport())
        f = QFont(fam)
        f.setBold(bold)
        f.setPixelSize(max(9, int(round(float(edit.get("size", 10)) * self.scale_factor()))))
        ed.setFont(f)
        ed.setPlainText(edit.get("text", ""))
        # 원래 글자 영역의 화면 위치 (회전과 상관없이 감싸는 사각형의 왼쪽 위)
        tr = A.transform_for(it.geom)
        x0, y0, x1, y1 = edit["rect"]
        poly = tr.map(QRectF(x0, y0, x1 - x0, y1 - y0))
        vr = self.mapFromScene(it.mapToScene(poly)).boundingRect()
        ed.min_w = max(60, vr.width() + 16)
        ed.move(max(0, vr.left() - 4), max(0, vr.top() - 4))
        ed._fit()
        cur = ed.textCursor()
        cur.select(cur.SelectionType.Document)
        ed.setTextCursor(cur)
        self._te = {"page": page, "k": k, "edit": edit, "editor": ed}
        ed.committed.connect(self.te_commit)
        ed.cancelled.connect(self.te_cancel)
        ed.show()
        ed.setFocus()
        self.notice.emit(f"글자 고치기 — Enter: 확정, Shift+Enter: 줄바꿈, Esc: 취소  ·  저장 글꼴: {label}")

    def _te_close(self):
        te, self._te = self._te, None
        if te is not None:
            ed = te["editor"]
            ed._done = True
            ed.hide()
            ed.deleteLater()
            self.setFocus()
        return te

    def te_cancel(self):
        self._te_close()

    def te_commit(self):
        te = self._te
        if te is None:
            return
        text = te["editor"].toPlainText().rstrip("\n")
        self._te_close()
        page, ks, edit = te["page"], te["k"], te["edit"]
        if page >= len(self.items):
            return
        lst = list(self.doc.annots_for(page))
        ks = [k for k in ks if k < len(lst)]
        same_edit = len(ks) == 1 and lst[ks[0]] is edit
        if same_edit and text == edit.get("text"):
            return                                   # 바뀐 것 없음
        if not ks and text == edit.get("orig"):
            return                                   # 새로 열었다가 그대로 닫음
        keep = [a for i, a in enumerate(lst) if i not in ks]
        if text != edit.get("orig"):
            new = dict(edit, text=text)
            _, fam, bold = self._te_font(page, new)
            new["qfamily"], new["qbold"] = fam, bold
            keep.append(new)                         # 원래와 같으면 편집 없이 원래 글자로 되돌림
        self.select_annot(None)
        self._set_page_annots(page, keep)

    def _text_point_on(self, page, pos):
        """뷰 좌표 → 지정한 페이지의 text 좌표 (페이지 밖이어도 그대로)"""
        it = self.items[page]
        ip = it.mapFromScene(self.mapToScene(pos))
        return it.geom.item_to_text_point(ip.x(), ip.y())

    def _px(self):
        return 1.0 / self.scale_factor()

    def _style(self):
        st = dict(self.style_for(self.mode) or {})
        return st

    def _shape_annot(self, page, x0, y0, x1, y1, final=False):
        st = self._style()
        t = self.mode
        base = {"type": t, "color": st.get("color", [0.85, 0.2, 0.15]), "width": st.get("width", 1.5),
                "opacity": st.get("opacity", 1.0)}
        if t in ("line", "arrow"):
            base.update(p1=[x0, y0], p2=[x1, y1])
            return base
        rect = A.norm_rect([x0, y0, x1, y1])
        rot = self.doc.page_rotation(page)
        small = (rect[2] - rect[0]) < 4 * self._px() * 3 and (rect[3] - rect[1]) < 4 * self._px() * 3
        if t == "image" and self.pending_image:
            iid, iw, ih = self.pending_image
            vw, vh = (iw, ih) if rot in (0, 180) else (ih, iw)      # 저장 후 보이는 방향 기준 비율
            if small and final:
                W = 113.0                                           # 기본 폭 40mm
                Wt = W if rot in (0, 180) else W * ih / iw
                Ht = Wt * vh / vw
                rect = [x0 - Wt / 2, y0 - Ht / 2, x0 + Wt / 2, y0 + Ht / 2]
            else:
                w = max(rect[2] - rect[0], 4.0)
                h = w * vh / vw
                rect = [rect[0], rect[1], rect[0] + w, rect[1] + h]
            base.update(rect=rect, image_id=iid, rot=rot)
            return base
        if t == "text":
            fs = float(st.get("fontsize", 14))
            if small and final:
                rect = [x0, y0, x0 + fs * 12, y0 + fs * 2.2] if rot in (0, 180) else \
                    [x0, y0, x0 + fs * 2.2, y0 + fs * 12]
            base.update(rect=rect, text="", fontsize=fs, rot=rot, frame=bool(st.get("frame", False)))
            return base
        if t == "redact":
            return {"type": "redact", "rect": rect, "color": st.get("color", [0, 0, 0])}
        base.update(rect=rect)
        if st.get("fill"):
            base["fill"] = st["fill"]
        return base

    # ------------------------------------------------------------ 머리글·워터마크 미리보기
    def _paint_decor(self, p, it):
        dec = self.doc.decor
        if not dec:
            return
        import engine as E
        n = len(self.items)
        key = (repr(sorted(dec.items())), n)
        if getattr(self, "_decor_key", None) != key:
            self._decor_key = key
            self._decor_pages = {k: set(E.decor_pages(v, n)) for k, v in dec.items()}
        m11, m12, m21, m22, dx, dy = it.geom.disp_to_item_affine()
        T = QTransform(m11, m12, m21, m22, dx, dy)
        w, h = it.geom.w, it.geom.h
        p.save()
        p.setClipRect(it.rect)
        p.setTransform(T, True)
        wm = dec.get("watermark")
        if wm and it.index in self._decor_pages.get("watermark", ()) and wm.get("text"):
            fs = float(wm.get("fontsize", 60))
            p.save()
            p.translate(w / 2, h / 2)
            p.rotate(-float(wm.get("angle", 45)))
            f = QFont()
            f.setPixelSize(100)
            p.setFont(f)
            p.setPen(A.qcolor(wm.get("color", (0.8, 0, 0)), float(wm.get("opacity", 0.2))))
            k = fs / 100.0
            p.scale(k, k)
            p.drawText(QRectF(-5000, -80, 10000, 160), Qt.AlignCenter, wm["text"])
            p.restore()
        hd = dec.get("header")
        if hd and it.index in self._decor_pages.get("header", ()):
            name = os.path.splitext(os.path.basename(self.doc.path or ""))[0]
            fs = float(hd.get("fontsize", 9))
            f = QFont()
            f.setPixelSize(100)
            p.setFont(f)
            p.setPen(A.qcolor(hd.get("color", (0.2, 0.2, 0.2))))
            k = fs / 100.0
            for slot, x0, y0, x1, y1, align in E.header_boxes(w, h, hd):
                tpl = (hd.get("items") or {}).get(slot, "")
                if not tpl:
                    continue
                text = E.header_text(tpl, it.index, n, name, hd.get("start", 1))
                al = {"left": Qt.AlignLeft, "center": Qt.AlignHCenter, "right": Qt.AlignRight}[align]
                p.save()
                p.translate(x0, y0)
                p.scale(k, k)
                p.drawText(QRectF(0, 0, (x1 - x0) / k, (y1 - y0) / k), al | Qt.AlignTop, text)
                p.restore()
        p.restore()

    # ------------------------------------------------------------ 측정
    def measure_label(self, page, kind, points):
        factor, unit, dec = self.measure_scale(page)[:3]
        length, area = A.measure_values(points, kind)
        mul = UNIT_MUL.get(unit, 1.0)
        if kind == "area":
            return f"A = {area * factor * factor * mul * mul:,.{dec}f} {unit}²"
        if kind == "perim":
            return f"L = {length * factor * mul:,.{dec}f} {unit}"
        return f"{length * factor * mul:,.{dec}f} {unit}"

    def _measure_annot(self, page, kind, points):
        st = self._style()
        return {"type": "measure", "kind": kind, "points": [list(q) for q in points],
                "label": self.measure_label(page, kind, points) if len(points) >= 2 else "",
                "color": st.get("color", [0.1, 0.35, 0.9]), "width": st.get("width", 1.2),
                "fontsize": st.get("fontsize", 9), "rot": self.doc.page_rotation(page)}

    def _snap(self, page, ox, oy, x, y, mods):
        """Shift: 45도 단위로 맞춤 (보이는 화면 기준)"""
        if not (mods & Qt.ShiftModifier):
            return x, y
        g = self.items[page].geom
        ax, ay = g.text_to_item_point(ox, oy)
        bx, by = g.text_to_item_point(x, y)
        ang = math.atan2(by - ay, bx - ax)
        d = math.hypot(bx - ax, by - ay)
        ang = round(ang / (math.pi / 4)) * (math.pi / 4)
        return g.item_to_text_point(ax + d * math.cos(ang), ay + d * math.sin(ang))

    def _poly_preview(self):
        d = self._poly
        it = self.items[d["page"]]
        pts = d["points"] + ([d["hover"]] if d.get("hover") else [])
        kind = "area" if self.mode == "m_area" else "perim"
        it.preview = self._measure_annot(d["page"], kind, pts) if len(pts) >= 1 else None
        if it.preview is not None:
            self.measureInfo.emit(it.preview["label"])
        it.update()

    def finish_poly(self):
        d = self._poly
        if d is None:
            return
        self._poly = None
        it = self.items[d["page"]]
        it.preview = None
        it.update()
        pts = d["points"]
        kind = "area" if self.mode == "m_area" else "perim"
        if len(pts) >= (3 if kind == "area" else 2):
            self.add_annot(d["page"], self._measure_annot(d["page"], kind, pts))

    def cancel_poly(self):
        if self._poly is not None:
            it = self.items[self._poly["page"]]
            it.preview = None
            it.update()
            self._poly = None

    def _pick_color_for_selected(self):
        from PySide6.QtWidgets import QColorDialog
        a = self.selected_annot()
        if a is None:
            return
        c = QColorDialog.getColor(A.qcolor(a.get("color", (1, 0, 0))), self, "색 고르기")
        if c.isValid():
            self.update_selected_annot({"color": [c.redF(), c.greenF(), c.blueF()]})

    def _finish_markup(self):
        """마크업 도구(형광펜·밑줄·취소선)로 선택한 글자에 주석 붙이기"""
        st = self._style()
        added = []
        for p, words in self._iter_selected() or []:
            lines, cur, key = [], [], None
            for w in words:
                k = (w[5], w[6])
                if k != key and cur:
                    lines.append(cur)
                    cur = []
                cur.append(w[:4])
                key = k
            if cur:
                lines.append(cur)
            if not lines:
                continue
            a = {"type": self.mode, "quads": A.markup_quads(lines),
                 "color": st.get("color", [1, 0.83, 0]), "opacity": st.get("opacity", 1.0), "width": 1}
            added.append((p, a))
        self.clear_selection()
        if not added:
            return
        self.doc.begin_annot_edit()
        for p, a in added:
            self.doc.set_annots(p, list(self.doc.annots_for(p)) + [a], push=False)
            self.refresh_annots([p])
        self.annotsChanged.emit()

    def apply_markup_to_selection(self, tool):
        """이미 선택해 둔 글자에 바로 형광펜 등을 적용"""
        if not self.has_selection():
            return False
        old = self.mode
        self.mode = tool
        self._finish_markup()
        self.mode = old
        return True

    # ------------------------------------------------------------ 텍스트 선택
    def _hit(self, pos):
        """뷰 좌표 -> (페이지, text 공간 x, y)"""
        sp = self.mapToScene(pos)
        i = self.page_at_scene_y(sp.y())
        it = self.items[i]
        ip = it.mapFromScene(sp)
        x = min(max(ip.x(), 0.0), it.geom.iw)
        y = min(max(ip.y(), 0.0), it.geom.ih)
        inside = it.rect.contains(ip)
        tx, ty = it.geom.item_to_text_point(x, y)
        return i, tx, ty, inside

    def _word_at(self, page, x, y, strict):
        return self.doc.word_index(page).at(x, y, strict)

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or not self.items or self.mode == "hand":
            return super().mousePressEvent(e)
        if self._te is not None:
            self.te_commit()
        pos = e.position().toPoint()
        page, x, y, inside = self._hit(pos)
        px = self._px()
        mode = self.mode
        if mode == "textedit":
            if inside:
                self._draw = {"page": page, "x0": x, "y0": y, "x1": x, "y1": y, "te": True}
            e.accept()
            return

        if mode == "select":
            # 1) 선택된 주석의 손잡이
            a = self.selected_annot()
            if a is not None and self.sel_annot[0] == page:
                h = A.handle_at(a, x, y, px)
                if h:
                    self._adrag = {"page": page, "k": self.sel_annot[1], "orig": a, "handle": h,
                                   "start": (x, y), "pushed": False}
                    e.accept()
                    return
            # 2) 주석 위를 누르면 선택 + 옮기기
            if inside:
                k = A.hit_index(self.doc.annots_for(page), x, y, px)
                if k is not None:
                    self.clear_selection()
                    self.select_annot((page, k))
                    self._adrag = {"page": page, "k": k, "orig": self.doc.annots_for(page)[k],
                                   "handle": None, "start": (x, y), "pushed": False}
                    self.viewport().setCursor(Qt.SizeAllCursor)
                    e.accept()
                    return
            self.select_annot(None)

        if mode == "select" or mode in MARKUP_TOOLS:
            k = self._word_at(page, x, y, strict=(mode == "select")) if inside else None
            if k is not None:
                if e.modifiers() & Qt.ShiftModifier and self.sel_anchor:
                    self.sel_focus = (page, k)
                else:
                    self.sel_anchor = self.sel_focus = (page, k)
                self._selecting = True
                self._markup = mode in MARKUP_TOOLS
                self._refresh_selection()
            elif mode == "select":
                self.clear_selection()
                self._pan_last = e.position()
                self.viewport().setCursor(Qt.ClosedHandCursor)
            e.accept()
            return

        if not inside:
            e.accept()
            return
        if mode == "note":
            from PySide6.QtWidgets import QInputDialog
            text, ok = QInputDialog.getMultiLineText(self, "메모", "메모 내용")
            if ok:
                st = self._style()
                self.add_annot(page, {"type": "note", "pos": [x - A.NOTE_SIZE / 2, y - A.NOTE_SIZE / 2],
                                      "text": text, "color": st.get("color", [1, 0.83, 0])}, select=True)
                self.toolFinished.emit()
            e.accept()
            return
        if mode in ("m_area", "m_perim"):
            if self._poly is None or self._poly["page"] != page:
                self.cancel_poly()
                self._poly = {"page": page, "points": [[x, y]], "hover": None}
            else:
                last = self._poly["points"][-1]
                x, y = self._snap(page, last[0], last[1], x, y, e.modifiers())
                if abs(x - last[0]) + abs(y - last[1]) > 0.5 * self._px():
                    self._poly["points"].append([x, y])
            self._poly_preview()
            e.accept()
            return
        if mode in ("m_dist", "m_cal"):
            self._draw = {"page": page, "x0": x, "y0": y, "x1": x, "y1": y, "measure": True}
            self._update_preview()
            e.accept()
            return
        if mode == "ink":
            self._draw = {"page": page, "strokes": [[[x, y]]]}
            self._update_preview()
            e.accept()
            return
        if mode in SHAPE_TOOLS:
            if mode == "image" and not self.pending_image:
                self.toolFinished.emit()
                return
            self._draw = {"page": page, "x0": x, "y0": y, "x1": x, "y1": y}
            self._update_preview()
            e.accept()
            return
        super().mousePressEvent(e)

    def _update_preview(self):
        d = self._draw
        it = self.items[d["page"]]
        if d.get("te"):
            it.preview = {"type": "rect", "rect": A.norm_rect([d["x0"], d["y0"], d["x1"], d["y1"]]),
                          "color": [0.18, 0.49, 0.88], "width": 0.8, "opacity": 0.9}
            it.update()
            return
        if d.get("measure"):
            it.preview = self._measure_annot(d["page"], "dist", [[d["x0"], d["y0"]], [d["x1"], d["y1"]]])
            self.measureInfo.emit(it.preview["label"])
            it.update()
            return
        if "strokes" in d:
            st = self._style()
            it.preview = {"type": "ink", "strokes": d["strokes"], "color": st.get("color", [0.85, 0.2, 0.15]),
                          "width": st.get("width", 1.5), "opacity": st.get("opacity", 1.0)}
        else:
            it.preview = self._shape_annot(d["page"], d["x0"], d["y0"], d["x1"], d["y1"])
            if it.preview.get("type") == "text":
                it.preview["frame"] = True
        it.update()

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        if self._adrag is not None:
            d = self._adrag
            x, y = self._text_point_on(d["page"], pos)
            sx, sy = d["start"]
            if not d["pushed"]:
                if abs(x - sx) < 2 * self._px() and abs(y - sy) < 2 * self._px():
                    return
                self.doc.begin_annot_edit()          # 실행 취소는 드래그 한 번에 한 단계
                d["pushed"] = True
            if d["handle"]:
                keep = d["orig"]["type"] == "image" or bool(e.modifiers() & Qt.ShiftModifier)
                new = A.resized(d["orig"], d["handle"], x, y, keep_aspect=keep)
            else:
                new = A.moved(d["orig"], x - sx, y - sy)
            lst = list(self.doc.annots_for(d["page"]))
            lst[d["k"]] = new
            self.doc.set_annots(d["page"], lst, push=False)
            self.refresh_annots([d["page"]])
            e.accept()
            return
        if self._draw is not None:
            self._autoscroll(pos)
            x, y = self._text_point_on(self._draw["page"], pos)
            if self._draw.get("measure"):
                x, y = self._snap(self._draw["page"], self._draw["x0"], self._draw["y0"], x, y, e.modifiers())
            if "strokes" in self._draw:
                last = self._draw["strokes"][-1][-1]
                if abs(x - last[0]) + abs(y - last[1]) >= 1.5 * self._px():
                    self._draw["strokes"][-1].append([x, y])
            else:
                self._draw["x1"], self._draw["y1"] = x, y
            self._update_preview()
            e.accept()
            return
        if self._poly is not None:
            x, y = self._text_point_on(self._poly["page"], pos)
            last = self._poly["points"][-1]
            self._poly["hover"] = list(self._snap(self._poly["page"], last[0], last[1], x, y, e.modifiers()))
            self._poly_preview()
            e.accept()
            return
        if self._selecting:
            self._autoscroll(pos)
            page, x, y, _ = self._hit(pos)
            k = self._word_at(page, x, y, strict=False)
            if k is not None and (page, k) != self.sel_focus:
                self.sel_focus = (page, k)
                self._refresh_selection()
            e.accept()
            return
        if self._pan_last is not None:
            d = e.position() - self._pan_last
            self._pan_last = e.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(d.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(d.y()))
            e.accept()
            return
        if self.mode == "select" and self.items and not (e.buttons() & Qt.LeftButton):
            self._hover_cursor(pos)
        super().mouseMoveEvent(e)

    def _hover_cursor(self, pos):
        """선택 도구에서 주석 위에 올라가면 커서 모양으로 알려 줌"""
        page, x, y, inside = self._hit(pos)
        px = self._px()
        a = self.selected_annot()
        if a is not None and self.sel_annot[0] == page:
            h = A.handle_at(a, x, y, px)
            if h:
                cur = {"tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor, "tr": Qt.SizeBDiagCursor,
                       "bl": Qt.SizeBDiagCursor, "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor,
                       "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor}.get(h, Qt.CrossCursor)
                self.viewport().setCursor(cur)
                return
        if inside and A.hit_index(self.doc.annots_for(page), x, y, px) is not None:
            self.viewport().setCursor(Qt.SizeAllCursor)
        else:
            self.viewport().setCursor(Qt.IBeamCursor)

    def _autoscroll(self, pos):
        h = self.viewport().height()
        vsb = self.verticalScrollBar()
        if pos.y() < 10:
            vsb.setValue(vsb.value() - 20)
        elif pos.y() > h - 10:
            vsb.setValue(vsb.value() + 20)

    def mouseReleaseEvent(self, e):
        if self._adrag is not None:
            d = self._adrag
            self._adrag = None
            self.viewport().setCursor(Qt.IBeamCursor)
            if d["pushed"]:
                self.annotsChanged.emit()
                self.annotSelected.emit(self.selected_annot())
            e.accept()
            return
        if self._draw is not None:
            d = self._draw
            self._draw = None
            it = self.items[d["page"]]
            it.preview = None
            it.update()
            if d.get("te"):
                k, edit = self._te_find(d["page"], d["x0"], d["y0"], d["x1"], d["y1"])
                if edit is None:
                    self.notice.emit("고칠 글자가 없습니다. 스캔한 페이지의 글자는 그림이라 고칠 수 없습니다.")
                else:
                    self.te_open(d["page"], k, edit)
                e.accept()
                return
            if d.get("measure"):
                length = math.hypot(d["x1"] - d["x0"], d["y1"] - d["y0"])
                if length >= 2:
                    if self.mode == "m_cal":
                        self.calibrateMeasured.emit(d["page"], length)
                    else:
                        self.add_annot(d["page"], self._measure_annot(
                            d["page"], "dist", [[d["x0"], d["y0"]], [d["x1"], d["y1"]]]))
                e.accept()
                return
            if "strokes" in d:
                st = self._style()
                self.add_annot(d["page"], {"type": "ink", "strokes": d["strokes"],
                                           "color": st.get("color", [0.85, 0.2, 0.15]),
                                           "width": st.get("width", 1.5), "opacity": st.get("opacity", 1.0)})
            else:
                a = self._shape_annot(d["page"], d["x0"], d["y0"], d["x1"], d["y1"], final=True)
                t = a["type"]
                if t in ("rect", "ellipse", "redact") and (a["rect"][2] - a["rect"][0] < 2 or a["rect"][3] - a["rect"][1] < 2):
                    e.accept()
                    return
                if t in ("line", "arrow") and abs(a["p1"][0] - a["p2"][0]) + abs(a["p1"][1] - a["p2"][1]) < 2:
                    e.accept()
                    return
                if t == "text":
                    from PySide6.QtWidgets import QInputDialog
                    text, ok = QInputDialog.getMultiLineText(self, "텍스트 상자", "내용")
                    if not ok or not text.strip():
                        e.accept()
                        return
                    a["text"] = text
                self.add_annot(d["page"], a, select=t in ("text", "image"))
                if t in ("text", "image"):
                    self.toolFinished.emit()          # 넣은 뒤 바로 옮기거나 크기 조절할 수 있게
            e.accept()
            return
        if self._selecting:
            self._selecting = False
            if self._markup:
                self._markup = False
                self._finish_markup()
            else:
                self.selectionChanged.emit(self.has_selection())
            e.accept()
            return
        if self._pan_last is not None:
            self._pan_last = None
            self.viewport().setCursor(Qt.IBeamCursor)
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        if self._poly is not None and e.button() == Qt.LeftButton:
            pts = self._poly["points"]
            if len(pts) >= 2 and abs(pts[-1][0] - pts[-2][0]) + abs(pts[-1][1] - pts[-2][1]) < 3 * self._px():
                pts.pop()                       # 더블클릭의 두 번째 클릭으로 생긴 중복 점
            self.finish_poly()
            e.accept()
            return
        if self.mode == "select" and e.button() == Qt.LeftButton and self.items:
            page, x, y, inside = self._hit(e.position().toPoint())
            if inside:
                ka = A.hit_index(self.doc.annots_for(page), x, y, self._px())
                if ka is not None and self.doc.annots_for(page)[ka]["type"] in ("note", "text"):
                    self.edit_annot_text(page, ka)
                    e.accept()
                    return
                if ka is not None and self.doc.annots_for(page)[ka]["type"] == "textedit":
                    self.te_open(page, [ka], self.doc.annots_for(page)[ka])
                    e.accept()
                    return
            k = self._word_at(page, x, y, strict=True) if inside else None
            if k is not None:
                self.sel_anchor = self.sel_focus = (page, k)
                self._refresh_selection()
                self.selectionChanged.emit(True)
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def _sel_range(self):
        if not self.sel_anchor or not self.sel_focus:
            return None
        a, b = sorted([self.sel_anchor, self.sel_focus])
        return a, b

    def _iter_selected(self):
        rng = self._sel_range()
        if not rng:
            return
        (pa, ka), (pb, kb) = rng
        for p in range(pa, pb + 1):
            words = self.doc.words(p)
            if not words:
                continue
            s = ka if p == pa else 0
            t = kb if p == pb else len(words) - 1
            yield p, words[s:t + 1]

    def _refresh_selection(self):
        touched = set()
        for p, words in self._iter_selected() or []:
            it = self.items[p]
            rects, cur, key = [], None, None
            for w in words:   # 같은 줄의 단어는 한 사각형으로 합침
                k = (w[5], w[6])
                r = pymupdf.Rect(w[:4])
                if k == key and cur is not None:
                    cur |= r
                else:
                    if cur is not None:
                        rects.append(cur)
                    cur, key = r, k
            if cur is not None:
                rects.append(cur)
            it.hl_select = [_qrect(it.geom.text_to_item_rect(r)) for r in rects]
            it.update()
            touched.add(p)
        for it in self.items:
            if it.index not in touched and it.hl_select:
                it.hl_select = []
                it.update()

    def has_selection(self):
        return self._sel_range() is not None

    def clear_selection(self):
        if self.sel_anchor:
            self.sel_anchor = self.sel_focus = None
            self._refresh_selection()
            self.selectionChanged.emit(False)

    def select_all(self):
        n = len(self.items)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            first = next((p for p in range(n) if self.doc.words(p)), None)
            last = next((p for p in range(n - 1, -1, -1) if self.doc.words(p)), None)
        finally:
            QApplication.restoreOverrideCursor()
        if first is None:
            return
        self.sel_anchor = (first, 0)
        self.sel_focus = (last, len(self.doc.words(last)) - 1)
        self._refresh_selection()
        self.selectionChanged.emit(True)

    def selected_text(self):
        out, prev = [], None
        for p, words in self._iter_selected() or []:
            for w in words:
                k = (p, w[5], w[6])
                if prev is not None:
                    out.append(" " if k == prev else "\n")
                out.append(w[4])
                prev = k
        return "".join(out)

    def copy_selection(self):
        t = self.selected_text()
        if t:
            QApplication.clipboard().setText(t)
        return bool(t)

    # ------------------------------------------------------------ 키보드 / 메뉴
    def keyPressEvent(self, e):
        if e.matches(QKeySequence.Copy):
            self.copy_selection()
            return
        if e.matches(QKeySequence.SelectAll):
            self.select_all()
            return
        if e.key() == Qt.Key_Home and not e.modifiers():
            self.go_to_page(0)
            return
        if e.key() == Qt.Key_End and not e.modifiers():
            self.go_to_page(len(self.items) - 1)
            return
        if self._poly is not None:
            if e.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.finish_poly()
                return
            if e.key() == Qt.Key_Backspace:
                if len(self._poly["points"]) > 1:
                    self._poly["points"].pop()
                    self._poly_preview()
                else:
                    self.cancel_poly()
                return
            if e.key() == Qt.Key_Escape:
                self.cancel_poly()
                return
        if e.key() == Qt.Key_Delete and self.sel_annot:
            self.delete_selected_annot()
            return
        if e.key() == Qt.Key_Escape:
            if self._draw is not None:
                it = self.items[self._draw["page"]]
                it.preview = None
                it.update()
                self._draw = None
            elif self.mode not in ("select", "hand"):
                self.toolFinished.emit()
            self.select_annot(None)
            self.clear_selection()
            return
        super().keyPressEvent(e)

    def contextMenuEvent(self, e):
        if self.items:
            page, x, y, inside = self._hit(e.pos())
            k = A.hit_index(self.doc.annots_for(page), x, y, self._px()) if inside else None
            if k is not None:
                self.select_annot((page, k))
                a = self.doc.annots_for(page)[k]
                m = QMenu(self)
                if a["type"] in ("note", "text"):
                    m.addAction("내용 고치기…", lambda: self.edit_annot_text(page, k))
                if a["type"] == "textedit":
                    m.addAction("다시 고치기", lambda: self.te_open(page, [k], a))
                m.addAction("색 바꾸기…", self._pick_color_for_selected)
                m.addSeparator()
                m.addAction("원래 글자로 되돌리기" if a["type"] == "textedit" else "삭제",
                            self.delete_selected_annot)
                m.exec(e.globalPos())
                return
        m = QMenu(self)
        a = m.addAction("복사", self.copy_selection)
        a.setEnabled(self.has_selection())
        m.addAction("모두 선택", self.select_all)
        m.addSeparator()
        m.addAction("폭 맞춤", lambda: self.set_fit("width"))
        m.addAction("쪽 맞춤", lambda: self.set_fit("page"))
        m.addSeparator()
        m.addAction("오른쪽으로 회전", lambda: self.rotate_view(90))
        m.addAction("왼쪽으로 회전", lambda: self.rotate_view(-90))
        m.exec(e.globalPos())

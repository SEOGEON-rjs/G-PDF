# -*- coding: utf-8 -*-
"""
페이지 패널 — 왼쪽 썸네일 목록과 '페이지 모아보기' 그리드가 같은 위젯을 쓴다.

- 여러 페이지 선택 (Ctrl/Shift, 빈 곳 드래그로 영역 선택)
- 드래그로 순서 변경 (선택한 여러 페이지를 한 번에)
- 탐색기에서 PDF/이미지 파일을 끌어다 놓으면 그 위치에 페이지 삽입
- 다른 탭의 페이지 패널로 끌어다 놓으면 그 문서로 페이지 복사
- 화면에 보이는 썸네일만 렌더, 한 번 만든 썸네일은 캐시(편집 후에도 재사용)
"""
from collections import OrderedDict

from PySide6.QtCore import QItemSelectionModel, QMimeData, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QApplication, QListView, QListWidget, QListWidgetItem

from engine import OPEN_EXTS, ext_of
from renderer import RenderRequest

MIME_PAGES = "application/x-gpdf-pages"
ACCENT = QColor("#d93a2b")

# 열린 문서 찾기용 (탭 사이 페이지 복사): id(doc) -> doc
OPEN_DOCS = {}


def _local_files(mime):
    if not mime.hasUrls():
        return []
    return [u.toLocalFile() for u in mime.urls()
            if u.isLocalFile() and ext_of(u.toLocalFile()) in OPEN_EXTS]


class PagePanel(QListWidget):
    pageActivated = Signal(int)                 # 클릭(썸네일) / 더블클릭(그리드)
    moveRequested = Signal(list, int)           # rows, 삽입 위치
    insertFilesRequested = Signal(list, int)    # 파일 경로들, 삽입 위치
    insertRefsRequested = Signal(object, list, int)   # 원본 문서, rows, 삽입 위치
    deleteRequested = Signal()
    contextRequested = Signal(QPoint)
    sizeChangeRequested = Signal(int)           # 그리드에서 Ctrl+휠
    copyRequested = Signal()
    pasteRequested = Signal()

    CACHE_MAX = 800

    def __init__(self, doc, renderer, grid=False, thumb_w=118, parent=None):
        super().__init__(parent)
        self.doc, self.renderer = doc, renderer
        self.grid = grid
        self.thumb_w = thumb_w
        self.owner = ("pages", id(self))
        self.view_rot = 0
        self._cache = OrderedDict()            # (ref_key, view_rot, w, dpr) -> QPixmap
        self._ph_cache = {}                    # (w, h) -> 빈 썸네일 QIcon
        self._asked = set()
        self._press_pos = None
        self._press_row = None
        self._deferred_select = None
        self._drop_at = None

        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setUniformItemSizes(False)       # True 로 두면 Qt가 크기를 잘못 캐시해 썸네일이 잘림
        self.setDragEnabled(False)            # 드래그는 직접 처리 (순서 변경 의미로)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(24)
        if grid:
            self.setFlow(QListView.LeftToRight)
            self.setWrapping(True)
            self.setSpacing(12)
            self.setObjectName("PageGrid")
        else:
            self.setFlow(QListView.TopToBottom)
            self.setWrapping(False)
            self.setSpacing(5)
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.setObjectName("PageThumbs")
        self._apply_icon_size()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._request_visible)
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(40)
        self._scroll_timer.timeout.connect(self._drag_autoscroll)
        self._scroll_dir = 0

        self.verticalScrollBar().valueChanged.connect(lambda *_: self._timer.start())
        self.itemClicked.connect(self._clicked)
        self.itemDoubleClicked.connect(lambda it: self.pageActivated.emit(self.row(it)))
        renderer.done.connect(self._on_rendered)
        self.rebuild()

    # ------------------------------------------------------------ 크기 / 채우기
    def _box_h(self):
        return int(self.thumb_w * 1.414)

    def _apply_icon_size(self):
        self.setIconSize(QSize(self.thumb_w, self._box_h()))
        if self.grid:
            self.setGridSize(QSize(self.thumb_w + 28, self._box_h() + 40))

    def set_thumb_width(self, w):
        w = max(70, min(400, int(w)))
        if w == self.thumb_w:
            return
        # 크기를 바꿔도 보고 있던 페이지가 그대로 보이게: 화면 맨 위에 있던 페이지를 기억해 두고 다시 맞춤
        top_row = next((i for i in range(self.count())
                        if self.visualItemRect(self.item(i)).bottom() > 0), -1)
        self.thumb_w = w
        self._apply_icon_size()
        self.rebuild(keep_selection=True)
        if 0 <= top_row < self.count():
            self.scrollToItem(self.item(top_row), QAbstractItemView.PositionAtTop)

    def _fit(self, i):
        """페이지 비율에 맞춘 썸네일 크기 (상자 안에 들어가게)"""
        w, h = self.doc.page_size(i)
        if self.view_rot in (90, 270):
            w, h = h, w
        bw, bh = self.thumb_w, self._box_h()
        s = min(bw / w, bh / h)
        return max(1, int(w * s)), max(1, int(h * s)), s

    def _ckey(self, i):
        return (self.doc.ref_key(i), self.view_rot, self.thumb_w, self.devicePixelRatioF())

    def _placeholder(self, i):
        """아직 렌더 안 된 썸네일 자리 — 같은 크기끼리 하나를 같이 씀"""
        w, h, _ = self._fit(i)
        ic = self._ph_cache.get((w, h))
        if ic is None:
            pm = QPixmap(w, h)
            pm.fill(QColor("#ffffff"))
            self._frame(pm)
            ic = self._ph_cache[(w, h)] = QIcon(pm)
        return ic

    @staticmethod
    def _frame(pm):
        p = QPainter(pm)
        p.setPen(QColor(0, 0, 0, 60))
        dpr = pm.devicePixelRatio()
        p.drawRect(0, 0, int(pm.width() / dpr) - 1, int(pm.height() / dpr) - 1)
        p.end()

    def rebuild(self, keep_selection=False, select_rows=None):
        """문서가 바뀐 뒤(편집) 다시 채움. 캐시된 썸네일은 그대로 다시 씀"""
        self.renderer.cancel(self.owner)
        self._asked.clear()
        sel = select_rows if select_rows is not None else (self.selected_rows() if keep_selection else [])
        sb = self.verticalScrollBar().value()
        self.setUpdatesEnabled(False)
        self.blockSignals(True)
        self.clear()
        font = QFont(self.font())
        for i in range(self.doc.page_count):
            pm = self._cache.get(self._ckey(i))
            it = QListWidgetItem(QIcon(pm) if pm is not None else self._placeholder(i), str(i + 1))
            it.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            it.setFont(font)
            self.addItem(it)
        for r in sel:
            if 0 <= r < self.count():
                self.item(r).setSelected(True)
        if sel:
            self.setCurrentRow(sel[0], QItemSelectionModel.NoUpdate)
        self.blockSignals(False)
        self.setUpdatesEnabled(True)
        self.verticalScrollBar().setValue(sb)
        if sel and select_rows is not None:
            self.scrollToItem(self.item(sel[0]), QAbstractItemView.EnsureVisible)
        self._timer.start()

    def set_view_rotation(self, rot):
        if rot != self.view_rot:
            self.view_rot = rot
            self.rebuild(keep_selection=True)

    # ------------------------------------------------------------ 썸네일 렌더
    def showEvent(self, e):
        super().showEvent(e)
        self._timer.start()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._timer.start()

    def _visible_range(self):
        if self.count() == 0:
            return 0, -1
        vp = self.viewport().rect()
        top = self.indexAt(vp.topLeft() + QPoint(4, 4))
        bot = self.indexAt(vp.bottomRight() - QPoint(4, 4))
        a = top.row() if top.isValid() else -1
        b = bot.row() if bot.isValid() else -1
        if a < 0 or b < 0:   # 모서리가 빈 곳이면 화면 안 항목을 직접 찾음
            rows = [r for r in range(max(0, a), self.count())
                    if self.visualItemRect(self.item(r)).intersects(vp)] if a >= 0 else \
                [r for r in range(self.count()) if self.visualItemRect(self.item(r)).intersects(vp)]
            if not rows:
                return 0, -1
            a, b = rows[0], rows[-1]
        return a, b

    def _request_visible(self):
        if self.count() == 0 or self.doc.closed or not self.isVisible():
            return
        a, b = self._visible_range()
        if b < a:
            return
        dpr = self.devicePixelRatioF()
        span = b - a + 1
        rows = list(range(a, b + 1)) + list(range(b + 1, min(self.count(), b + 1 + span))) \
            + list(range(max(0, a - span), a))
        for n, i in enumerate(rows):
            key = self._ckey(i)
            if key in self._cache:
                self._cache.move_to_end(key)
                continue
            if key in self._asked:
                continue
            w, h, s = self._fit(i)
            self._asked.add(key)
            self.renderer.submit(RenderRequest(self.owner, "thumb", i, self.doc, s * dpr,
                                               self.view_rot, prio=10 + n, tag=key))

    def _on_rendered(self, req):
        if req.owner != self.owner or req.ver != self.doc.version or req.page >= self.count():
            return
        key = req.tag
        self._asked.discard(key)
        if key != self._ckey(req.page):
            return
        pm = QPixmap.fromImage(req.image)
        pm.setDevicePixelRatio(key[3])
        self._frame(pm)
        self._cache[key] = pm
        while len(self._cache) > self.CACHE_MAX:
            self._cache.popitem(last=False)
        self.item(req.page).setIcon(QIcon(pm))

    # ------------------------------------------------------------ 선택
    def selected_rows(self):
        return sorted(self.row(it) for it in self.selectedItems())

    def set_current(self, i):
        """보기 화면의 현재 페이지를 따라감 (여러 개 선택 중이면 선택은 건드리지 않음)"""
        if not (0 <= i < self.count()):
            return
        if len(self.selectedItems()) > 1:
            return
        self.blockSignals(True)
        self.setCurrentRow(i)
        self.blockSignals(False)
        self.scrollToItem(self.item(i), QAbstractItemView.EnsureVisible)

    def _clicked(self, it):
        if not self.grid and not (QApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier)):
            self.pageActivated.emit(self.row(it))

    # ------------------------------------------------------------ 마우스 (드래그 시작)
    def mousePressEvent(self, e):
        self._press_pos = None
        self._deferred_select = None
        if e.button() == Qt.LeftButton:
            it = self.itemAt(e.position().toPoint())
            if it is not None:
                self._press_pos = e.position().toPoint()
                self._press_row = self.row(it)
                if it.isSelected() and not (e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)) \
                        and len(self.selectedItems()) > 1:
                    # 여러 개 선택된 상태에서 그 중 하나를 누르면, 드래그일 수 있으니 선택 변경을 미룸
                    self._deferred_select = self._press_row
                    e.accept()
                    return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._press_pos is not None and (e.buttons() & Qt.LeftButton):
            if (e.position().toPoint() - self._press_pos).manhattanLength() >= QApplication.startDragDistance():
                self._press_pos = None
                self._deferred_select = None
                self._start_drag()
                return
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._deferred_select is not None:
            row = self._deferred_select
            self._deferred_select = None
            self.clearSelection()
            self.setCurrentRow(row)
            self.itemClicked.emit(self.item(row))
        self._press_pos = None
        super().mouseReleaseEvent(e)

    def _start_drag(self):
        rows = self.selected_rows()
        if self._press_row is not None and self._press_row not in rows:
            rows = [self._press_row]
            self.clearSelection()
            self.item(self._press_row).setSelected(True)
        if not rows:
            return
        OPEN_DOCS[id(self.doc)] = self.doc
        mime = QMimeData()
        mime.setData(MIME_PAGES, f"{id(self.doc)}:{','.join(map(str, rows))}".encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self._drag_pixmap(rows))
        drag.setHotSpot(QPoint(20, 20))
        drag.exec(Qt.MoveAction | Qt.CopyAction, Qt.MoveAction)
        self._clear_drop()

    def _drag_pixmap(self, rows):
        icon = self.item(rows[0]).icon()
        base = icon.pixmap(QSize(70, 99))
        w, h = base.width() / base.devicePixelRatio(), base.height() / base.devicePixelRatio()
        pm = QPixmap(int(w + 16), int(h + 16))
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setOpacity(0.85)
        if len(rows) > 1:
            p.fillRect(QRect(8, 8, int(w), int(h)), QColor("#ffffff"))
            p.setPen(QColor(0, 0, 0, 80))
            p.drawRect(QRect(8, 8, int(w) - 1, int(h) - 1))
        p.drawPixmap(QRect(0, 0, int(w), int(h)), base)
        if len(rows) > 1:
            p.setOpacity(1.0)
            p.setBrush(ACCENT)
            p.setPen(Qt.NoPen)
            p.drawEllipse(QRect(int(w) - 12, int(h) - 12, 26, 26))
            p.setPen(Qt.white)
            f = QFont(self.font())
            f.setBold(True)
            p.setFont(f)
            p.drawText(QRect(int(w) - 12, int(h) - 12, 26, 26), Qt.AlignCenter, str(len(rows)))
        p.end()
        return pm

    # ------------------------------------------------------------ 드롭
    def _drop_target(self, pos):
        n = self.count()
        if n == 0:
            return 0
        idx = self.indexAt(pos)
        if idx.isValid():
            r = self.visualRect(idx)
            after = pos.x() > r.center().x() if self.grid else pos.y() > r.center().y()
            return idx.row() + (1 if after else 0)
        # 빈 곳: 가장 가까운 항목 기준
        a, b = self._visible_range()
        best, bestd = n, None
        for i in range(max(0, a), (b + 1) if b >= a else n):
            r = self.visualRect(self.model().index(i, 0))
            d = (r.center() - pos).manhattanLength()
            if bestd is None or d < bestd:
                best, bestd = i, d
        if bestd is None:
            return n
        r = self.visualRect(self.model().index(best, 0))
        after = pos.x() > r.center().x() if self.grid else pos.y() > r.center().y()
        if self.grid and pos.y() > r.bottom():
            after = True
        return best + (1 if after else 0)

    def _accepts(self, mime):
        return mime.hasFormat(MIME_PAGES) or bool(_local_files(mime))

    def dragEnterEvent(self, e):
        if self._accepts(e.mimeData()):
            e.setDropAction(self._action_for(e.mimeData()))
            e.accept()
        else:
            e.ignore()

    def _action_for(self, mime):
        if mime.hasFormat(MIME_PAGES):
            src_id = int(bytes(mime.data(MIME_PAGES)).decode().split(":")[0])
            return Qt.MoveAction if src_id == id(self.doc) else Qt.CopyAction
        return Qt.CopyAction

    def dragMoveEvent(self, e):
        if not self._accepts(e.mimeData()):
            e.ignore()
            return
        pos = e.position().toPoint()
        self._drop_at = self._drop_target(pos)
        h = self.viewport().height()
        self._scroll_dir = -1 if pos.y() < 30 else (1 if pos.y() > h - 30 else 0)
        if self._scroll_dir and not self._scroll_timer.isActive():
            self._scroll_timer.start()
        self.viewport().update()
        e.setDropAction(self._action_for(e.mimeData()))
        e.accept()

    def _drag_autoscroll(self):
        if not self._scroll_dir:
            self._scroll_timer.stop()
            return
        sb = self.verticalScrollBar()
        sb.setValue(sb.value() + self._scroll_dir * 18)

    def dragLeaveEvent(self, e):
        self._clear_drop()
        super().dragLeaveEvent(e)

    def _clear_drop(self):
        self._drop_at = None
        self._scroll_dir = 0
        self._scroll_timer.stop()
        self.viewport().update()

    def dropEvent(self, e):
        mime = e.mimeData()
        target = self._drop_target(e.position().toPoint())
        self._clear_drop()
        if mime.hasFormat(MIME_PAGES):
            sid, rows = bytes(mime.data(MIME_PAGES)).decode().split(":")
            rows = [int(x) for x in rows.split(",") if x]
            src = OPEN_DOCS.get(int(sid))
            if src is self.doc:
                e.setDropAction(Qt.MoveAction)
                e.accept()
                QTimer.singleShot(0, lambda: self.moveRequested.emit(rows, target))
            elif src is not None and not src.closed:
                e.setDropAction(Qt.CopyAction)
                e.accept()
                QTimer.singleShot(0, lambda: self.insertRefsRequested.emit(src, rows, target))
            else:
                e.ignore()
            return
        files = _local_files(mime)
        if files:
            e.setDropAction(Qt.CopyAction)
            e.accept()
            QTimer.singleShot(0, lambda: self.insertFilesRequested.emit(files, target))
            return
        e.ignore()

    def paintEvent(self, e):
        super().paintEvent(e)
        if self._drop_at is None or self.count() == 0:
            return
        n = self.count()
        p = QPainter(self.viewport())
        p.setPen(QPen(ACCENT, 3))
        if self._drop_at < n:
            r = self.visualRect(self.model().index(self._drop_at, 0))
            before = True
        else:
            r = self.visualRect(self.model().index(n - 1, 0))
            before = False
        if self.grid:
            x = r.left() - 6 if before else r.right() + 6
            p.drawLine(x, r.top() + 4, x, r.bottom() - 4)
        else:
            y = r.top() - 3 if before else r.bottom() + 3
            p.drawLine(r.left() + 8, y, r.right() - 8, y)
        p.end()

    # ------------------------------------------------------------ 키보드 / 메뉴 / 휠
    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Delete:
            self.deleteRequested.emit()
            return
        if e.matches(QKeySequence.Copy):
            self.copyRequested.emit()
            return
        if e.matches(QKeySequence.Paste):
            self.pasteRequested.emit()
            return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentRow() >= 0:
            self.pageActivated.emit(self.currentRow())
            return
        super().keyPressEvent(e)

    def contextMenuEvent(self, e):
        it = self.itemAt(e.pos())
        if it is not None and not it.isSelected():
            self.clearSelection()
            it.setSelected(True)
            self.setCurrentItem(it)
        self.contextRequested.emit(e.globalPos())

    def wheelEvent(self, e):
        if self.grid and e.modifiers() & Qt.ControlModifier:
            steps = e.angleDelta().y() / 120.0
            if steps:
                self.sizeChangeRequested.emit(int(self.thumb_w * (1.12 ** steps)))
            e.accept()
            return
        super().wheelEvent(e)

    def shutdown(self):
        self.renderer.cancel(self.owner)
        try:
            self.renderer.done.disconnect(self._on_rendered)
        except (RuntimeError, TypeError):
            pass
        OPEN_DOCS.pop(id(self.doc), None)

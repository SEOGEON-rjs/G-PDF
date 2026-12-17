# -*- coding: utf-8 -*-
"""왼쪽 패널: 목차 / 검색 (썸네일은 pages.py)"""
from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QToolButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget, QCheckBox)

import icons


# ================================================================ 레이어 (OCG)
class LayerPanel(QTreeWidget):
    """도면 PDF의 레이어 켜기/끄기 (보기만 바뀌고 파일에는 저장되지 않음)"""
    changed = Signal()

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setObjectName("TocTree")
        self.doc = doc
        self._busy = False
        self.itemChanged.connect(self._toggled)
        self.reload()

    def reload(self):
        self._busy = True
        self.clear()
        self.cfgs = self.doc.layers()
        stack = [(-1, self.invisibleRootItem())]
        for c in self.cfgs:
            while stack and stack[-1][0] >= c["depth"]:
                stack.pop()
            parent = stack[-1][1] if stack else self.invisibleRootItem()
            it = QTreeWidgetItem(parent, [c["text"] or "(이름 없음)"])
            if c["type"] in ("checkbox", "radiobox"):
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Checked if c["on"] else Qt.Unchecked)
                if c.get("locked"):
                    it.setFlags(it.flags() & ~Qt.ItemIsEnabled)
            else:
                f = it.font(0)
                f.setBold(True)
                it.setFont(0, f)
            it.setData(0, Qt.UserRole, c["number"])
            stack.append((c["depth"], it))
        self.expandAll()
        self._busy = False

    def _toggled(self, it, col):
        if self._busy:
            return
        n = it.data(0, Qt.UserRole)
        if n is None or not (it.flags() & Qt.ItemIsUserCheckable):
            return
        self.doc.set_layer(n, it.checkState(0) == Qt.Checked)
        # 목록 다시 채우기(라디오 묶음이면 다른 레이어도 바뀜)는 이 신호가 끝난 뒤에 — 바뀌는 중인 항목을 지우면 멈춤
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._after_toggle)

    def _after_toggle(self):
        self.reload()
        self.changed.emit()

    def set_all(self, on):
        for c in self.doc.layers():
            if c["type"] == "checkbox" and not c.get("locked"):
                self.doc.set_layer(c["number"], on)
        self.reload()
        self.changed.emit()

    def contextMenuEvent(self, e):
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        m.addAction("모두 켜기", lambda: self.set_all(True))
        m.addAction("모두 끄기", lambda: self.set_all(False))
        m.exec(e.globalPos())

    @property
    def empty(self):
        return not self.cfgs


# ================================================================ 검색 작업 스레드
class _SearchThread(QThread):
    """화면이 멈추지 않도록 검색은 작업 스레드에서. 시작 시점의 페이지 목록 사본으로 찾는다"""
    found = Signal(int, object)
    progress = Signal(int, int)

    def __init__(self, doc, refs, query, max_hits):
        super().__init__()
        self.doc, self.refs, self.query, self.max_hits = doc, refs, query, max_hits
        self.stop = False

    def run(self):
        n, count = len(self.refs), 0
        for i, ref in enumerate(self.refs):
            if self.stop or self.doc.closed:
                return
            try:
                hits = self.doc.search_ref(ref, self.query)
            except Exception:
                hits = []
            if hits:
                count += len(hits)
                self.found.emit(i, hits)
                if count >= self.max_hits:
                    return
            if i % 10 == 9:
                self.progress.emit(i + 1, n)


# ================================================================ 목차
class TocPanel(QTreeWidget):
    entryClicked = Signal(int, object)     # page, y(text 공간) 또는 None

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setObjectName("TocTree")
        self.doc = doc
        self.itemClicked.connect(self._clicked)
        self.reload()

    def reload(self):
        """페이지 순서가 바뀌면 목차의 페이지 번호도 다시 계산"""
        self.clear()
        self.toc = self.doc.toc()
        stack = [(0, self.invisibleRootItem())]
        for lvl, title, page, y in self.toc:
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            parent_item = stack[-1][1] if stack else self.invisibleRootItem()
            it = QTreeWidgetItem(parent_item, [title])
            it.setToolTip(0, f"{title}  (p.{page + 1})")
            it.setData(0, Qt.UserRole, (page, y))
            stack.append((lvl, it))
        if self.toc:
            self.expandToDepth(0)

    def _clicked(self, it, col):
        page, y = it.data(0, Qt.UserRole)
        self.entryClicked.emit(page, y)

    @property
    def empty(self):
        return not self.toc


# ================================================================ 레이어 (OCG)
class LayerPanel(QTreeWidget):
    """도면 PDF의 레이어 켜기/끄기 (보기만 바뀌고 파일에는 저장되지 않음)"""
    changed = Signal()

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setObjectName("TocTree")
        self.doc = doc
        self._busy = False
        self.itemChanged.connect(self._toggled)
        self.reload()

    def reload(self):
        self._busy = True
        self.clear()
        self.cfgs = self.doc.layers()
        stack = [(-1, self.invisibleRootItem())]
        for c in self.cfgs:
            while stack and stack[-1][0] >= c["depth"]:
                stack.pop()
            parent = stack[-1][1] if stack else self.invisibleRootItem()
            it = QTreeWidgetItem(parent, [c["text"] or "(이름 없음)"])
            if c["type"] in ("checkbox", "radiobox"):
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Checked if c["on"] else Qt.Unchecked)
                if c.get("locked"):
                    it.setFlags(it.flags() & ~Qt.ItemIsEnabled)
            else:
                f = it.font(0)
                f.setBold(True)
                it.setFont(0, f)
            it.setData(0, Qt.UserRole, c["number"])
            stack.append((c["depth"], it))
        self.expandAll()
        self._busy = False

    def _toggled(self, it, col):
        if self._busy:
            return
        n = it.data(0, Qt.UserRole)
        if n is None or not (it.flags() & Qt.ItemIsUserCheckable):
            return
        self.doc.set_layer(n, it.checkState(0) == Qt.Checked)
        # 목록 다시 채우기(라디오 묶음이면 다른 레이어도 바뀜)는 이 신호가 끝난 뒤에 — 바뀌는 중인 항목을 지우면 멈춤
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._after_toggle)

    def _after_toggle(self):
        self.reload()
        self.changed.emit()

    def set_all(self, on):
        for c in self.doc.layers():
            if c["type"] == "checkbox" and not c.get("locked"):
                self.doc.set_layer(c["number"], on)
        self.reload()
        self.changed.emit()

    def contextMenuEvent(self, e):
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        m.addAction("모두 켜기", lambda: self.set_all(True))
        m.addAction("모두 끄기", lambda: self.set_all(False))
        m.exec(e.globalPos())

    @property
    def empty(self):
        return not self.cfgs


# ================================================================ 검색
class SearchPanel(QWidget):
    hitsChanged = Signal(object, object)    # {page:[rects]}, (page, rect) 또는 None
    gotoHit = Signal(int, object)           # page, rect
    MAX_HITS = 5000

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.query = ""
        self.results = []        # [(page, rect, context)]
        self.cur = -1
        self._thread = None
        self._old = []

        self.edit = QLineEdit()
        self.edit.setPlaceholderText("문서에서 찾기")
        self.edit.setClearButtonEnabled(True)
        self.edit.returnPressed.connect(self._enter)
        b_prev = QToolButton(); b_prev.setIcon(icons.icon("prev")); b_prev.setToolTip("이전 결과 (Shift+F3)")
        b_next = QToolButton(); b_next.setIcon(icons.icon("next")); b_next.setToolTip("다음 결과 (F3)")
        b_prev.clicked.connect(self.prev_hit)
        b_next.clicked.connect(self.next_hit)
        self.status = QLabel(" ")
        self.status.setObjectName("Muted")
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setObjectName("SearchList")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.currentRowChanged.connect(self._row_changed)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.edit, 1)
        row.addWidget(b_prev)
        row.addWidget(b_next)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addLayout(row)
        lay.addWidget(self.status)
        lay.addWidget(self.list, 1)

    def focus(self, text=None):
        if text:
            self.edit.setText(text)
        self.edit.setFocus()
        self.edit.selectAll()

    def _enter(self):
        q = self.edit.text().strip()
        if q and q == self.query and self.results:
            self.next_hit()
        else:
            self.start(q)

    def start(self, q):
        self._stop_thread()
        self.query = q
        self.results, self.cur = [], -1
        self.list.clear()
        self.hitsChanged.emit({}, None)
        if not q:
            self.status.setText(" ")
            return
        self.status.setText("찾는 중…")
        t = _SearchThread(self.doc, list(self.doc.refs), q, self.MAX_HITS)
        t.found.connect(self._found)
        t.progress.connect(self._progress)
        t.finished.connect(lambda t=t: self._done(t))
        self._thread = t
        t.start()

    def _stop_thread(self):
        t = getattr(self, "_thread", None)
        if t is not None:
            t.stop = True
            try:
                t.found.disconnect(self._found)
                t.progress.disconnect(self._progress)
            except (RuntimeError, TypeError):
                pass
            self._old.append(t)                       # 끝날 때까지 참조 유지
            t.finished.connect(lambda t=t: self._old.remove(t) if t in self._old else None)
        self._thread = None

    def _found(self, page, hits):
        """작업 스레드가 페이지 하나에서 찾은 결과"""
        if len(self.results) >= self.MAX_HITS:
            return
        self.list.setUpdatesEnabled(False)
        for r, ctx in hits:
            self.results.append((page, r, ctx))
            it = QListWidgetItem(f"p.{page + 1}   {ctx}")
            it.setToolTip(ctx)
            self.list.addItem(it)
        self.list.setUpdatesEnabled(True)
        if self.cur < 0 and self.results:
            self.cur = 0
            self.list.blockSignals(True)
            self.list.setCurrentRow(0)
            self.list.blockSignals(False)
            self._emit_current(goto=True)

    def _progress(self, done, total):
        self.status.setText(f"찾는 중… {done}/{total}쪽, {len(self.results)}건")

    def _done(self, t):
        if t is not getattr(self, "_thread", None):
            return
        self._thread = None
        self._emit_current(goto=False)
        if self.results:
            more = " (최대 개수 도달)" if len(self.results) >= self.MAX_HITS else ""
            self.status.setText(f"{len(self.results)}건{more}")
        else:
            self.status.setText("결과 없음")

    def _hits_dict(self):
        d = {}
        for p, r, _ in self.results:
            d.setdefault(p, []).append(r)
        return d

    def _emit_current(self, goto):
        cur = None
        if 0 <= self.cur < len(self.results):
            p, r, _ = self.results[self.cur]
            cur = (p, r)
        self.hitsChanged.emit(self._hits_dict(), cur)
        if goto and cur:
            self.gotoHit.emit(cur[0], cur[1])

    def _row_changed(self, row):
        if 0 <= row < len(self.results):
            self.cur = row
            self._emit_current(goto=True)

    def next_hit(self):
        if self.results:
            self.list.setCurrentRow((self.cur + 1) % len(self.results))

    def prev_hit(self):
        if self.results:
            self.list.setCurrentRow((self.cur - 1) % len(self.results))

    def reset(self):
        """문서가 편집되면 이전 검색 결과는 무효"""
        if self.query:
            self.start(self.query)

    def shutdown(self):
        self._stop_thread()

# -*- coding: utf-8 -*-
"""도구 대화상자: PDF 병합 / 페이지 추출·분할 / PDF→이미지 / 이미지→PDF / OCR 등"""
import datetime
import os

from PySide6.QtCore import QSettings, Qt, QThread, Signal
from PySide6.QtGui import QImageReader
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QGridLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QRadioButton, QSlider, QSpinBox,
                               QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import engine as E
import compare
import ocr
import procpool
from app_info import APP_ID, ORG_NAME
from ui_common import flatten, run_tasks


def _settings():
    return QSettings(ORG_NAME, APP_ID)


def _human_size(n):
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    return f"{max(1, n // 1024)} KB"


def _confirm_overwrite(parent, path):
    if os.path.exists(path):
        r = QMessageBox.question(parent, "덮어쓰기", f"이미 있는 파일입니다. 덮어쓸까요?\n{path}")
        return r == QMessageBox.Yes
    return True


# ====================================================================== 경로 입력 줄
class PathRow(QWidget):
    """mode: 'pdf'(저장할 PDF 파일) | 'open_pdf'(열 PDF 파일) | 'folder'"""
    changed = Signal()

    def __init__(self, mode, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.edit = QLineEdit()
        self.edit.textChanged.connect(self.changed)
        b = QPushButton("찾아보기…")
        b.clicked.connect(self._browse)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.edit, 1)
        lay.addWidget(b)

    def _browse(self):
        cur = self.edit.text().strip()
        if self.mode == "folder":
            p = QFileDialog.getExistingDirectory(self, "저장할 폴더", cur or "")
        elif self.mode == "open_pdf":
            p, _ = QFileDialog.getOpenFileName(self, "PDF 파일", os.path.dirname(cur) if cur else "",
                                               "PDF 파일 (*.pdf)")
        else:
            p, _ = QFileDialog.getSaveFileName(self, "저장할 파일", cur or "", "PDF 파일 (*.pdf)")
            if p and not p.lower().endswith(".pdf"):
                p += ".pdf"
        if p:
            self.edit.setText(os.path.normpath(p))

    def path(self):
        return os.path.normpath(self.edit.text().strip()) if self.edit.text().strip() else ""

    def set_path(self, p):
        self.edit.setText(os.path.normpath(p) if p else "")


# ====================================================================== 파일 목록 (드래그로 순서)
class _FileTree(QTreeWidget):
    filesDropped = Signal(list, int)

    def __init__(self, exts):
        super().__init__()
        self.exts = exts
        self.setObjectName("FileList")
        self.setHeaderLabels(["파일 이름", "정보", "크기", "위치"])
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setDropIndicatorShown(True)
        h = self.header()
        h.setStretchLastSection(True)
        h.setSectionResizeMode(0, QHeaderView.Interactive)
        self.setColumnWidth(0, 230)
        self.setColumnWidth(1, 90)
        self.setColumnWidth(2, 70)

    def _urls(self, e):
        md = e.mimeData()
        if not md.hasUrls():
            return []
        out = []
        for u in md.urls():
            if not u.isLocalFile():
                continue
            p = u.toLocalFile()
            if os.path.isdir(p) or E.ext_of(p) in self.exts:
                out.append(p)
        return out

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.setDropAction(Qt.CopyAction)
            e.accept() if self._urls(e) else e.ignore()
            return
        super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.setDropAction(Qt.CopyAction)
            e.accept()
            return
        super().dragMoveEvent(e)

    def dropEvent(self, e):
        if e.mimeData().hasUrls():
            paths = self._urls(e)
            it = self.itemAt(e.position().toPoint())
            at = self.indexOfTopLevelItem(it) if it is not None else self.topLevelItemCount()
            e.setDropAction(Qt.CopyAction)
            e.accept()
            self.filesDropped.emit(paths, at)
            return
        super().dropEvent(e)


class FileList(QWidget):
    changed = Signal()

    def __init__(self, exts, parent=None):
        super().__init__(parent)
        self.exts = set(exts)
        self.passwords = {}
        self.tree = _FileTree(self.exts)
        self.tree.filesDropped.connect(self.add_paths)
        self.tree.model().rowsMoved.connect(lambda *a: self.changed.emit())
        self.tree.model().rowsInserted.connect(lambda *a: self.changed.emit())
        self.tree.model().rowsRemoved.connect(lambda *a: self.changed.emit())
        self.count_label = QLabel()
        self.count_label.setObjectName("Muted")

        def btn(text, fn):
            b = QPushButton(text)
            b.clicked.connect(fn)
            return b

        side = QVBoxLayout()
        side.addWidget(btn("파일 추가…", self._add_files))
        side.addWidget(btn("폴더 추가…", self._add_folder))
        side.addSpacing(10)
        side.addWidget(btn("▲ 위로", lambda: self._move(-1)))
        side.addWidget(btn("▼ 아래로", lambda: self._move(1)))
        side.addWidget(btn("이름순 정렬", self._sort))
        side.addSpacing(10)
        side.addWidget(btn("선택 삭제", self._remove))
        side.addWidget(btn("모두 지우기", self._clear))
        side.addStretch(1)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.addWidget(self.tree, 0, 0)
        grid.addLayout(side, 0, 1)
        grid.addWidget(self.count_label, 1, 0, 1, 2)
        self.changed.connect(self._update_count)
        self._update_count()

    def _filter(self):
        exts = " ".join("*" + e for e in sorted(self.exts))
        return f"지원 파일 ({exts});;모든 파일 (*.*)"

    def _add_files(self):
        start = _settings().value("last_dir", "")
        paths, _ = QFileDialog.getOpenFileNames(self, "파일 추가", start, self._filter())
        if paths:
            _settings().setValue("last_dir", os.path.dirname(paths[0]))
            self.add_paths(paths)

    def _add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "폴더 추가", _settings().value("last_dir", ""))
        if d:
            self.add_paths([d])

    def add_paths(self, paths, at=None):
        files = []
        for p in paths:
            if os.path.isdir(p):
                for f in sorted(os.listdir(p), key=str.lower):
                    fp = os.path.join(p, f)
                    if os.path.isfile(fp) and E.ext_of(fp) in self.exts:
                        files.append(fp)
            elif os.path.isfile(p) and E.ext_of(p) in self.exts:
                files.append(p)
        have = {os.path.normcase(x) for x in self.paths()}
        at = self.tree.topLevelItemCount() if at is None else at
        for p in files:
            p = os.path.normpath(os.path.abspath(p))
            if os.path.normcase(p) in have:
                continue
            info = self._info(p)
            if info is None:
                continue
            have.add(os.path.normcase(p))
            it = QTreeWidgetItem([os.path.basename(p), info, _human_size(os.path.getsize(p)),
                                  os.path.dirname(p)])
            it.setData(0, Qt.UserRole, p)
            it.setToolTip(0, p)
            it.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsDragEnabled)
            it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            it.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
            self.tree.insertTopLevelItem(at, it)
            at += 1
        self.changed.emit()

    def _info(self, p):
        if E.is_image_path(p):
            r = QImageReader(p)
            s = r.size()
            return f"{s.width()}×{s.height()}" if s.isValid() else "이미지"
        try:
            with E.LOCK:
                import pymupdf
                d = pymupdf.open(p)
                try:
                    if d.needs_pass:
                        pw, ok = QInputDialog.getText(self, "암호로 보호된 파일",
                                                      f"{os.path.basename(p)}\n\n암호를 입력하세요.",
                                                      QLineEdit.Password)
                        if not ok or not d.authenticate(pw):
                            if ok:
                                QMessageBox.warning(self, "암호", "암호가 올바르지 않아 목록에 넣지 않았습니다.")
                            return None
                        self.passwords[os.path.normcase(p)] = pw
                    return f"{d.page_count}쪽"
                finally:
                    d.close()
        except Exception:
            QMessageBox.warning(self, "파일 추가", f"열 수 없는 파일이라 건너뜁니다.\n{p}")
            return None

    def _move(self, d):
        t = self.tree
        rows = sorted(t.indexOfTopLevelItem(i) for i in t.selectedItems())
        if not rows:
            return
        if d < 0 and rows[0] == 0 or d > 0 and rows[-1] == t.topLevelItemCount() - 1:
            return
        items = [t.takeTopLevelItem(r - k) for k, r in enumerate(rows)]
        new_start = rows[0] + d
        for k, it in enumerate(items):
            t.insertTopLevelItem(new_start + k, it)
            it.setSelected(True)
        self.changed.emit()

    def _sort(self):
        t = self.tree
        items = [t.takeTopLevelItem(0) for _ in range(t.topLevelItemCount())]
        items.sort(key=lambda it: it.text(0).lower())
        for it in items:
            t.addTopLevelItem(it)
        self.changed.emit()

    def _remove(self):
        for it in self.tree.selectedItems():
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(it))
        self.changed.emit()

    def _clear(self):
        self.tree.clear()
        self.changed.emit()

    def paths(self):
        t = self.tree
        return [t.topLevelItem(i).data(0, Qt.UserRole) for i in range(t.topLevelItemCount())]

    def items_with_passwords(self):
        return [(p, self.passwords.get(os.path.normcase(p))) for p in self.paths()]

    def _update_count(self):
        n = self.tree.topLevelItemCount()
        self.count_label.setText(f"파일 {n}개 — 목록에서 끌어서 순서를 바꿀 수 있고, 탐색기에서 파일을 끌어다 놓아도 됩니다."
                                 if n else "탐색기에서 파일이나 폴더를 이 목록으로 끌어다 놓거나 [파일 추가]를 누르세요.")


# ====================================================================== 대상 페이지 선택
class PageTargetBox(QGroupBox):
    changed = Signal()

    def __init__(self, doc, sel_rows, title="대상 페이지", default="all", parent=None):
        super().__init__(title, parent)
        self.doc = doc
        n = doc.page_count
        self.sel_rows = sorted(sel_rows or [])
        self.r_all = QRadioButton(f"전체 페이지 ({n}쪽)")
        sel_txt = E.format_ranges(self.sel_rows) if self.sel_rows else "선택한 페이지 없음"
        self.r_sel = QRadioButton(f"선택한 페이지 ({len(self.sel_rows)}쪽: {sel_txt})")
        self.r_sel.setEnabled(bool(self.sel_rows))
        self.r_custom = QRadioButton("페이지 지정")
        self.custom = QLineEdit()
        self.custom.setPlaceholderText(f"예) 1-3, 5, 8-   (1 ~ {n})")
        self.custom.textEdited.connect(lambda *_: self.r_custom.setChecked(True))
        self.custom.textChanged.connect(self.changed)
        grp = QButtonGroup(self)
        for r in (self.r_all, self.r_sel, self.r_custom):
            grp.addButton(r)
            r.toggled.connect(self.changed)
        {"all": self.r_all, "sel": self.r_sel if self.sel_rows else self.r_all,
         "custom": self.r_custom}[default].setChecked(True)
        lay = QGridLayout(self)
        lay.addWidget(self.r_all, 0, 0, 1, 2)
        lay.addWidget(self.r_sel, 1, 0, 1, 2)
        lay.addWidget(self.r_custom, 2, 0)
        lay.addWidget(self.custom, 2, 1)
        lay.setColumnStretch(1, 1)

    def is_all(self):
        return self.r_all.isChecked()

    def rows(self):
        if self.r_all.isChecked():
            return list(range(self.doc.page_count))
        if self.r_sel.isChecked():
            return list(self.sel_rows)
        return E.parse_ranges(self.custom.text(), self.doc.page_count)


def _primary_button(text):
    b = QPushButton(text)
    b.setObjectName("Primary")
    b.setDefault(True)
    return b


def _button_row(ok, close_text="닫기", dlg=None):
    row = QHBoxLayout()
    row.addStretch(1)
    row.addWidget(ok)
    c = QPushButton(close_text)
    c.clicked.connect(dlg.reject)
    row.addWidget(c)
    return row


def _note(text):
    l = QLabel("※ " + text)
    l.setWordWrap(True)
    l.setStyleSheet("color:#b4471f;")
    return l


def _intro(text):
    l = QLabel(text)
    l.setWordWrap(True)
    l.setObjectName("Muted")
    return l


# ====================================================================== PDF 병합
class MergeDialog(QDialog):
    def __init__(self, parent, files=()):
        super().__init__(parent)
        self.setWindowTitle("PDF 병합")
        self.setMinimumSize(760, 520)
        self.outputs = []
        self.files = FileList(E.PDF_EXTS | E.IMAGE_EXTS | E.DOC_EXTS)
        self.files.changed.connect(self._suggest)
        self.chk_bm = QCheckBox("파일마다 책갈피(목차) 추가")
        self.out = PathRow("pdf")
        self.chk_open = QCheckBox("완료 후 열기")
        s = _settings()
        self.chk_bm.setChecked(s.value("merge/bookmarks", True, type=bool))
        self.chk_open.setChecked(s.value("merge/open", True, type=bool))
        self._auto_out = True
        self.out.edit.textEdited.connect(lambda *_: setattr(self, "_auto_out", False))

        opt = QGroupBox("저장")
        f = QFormLayout(opt)
        f.addRow("저장할 파일", self.out)
        f.addRow("", self.chk_bm)
        f.addRow("", self.chk_open)

        self.ok = _primary_button("병합")
        self.ok.clicked.connect(self._run)
        lay = QVBoxLayout(self)
        lay.addWidget(_intro("여러 PDF(이미지·XPS 등 포함)를 목록 순서대로 하나의 PDF로 합칩니다."))
        lay.addWidget(self.files, 1)
        lay.addWidget(opt)
        self.enc_note = _note("암호가 걸린 파일이 있습니다. 합친 PDF에는 암호가 없습니다.")
        self.enc_note.hide()
        lay.addWidget(self.enc_note)
        lay.addLayout(_button_row(self.ok, dlg=self))
        if files:
            self.files.add_paths(list(files))

    def _suggest(self):
        paths = self.files.paths()
        self.enc_note.setVisible(any(pw for _, pw in self.files.items_with_passwords()))
        if paths and (self._auto_out or not self.out.path()):
            first = paths[0]
            name = os.path.splitext(os.path.basename(first))[0]
            self.out.set_path(E.unique_path(os.path.join(os.path.dirname(first), f"{name}_병합.pdf")))
            self._auto_out = True

    def _run(self):
        items = self.files.items_with_passwords()
        if len(items) < 2:
            QMessageBox.information(self, "PDF 병합", "합칠 파일을 2개 이상 넣어 주세요.")
            return
        out = self.out.path()
        if not out:
            QMessageBox.information(self, "PDF 병합", "저장할 파일을 지정하세요.")
            return
        if not out.lower().endswith(".pdf"):
            out += ".pdf"
        if os.path.normcase(out) in {os.path.normcase(p) for p, _ in items}:
            QMessageBox.warning(self, "PDF 병합", "합칠 파일 중 하나와 저장 파일 이름이 같습니다. 다른 이름을 지정하세요.")
            return
        if not _confirm_overwrite(self, out):
            return
        bm = self.chk_bm.isChecked()
        ok, res = run_tasks(self, "PDF 병합", [(E.job_merge, (items, out, bm))], total=len(items) + 1)
        if ok:
            res = flatten(res)
            s = _settings()
            s.setValue("merge/bookmarks", bm)
            s.setValue("merge/open", self.chk_open.isChecked())
            self.outputs = res
            self.accept()

    @property
    def open_after(self):
        return self.chk_open.isChecked()


# ====================================================================== 페이지 추출 / 분할
class ExtractDialog(QDialog):
    def __init__(self, parent, doc, sel_rows, preset="extract"):
        super().__init__(parent)
        self.doc = doc
        self.outputs, self.delete_rows, self.mode = [], [], None
        self.setWindowTitle("페이지 추출·분할")
        self.setMinimumWidth(600)
        n = doc.page_count
        base = os.path.splitext(doc.name)[0]
        folder = os.path.dirname(doc.path)

        self.target = PageTargetBox(doc, sel_rows,
                                    default="all" if preset == "split" else ("sel" if sel_rows else "custom"))
        self.target.changed.connect(self._update)

        how = QGroupBox("저장 방식")
        self.m_one = QRadioButton("하나의 PDF로 저장")
        self.m_each = QRadioButton("페이지마다 각각 PDF로 저장")
        self.m_chunk = QRadioButton("일정한 쪽수씩 나누어 저장")
        self.chunk = QSpinBox()
        self.chunk.setRange(1, max(1, n))
        self.chunk.setValue(min(10, max(1, n)))
        self.chunk.setSuffix(" 쪽씩")
        self.chunk.valueChanged.connect(lambda *_: self.m_chunk.setChecked(True))
        grp = QButtonGroup(self)
        for r in (self.m_one, self.m_each, self.m_chunk):
            grp.addButton(r)
            r.toggled.connect(self._update)
        (self.m_each if preset == "split" else self.m_one).setChecked(True)
        g = QGridLayout(how)
        g.addWidget(self.m_one, 0, 0, 1, 2)
        g.addWidget(self.m_each, 1, 0, 1, 2)
        g.addWidget(self.m_chunk, 2, 0)
        g.addWidget(self.chunk, 2, 1, Qt.AlignLeft)
        g.setColumnStretch(1, 1)

        where = QGroupBox("저장 위치")
        self.out_file = PathRow("pdf")
        self.out_file.set_path(E.unique_path(os.path.join(folder, f"{base}_추출.pdf")))
        self.out_dir = PathRow("folder")
        self.out_dir.set_path(os.path.join(folder, f"{base}_분할"))
        self.pattern = QLineEdit()
        hint = _intro("{name} 원본 이름, {page} 시작 쪽, {last} 끝 쪽, {n} 순번")
        w1 = QWidget()
        f1 = QFormLayout(w1)
        f1.setContentsMargins(0, 0, 0, 0)
        f1.addRow("저장할 파일", self.out_file)
        w2 = QWidget()
        f2 = QFormLayout(w2)
        f2.setContentsMargins(0, 0, 0, 0)
        f2.addRow("저장할 폴더", self.out_dir)
        f2.addRow("파일 이름", self.pattern)
        f2.addRow("", hint)
        self.w_file, self.w_dir = w1, w2
        self.chk_delete = QCheckBox("저장한 뒤 현재 문서에서 이 페이지들을 삭제")
        self.chk_open = QCheckBox("완료 후 열기")
        self.chk_open.setChecked(_settings().value("extract/open", True, type=bool))
        v = QVBoxLayout(where)
        v.addWidget(w1)
        v.addWidget(w2)
        v.addWidget(self.chk_delete)
        v.addWidget(self.chk_open)

        self.ok = _primary_button("저장")
        self.ok.clicked.connect(self._run)
        lay = QVBoxLayout(self)
        lay.addWidget(self.target)
        lay.addWidget(how)
        lay.addWidget(where)
        if doc.primary is not None and doc.primary.password:
            lay.addWidget(_note("원본 PDF에는 암호가 걸려 있지만, 새로 저장하는 파일에는 암호가 없습니다."))
        lay.addLayout(_button_row(self.ok, dlg=self))
        self._last_mode = None
        self._update()

    def _update(self):
        if not hasattr(self, "chk_open"):      # 생성 도중 신호는 무시
            return
        one = self.m_one.isChecked()
        self.w_file.setVisible(one)
        self.w_dir.setVisible(not one)
        mode = "one" if one else ("each" if self.m_each.isChecked() else "chunk")
        if mode != self._last_mode:
            self.pattern.setText("{name}_{page}" if mode == "each" else "{name}_{page}-{last}")
            self._last_mode = mode
        self.chk_delete.setEnabled(not self.target.is_all())
        if self.target.is_all():
            self.chk_delete.setChecked(False)
        self.chk_open.setText("완료 후 새 탭으로 열기" if one else "완료 후 폴더 열기")
        self.adjustSize()

    def _run(self):
        try:
            rows = self.target.rows()
        except ValueError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            return
        doc = self.doc
        if self.m_one.isChecked():
            out = self.out_file.path()
            if not out:
                QMessageBox.information(self, self.windowTitle(), "저장할 파일을 지정하세요.")
                return
            if not out.lower().endswith(".pdf"):
                out += ".pdf"
            if os.path.normcase(out) == os.path.normcase(doc.path):
                QMessageBox.warning(self, self.windowTitle(), "지금 열린 파일과 같은 이름입니다. 다른 이름을 지정하세요.")
                return
            if not _confirm_overwrite(self, out):
                return

            tasks = [(E.job_split, (doc.plan(rows), [(list(range(len(rows))), out)]))]
            total = 1
            self.mode = "one"
        else:
            folder = self.out_dir.path()
            pattern = self.pattern.text().strip() or "{name}_{page}"
            if not folder:
                QMessageBox.information(self, self.windowTitle(), "저장할 폴더를 지정하세요.")
                return
            if self.m_each.isChecked():
                groups = [[r] for r in rows]
            else:
                k = self.chunk.value()
                groups = [rows[i:i + k] for i in range(0, len(rows), k)]
            try:
                pattern.format(name="a", page=1, last=1, n=1)
            except (KeyError, IndexError, ValueError):
                QMessageBox.warning(self, self.windowTitle(),
                                    "파일 이름 형식이 올바르지 않습니다. {name} {page} {last} {n} 만 쓸 수 있습니다.")
                return

            names = E.names_for_groups(doc.name, doc.page_count, groups, folder, pattern)
            plan = doc.plan()
            n = procpool.workers_for(doc.total_source_bytes)
            tasks = [(E.job_split, (plan, part)) for part in E.chunks(list(zip(groups, names)), n)]
            total = len(groups)
            self.mode = "folder"
            self.folder = folder
        ok, res = run_tasks(self, self.windowTitle(), tasks, total)
        if ok:
            res = flatten(res)
            _settings().setValue("extract/open", self.chk_open.isChecked())
            self.outputs = res
            if self.chk_delete.isChecked() and self.chk_delete.isEnabled():
                self.delete_rows = rows
            self.accept()

    @property
    def open_after(self):
        return self.chk_open.isChecked()


# ====================================================================== PDF → 이미지
class ToImageDialog(QDialog):
    FORMATS = [("JPG", "jpg"), ("PNG", "png"), ("TIF", "tif"), ("BMP", "bmp")]

    def __init__(self, parent, doc, sel_rows):
        super().__init__(parent)
        self.doc = doc
        self.outputs = []
        self.setWindowTitle("PDF → 이미지 변환")
        self.setMinimumWidth(600)
        s = _settings()
        base = os.path.splitext(doc.name)[0]

        self.target = PageTargetBox(doc, sel_rows, default="sel" if len(sel_rows or []) > 1 else "all")
        self.target.changed.connect(self._estimate)

        fmt = QGroupBox("이미지 형식")
        self.fmt = QComboBox()
        for label, key in self.FORMATS:
            self.fmt.addItem(label, key)
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(s.value("img/fmt", "jpg"))))
        self.dpi = QComboBox()
        self.dpi.setEditable(True)
        for d in (72, 96, 150, 200, 300, 400, 600):
            self.dpi.addItem(str(d))
        self.dpi.setCurrentText(str(s.value("img/dpi", "200")))
        self.dpi.lineEdit().setPlaceholderText("dpi")
        self.color = QComboBox()
        self.color.addItems(["컬러", "회색조"])
        self.color.setCurrentIndex(1 if s.value("img/gray", False, type=bool) else 0)
        self.quality = QSlider(Qt.Horizontal)
        self.quality.setRange(50, 100)
        self.quality.setValue(int(s.value("img/quality", 92)))
        self.q_label = QLabel()
        self.quality.valueChanged.connect(lambda v: self.q_label.setText(f"{v}"))
        self.q_label.setText(str(self.quality.value()))
        self.q_row = QWidget()
        qr = QHBoxLayout(self.q_row)
        qr.setContentsMargins(0, 0, 0, 0)
        qr.addWidget(self.quality, 1)
        qr.addWidget(self.q_label)
        self.multitif = QCheckBox("모든 페이지를 TIF 파일 하나로 (여러 페이지 TIF)")
        if not E.HAS_PIL:
            self.multitif.setEnabled(False)
            self.multitif.setToolTip("Pillow 가 설치되어 있어야 합니다 (pip install pillow)")
        f = QFormLayout(fmt)
        f.addRow("형식", self.fmt)
        f.addRow("해상도 (dpi)", self.dpi)
        f.addRow("색상", self.color)
        self.q_label_row = QLabel("JPG 품질")
        f.addRow(self.q_label_row, self.q_row)
        f.addRow("", self.multitif)
        self.est = QLabel()
        self.est.setWordWrap(True)
        f.addRow("", self.est)

        where = QGroupBox("저장 위치")
        self.out_dir = PathRow("folder")
        self.out_dir.set_path(os.path.join(os.path.dirname(doc.path), f"{base}_이미지"))
        self.pattern = QLineEdit(s.value("img/pattern", "{name}_{page}"))
        self.chk_open = QCheckBox("완료 후 폴더 열기")
        self.chk_open.setChecked(s.value("img/open", True, type=bool))
        f2 = QFormLayout(where)
        f2.addRow("저장할 폴더", self.out_dir)
        f2.addRow("파일 이름", self.pattern)
        f2.addRow("", _intro("{name} 원본 이름, {page} 쪽 번호, {n} 순번"))
        f2.addRow("", self.chk_open)

        self.fmt.currentIndexChanged.connect(self._update)
        self.dpi.currentTextChanged.connect(self._estimate)
        self.color.currentIndexChanged.connect(self._estimate)
        self.ok = _primary_button("변환")
        self.ok.clicked.connect(self._run)
        lay = QVBoxLayout(self)
        lay.addWidget(self.target)
        lay.addWidget(fmt)
        lay.addWidget(where)
        lay.addLayout(_button_row(self.ok, dlg=self))
        self._update()

    def _update(self):
        if not hasattr(self, "ok"):
            return
        key = self.fmt.currentData()
        self.q_row.setVisible(key == "jpg")
        self.q_label_row.setVisible(key == "jpg")
        self.multitif.setVisible(key == "tif")
        self._estimate()
        self.adjustSize()

    def _dpi(self):
        try:
            v = float(self.dpi.currentText().strip())
        except ValueError:
            return None
        return v if 10 <= v <= 2400 else None

    def _estimate(self):
        if not hasattr(self, "est"):
            return
        dpi = self._dpi()
        if dpi is None:
            self.est.setText("<span style='color:#c62828'>해상도는 10 ~ 2400 사이 숫자로 입력하세요.</span>")
            return
        try:
            rows = self.target.rows()
        except ValueError:
            self.est.setText("")
            return
        big = max((self.doc.page_size(r) for r in rows[:2000]), key=lambda s: s[0] * s[1])
        w, h = int(big[0] * dpi / 72), int(big[1] * dpi / 72)
        ch = 1 if self.color.currentIndex() == 1 else 3
        mb = w * h * ch / 1024 / 1024
        txt = f"{len(rows)}쪽 · 가장 큰 페이지 {w:,} × {h:,} px (메모리 약 {mb:,.0f} MB)"
        if w * h > 150_000_000:
            txt = f"<span style='color:#c62828'>{txt}<br>페이지가 매우 큽니다. 해상도를 낮추는 것을 권장합니다.</span>"
        self.est.setText(txt)

    def _run(self):
        try:
            rows = self.target.rows()
        except ValueError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            return
        dpi = self._dpi()
        if dpi is None:
            QMessageBox.warning(self, self.windowTitle(), "해상도는 10 ~ 2400 사이 숫자로 입력하세요.")
            return
        folder = self.out_dir.path()
        if not folder:
            QMessageBox.information(self, self.windowTitle(), "저장할 폴더를 지정하세요.")
            return
        pattern = self.pattern.text().strip() or "{name}_{page}"
        try:
            pattern.format(name="a", page=1, n=1, last=1)
        except (KeyError, IndexError, ValueError):
            QMessageBox.warning(self, self.windowTitle(), "파일 이름 형식이 올바르지 않습니다. {name} {page} {n} 만 쓸 수 있습니다.")
            return
        fmt = self.fmt.currentData()
        gray = self.color.currentIndex() == 1
        q = self.quality.value()
        multi = fmt == "tif" and self.multitif.isChecked() and self.multitif.isEnabled()
        doc = self.doc
        plan = doc.plan()
        ext = {"jpg": ".jpg", "png": ".png", "tif": ".tif", "bmp": ".bmp"}[fmt]
        if multi:
            path = E.unique_path(os.path.join(folder, E.safe_name(os.path.splitext(doc.name)[0]) + ext))
            tasks = [(E.job_multitif, (plan, rows, path, dpi, gray))]
        else:
            names = E.names_for_groups(doc.name, doc.page_count, [[r] for r in rows], folder, pattern, ext)
            n = procpool.workers_for(doc.total_source_bytes)
            tasks = [(E.job_images, (plan, part, fmt, dpi, q, gray))
                     for part in E.chunks(list(zip(rows, names)), n)]
        ok, res = run_tasks(self, "이미지로 변환", tasks, total=len(rows))
        if ok:
            res = flatten(res)
            s = _settings()
            s.setValue("img/fmt", fmt)
            s.setValue("img/dpi", self.dpi.currentText())
            s.setValue("img/gray", gray)
            s.setValue("img/quality", q)
            s.setValue("img/pattern", pattern)
            s.setValue("img/open", self.chk_open.isChecked())
            self.outputs = res
            self.folder = folder
            self.accept()

    @property
    def open_after(self):
        return self.chk_open.isChecked()


# ====================================================================== 이미지 → PDF
class ImagesToPdfDialog(QDialog):
    PAPER_ITEMS = [("이미지 크기 그대로", "original"), ("A4", "A4"), ("A3", "A3"), ("A5", "A5"),
                   ("B4", "B4"), ("B5", "B5"), ("Letter", "Letter"), ("Legal", "Legal")]

    def __init__(self, parent, files=()):
        super().__init__(parent)
        self.setWindowTitle("이미지 → PDF 변환")
        self.setMinimumSize(760, 560)
        self.outputs, self.mode = [], None
        s = _settings()
        self.files = FileList(E.IMAGE_EXTS)
        self.files.changed.connect(self._suggest)

        opt = QGroupBox("페이지 설정")
        self.paper = QComboBox()
        for label, key in self.PAPER_ITEMS:
            self.paper.addItem(label, key)
        self.paper.setCurrentIndex(max(0, self.paper.findData(s.value("i2p/paper", "original"))))
        self.orient = QComboBox()
        self.orient.addItem("자동 (이미지 방향에 맞춤)", "auto")
        self.orient.addItem("세로", "portrait")
        self.orient.addItem("가로", "landscape")
        self.orient.setCurrentIndex(max(0, self.orient.findData(s.value("i2p/orient", "auto"))))
        self.margin = QDoubleSpinBox()
        self.margin.setRange(0, 50)
        self.margin.setDecimals(1)
        self.margin.setSuffix(" mm")
        self.margin.setValue(float(s.value("i2p/margin", 0)))
        self.paper.currentIndexChanged.connect(self._update)
        g = QFormLayout(opt)
        g.addRow("용지 크기", self.paper)
        g.addRow("방향", self.orient)
        g.addRow("여백", self.margin)

        where = QGroupBox("저장")
        self.m_one = QRadioButton("PDF 하나로 합치기")
        self.m_each = QRadioButton("이미지마다 각각 PDF로")
        grp = QButtonGroup(self)
        grp.addButton(self.m_one)
        grp.addButton(self.m_each)
        self.m_one.setChecked(True)
        self.m_one.toggled.connect(self._update)
        self.out_file = PathRow("pdf")
        self.out_dir = PathRow("folder")
        self._auto_out = True
        self.out_file.edit.textEdited.connect(lambda *_: setattr(self, "_auto_out", False))
        self.chk_open = QCheckBox("완료 후 열기")
        self.chk_open.setChecked(s.value("i2p/open", True, type=bool))
        f = QFormLayout(where)
        row = QHBoxLayout()
        row.addWidget(self.m_one)
        row.addWidget(self.m_each)
        row.addStretch(1)
        f.addRow(row)
        self.lab_file = QLabel("저장할 파일")
        self.lab_dir = QLabel("저장할 폴더")
        f.addRow(self.lab_file, self.out_file)
        f.addRow(self.lab_dir, self.out_dir)
        f.addRow("", self.chk_open)

        self.ok = _primary_button("변환")
        self.ok.clicked.connect(self._run)
        lay = QVBoxLayout(self)
        lay.addWidget(_intro("이미지를 목록 순서대로 PDF로 만듭니다. JPG는 다시 압축하지 않고 그대로 넣어 화질이 떨어지지 않습니다."))
        lay.addWidget(self.files, 1)
        h = QHBoxLayout()
        h.addWidget(opt, 1)
        h.addWidget(where, 2)
        lay.addLayout(h)
        lay.addLayout(_button_row(self.ok, dlg=self))
        if files:
            self.files.add_paths(list(files))
        self._update()

    def _update(self):
        if not hasattr(self, "ok"):
            return
        self.orient.setEnabled(self.paper.currentData() != "original")
        one = self.m_one.isChecked()
        for w in (self.lab_file, self.out_file):
            w.setVisible(one)
        for w in (self.lab_dir, self.out_dir):
            w.setVisible(not one)
        self.chk_open.setText("완료 후 열기" if one else "완료 후 폴더 열기")

    def _suggest(self):
        paths = self.files.paths()
        if not paths:
            return
        folder = os.path.dirname(paths[0])
        if self._auto_out or not self.out_file.path():
            stamp = datetime.datetime.now().strftime("%y%m%d")
            self.out_file.set_path(E.unique_path(os.path.join(folder, f"이미지_{stamp}.pdf")))
            self._auto_out = True
        if not self.out_dir.path():
            self.out_dir.set_path(os.path.join(folder, "PDF"))

    def _run(self):
        paths = self.files.paths()
        if not paths:
            QMessageBox.information(self, self.windowTitle(), "변환할 이미지를 넣어 주세요.")
            return
        paper = self.paper.currentData()
        orient = self.orient.currentData()
        margin = self.margin.value()
        if self.m_one.isChecked():
            out = self.out_file.path()
            if not out:
                QMessageBox.information(self, self.windowTitle(), "저장할 파일을 지정하세요.")
                return
            if not out.lower().endswith(".pdf"):
                out += ".pdf"
            if not _confirm_overwrite(self, out):
                return
            tasks = [(E.job_images_to_one_pdf, (paths, out, paper, orient, margin))]
            self.mode = "one"
        else:
            folder = self.out_dir.path()
            if not folder:
                QMessageBox.information(self, self.windowTitle(), "저장할 폴더를 지정하세요.")
                return
            taken = set()
            items = [(p, E.unique_path(os.path.join(folder, E.safe_name(
                os.path.splitext(os.path.basename(p))[0]) + ".pdf"), taken)) for p in paths]
            tasks = [(E.job_images_to_each_pdf, (part, paper, orient, margin))
                     for part in E.chunks(items, procpool.workers())]
            self.mode = "folder"
            self.folder = folder
        ok, res = run_tasks(self, "이미지 → PDF", tasks, total=len(paths))
        if ok:
            res = flatten(res)
            s = _settings()
            s.setValue("i2p/paper", paper)
            s.setValue("i2p/orient", orient)
            s.setValue("i2p/margin", margin)
            s.setValue("i2p/open", self.chk_open.isChecked())
            self.outputs = res
            self.accept()

    @property
    def open_after(self):
        return self.chk_open.isChecked()


# ====================================================================== 인쇄 옵션
class PrintOptionsDialog(QDialog):
    """프린터 선택 전에 크기(맞춤/실제 크기/배율), 나누어 인쇄, 회전, 회색조, 해상도를 고른다"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("인쇄 옵션")
        self.setMinimumWidth(460)
        s = _settings()
        size = QGroupBox("크기")
        self.r_fit = QRadioButton("용지에 맞춤")
        self.r_actual = QRadioButton("실제 크기 (100%) — 도면 축척 유지")
        self.r_custom = QRadioButton("배율")
        self.pct = QSpinBox()
        self.pct.setRange(5, 800)
        self.pct.setSuffix(" %")
        self.pct.setValue(int(s.value("print/pct", 100)))
        self.pct.valueChanged.connect(lambda *_: self.r_custom.setChecked(True))
        grp = QButtonGroup(self)
        for r in (self.r_fit, self.r_actual, self.r_custom):
            grp.addButton(r)
            r.toggled.connect(self._update)
        {"fit": self.r_fit, "actual": self.r_actual, "custom": self.r_custom}.get(
            s.value("print/mode", "fit"), self.r_fit).setChecked(True)
        self.tile = QCheckBox("용지보다 큰 페이지는 여러 장에 나누어 인쇄 (붙여서 쓰기)")
        self.tile.setChecked(s.value("print/tile", True, type=bool))
        self.overlap = QDoubleSpinBox()
        self.overlap.setRange(0, 30)
        self.overlap.setSuffix(" mm 겹침")
        self.overlap.setValue(float(s.value("print/overlap", 5)))
        g = QGridLayout(size)
        g.addWidget(self.r_fit, 0, 0, 1, 2)
        g.addWidget(self.r_actual, 1, 0, 1, 2)
        g.addWidget(self.r_custom, 2, 0)
        g.addWidget(self.pct, 2, 1, Qt.AlignLeft)
        g.addWidget(self.tile, 3, 0, 1, 2)
        g.addWidget(self.overlap, 4, 0, 1, 2, Qt.AlignLeft)

        opt = QGroupBox("기타")
        self.rotate = QCheckBox("용지 방향에 맞춰 자동 회전")
        self.rotate.setChecked(s.value("print/rotate", True, type=bool))
        self.gray = QCheckBox("회색조(흑백)로 인쇄")
        self.gray.setChecked(s.value("print/gray", False, type=bool))
        self.dpi = QComboBox()
        for d in ("150", "200", "300", "600"):
            self.dpi.addItem(d + " dpi", int(d))
        self.dpi.setCurrentIndex(max(0, self.dpi.findData(int(s.value("print/dpi", 300)))))
        f = QFormLayout(opt)
        f.addRow(self.rotate)
        f.addRow(self.gray)
        f.addRow("인쇄 해상도", self.dpi)

        ok = _primary_button("다음 (프린터 선택)")
        ok.clicked.connect(self._accept)
        lay = QVBoxLayout(self)
        lay.addWidget(size)
        lay.addWidget(opt)
        lay.addLayout(_button_row(ok, "취소", dlg=self))
        self._update()

    def _update(self):
        if not hasattr(self, "overlap"):      # 생성 도중 신호는 무시
            return
        fit = self.r_fit.isChecked()
        self.tile.setEnabled(not fit)
        self.overlap.setEnabled(not fit)

    def _accept(self):
        s = _settings()
        s.setValue("print/mode", self.mode)
        s.setValue("print/pct", self.pct.value())
        s.setValue("print/tile", self.tile.isChecked())
        s.setValue("print/overlap", self.overlap.value())
        s.setValue("print/rotate", self.rotate.isChecked())
        s.setValue("print/gray", self.gray.isChecked())
        s.setValue("print/dpi", self.dpi.currentData())
        self.accept()

    @property
    def mode(self):
        return "fit" if self.r_fit.isChecked() else ("actual" if self.r_actual.isChecked() else "custom")

    def values(self):
        scale = {"fit": None, "actual": 1.0, "custom": self.pct.value() / 100.0}[self.mode]
        return dict(scale=scale, tile=self.tile.isChecked() and self.mode != "fit",
                    overlap_mm=self.overlap.value(), rotate=self.rotate.isChecked(),
                    gray=self.gray.isChecked(), dpi=self.dpi.currentData())


# ====================================================================== 공용: 색 버튼
class ColorButton(QPushButton):
    def __init__(self, rgb, parent=None):
        super().__init__(parent)
        self.rgb = list(rgb)
        self.setFixedWidth(64)
        self.clicked.connect(self._pick)
        self._paint()

    def _paint(self):
        import icons
        self.setIcon(icons.color_icon(self.rgb))
        self.setText("")

    def _pick(self):
        from PySide6.QtWidgets import QColorDialog
        from PySide6.QtGui import QColor
        c = QColorDialog.getColor(QColor.fromRgbF(*self.rgb), self, "색 고르기")
        if c.isValid():
            self.rgb = [round(c.redF(), 4), round(c.greenF(), 4), round(c.blueF(), 4)]
            self._paint()


def _remove_button(dlg, text):
    b = QPushButton(text)
    b.clicked.connect(lambda: (setattr(dlg, "removed", True), dlg.accept()))
    return b


# ====================================================================== 머리글·바닥글·페이지 번호
class HeaderFooterDialog(QDialog):
    """6칸(위/아래 × 왼쪽/가운데/오른쪽)에 글자. {page} {total} {name} {date} 사용"""
    PRESETS = [("페이지 번호  (1)", {"bc": "{page}"}), ("페이지 번호  (- 1 -)", {"bc": "- {page} -"}),
               ("페이지 번호  (1 / 10)", {"bc": "{page} / {total}"}),
               ("파일 이름 + 페이지 번호", {"tl": "{name}", "br": "{page} / {total}"}),
               ("날짜 + 페이지 번호", {"tr": "{date}", "bc": "{page}"})]

    def __init__(self, parent, current=None):
        super().__init__(parent)
        self.setWindowTitle("머리글·바닥글·페이지 번호")
        self.setMinimumWidth(640)
        self.removed = False
        cur = dict(current or {"items": {"bc": "{page}"}, "fontsize": 9, "margin_mm": 10, "start": 1,
                                         "color": [0.2, 0.2, 0.2]})
        items = cur.get("items", {})
        self.preset = QComboBox()
        self.preset.addItem("빠른 설정…")
        for label, _ in self.PRESETS:
            self.preset.addItem(label)
        self.preset.activated.connect(self._apply_preset)
        grid_box = QGroupBox("내용  ({page} 쪽 번호, {total} 전체 쪽수, {name} 파일 이름, {date} 오늘 날짜)")
        g = QGridLayout(grid_box)
        self.fields = {}
        for c, title in enumerate(("왼쪽", "가운데", "오른쪽")):
            lab = QLabel(title)
            lab.setAlignment(Qt.AlignCenter)
            g.addWidget(lab, 0, c + 1)
        for r, (row, title) in enumerate((("t", "머리글 (위)"), ("b", "바닥글 (아래)"))):
            g.addWidget(QLabel(title), r + 1, 0)
            for c, col in enumerate("lcr"):
                e = QLineEdit(items.get(row + col, ""))
                e.setPlaceholderText("비움")
                self.fields[row + col] = e
                g.addWidget(e, r + 1, c + 1)
        opt = QGroupBox("모양")
        f = QFormLayout(opt)
        self.fs = QSpinBox()
        self.fs.setRange(5, 48)
        self.fs.setSuffix(" pt")
        self.fs.setValue(int(cur.get("fontsize", 9)))
        self.color = ColorButton(cur.get("color", [0.2, 0.2, 0.2]))
        self.margin = QDoubleSpinBox()
        self.margin.setRange(0, 60)
        self.margin.setSuffix(" mm")
        self.margin.setValue(float(cur.get("margin_mm", 10)))
        self.start = QSpinBox()
        self.start.setRange(-9999, 99999)
        self.start.setValue(int(cur.get("start", 1)))
        self.pages = QLineEdit(cur.get("pages", ""))
        self.pages.setPlaceholderText("비우면 전체   예) 2-")
        self.skip_first = QCheckBox("첫 페이지(표지)는 빼기")
        self.skip_first.setChecked(bool(cur.get("skip_first")))
        row = QHBoxLayout()
        row.addWidget(self.fs)
        row.addWidget(QLabel("  색"))
        row.addWidget(self.color)
        row.addStretch(1)
        f.addRow("글자 크기", row)
        f.addRow("가장자리 여백", self.margin)
        f.addRow("시작 번호", self.start)
        f.addRow("적용할 페이지", self.pages)
        f.addRow("", self.skip_first)
        ok = _primary_button("적용")
        ok.clicked.connect(self._ok)
        btns = QHBoxLayout()
        if current:
            btns.addWidget(_remove_button(self, "모두 지우기"))
        btns.addStretch(1)
        btns.addWidget(ok)
        c = QPushButton("닫기")
        c.clicked.connect(self.reject)
        btns.addWidget(c)
        lay = QVBoxLayout(self)
        lay.addWidget(self.preset)
        lay.addWidget(grid_box)
        lay.addWidget(opt)
        lay.addWidget(_intro("화면에 바로 미리 보이고, 저장할 때 페이지에 들어갑니다. 실행 취소(Ctrl+Z) 가능."))
        lay.addLayout(btns)

    def _apply_preset(self, i):
        if i <= 0:
            return
        items = self.PRESETS[i - 1][1]
        for k, e in self.fields.items():
            e.setText(items.get(k, ""))
        self.preset.setCurrentIndex(0)

    def _ok(self):
        try:
            for e in self.fields.values():
                e.text().format(page=1, total=1, name="a", date="d")
        except (KeyError, IndexError, ValueError):
            QMessageBox.warning(self, self.windowTitle(), "{page} {total} {name} {date} 만 쓸 수 있습니다.")
            return
        self.accept()

    def values(self):
        items = {k: e.text() for k, e in self.fields.items() if e.text().strip()}
        if not items:
            return None
        return {"items": items, "fontsize": self.fs.value(), "color": self.color.rgb,
                "margin_mm": self.margin.value(), "start": self.start.value(),
                "pages": self.pages.text().strip(), "skip_first": self.skip_first.isChecked()}


# ====================================================================== 워터마크
class WatermarkDialog(QDialog):
    def __init__(self, parent, current=None):
        super().__init__(parent)
        self.setWindowTitle("워터마크")
        self.setMinimumWidth(480)
        self.removed = False
        cur = dict(current or {"text": "대외비", "fontsize": 72, "color": [0.8, 0.1, 0.1], "opacity": 0.15,
                               "angle": 45})
        f = QFormLayout()
        self.text = QLineEdit(cur.get("text", ""))
        self.fs = QSpinBox()
        self.fs.setRange(8, 300)
        self.fs.setSuffix(" pt")
        self.fs.setValue(int(cur.get("fontsize", 72)))
        self.color = ColorButton(cur.get("color", [0.8, 0.1, 0.1]))
        self.opacity = QSlider(Qt.Horizontal)
        self.opacity.setRange(5, 100)
        self.opacity.setValue(int(round(float(cur.get("opacity", 0.15)) * 100)))
        self.op_lab = QLabel()
        self.opacity.valueChanged.connect(lambda v: self.op_lab.setText(f"{v}%"))
        self.op_lab.setText(f"{self.opacity.value()}%")
        self.angle = QComboBox()
        self.angle.setEditable(True)
        for a in ("45", "0", "-45", "90"):
            self.angle.addItem(a)
        self.angle.setCurrentText(f"{float(cur.get('angle', 45)):g}")
        self.under = QCheckBox("글자 뒤에 깔기 (내용을 가리지 않음)")
        self.under.setChecked(bool(cur.get("under")))
        self.pages = QLineEdit(cur.get("pages", ""))
        self.pages.setPlaceholderText("비우면 전체")
        orow = QHBoxLayout()
        orow.addWidget(self.opacity, 1)
        orow.addWidget(self.op_lab)
        crow = QHBoxLayout()
        crow.addWidget(self.fs)
        crow.addWidget(QLabel("  색"))
        crow.addWidget(self.color)
        crow.addStretch(1)
        f.addRow("글자", self.text)
        f.addRow("크기", crow)
        f.addRow("진하기", orow)
        f.addRow("각도 (도)", self.angle)
        f.addRow("적용할 페이지", self.pages)
        f.addRow("", self.under)
        ok = _primary_button("적용")
        ok.clicked.connect(self.accept)
        btns = QHBoxLayout()
        if current:
            btns.addWidget(_remove_button(self, "워터마크 지우기"))
        btns.addStretch(1)
        btns.addWidget(ok)
        c = QPushButton("닫기")
        c.clicked.connect(self.reject)
        btns.addWidget(c)
        lay = QVBoxLayout(self)
        lay.addLayout(f)
        lay.addWidget(_intro("화면에 바로 미리 보이고, 저장할 때 페이지에 들어갑니다. 실행 취소(Ctrl+Z) 가능."))
        lay.addLayout(btns)

    def values(self):
        if not self.text.text().strip():
            return None
        try:
            ang = float(self.angle.currentText())
        except ValueError:
            ang = 45.0
        return {"text": self.text.text().strip(), "fontsize": self.fs.value(), "color": self.color.rgb,
                "opacity": self.opacity.value() / 100.0, "angle": ang, "under": self.under.isChecked(),
                "pages": self.pages.text().strip()}


# ====================================================================== 용량 줄이기
class CompressDialog(QDialog):
    LEVELS = [("강하게 (화면용 96dpi, 품질 60)", 96, 60), ("보통 (150dpi, 품질 75) — 권장", 150, 75),
              ("약하게 (인쇄용 220dpi, 품질 85)", 220, 85), ("이미지는 그대로 (글꼴·구조만 정리)", 0, 0)]

    def __init__(self, parent, doc):
        super().__init__(parent)
        self.doc = doc
        self.outputs = []
        self.setWindowTitle("PDF 용량 줄이기")
        self.setMinimumWidth(560)
        s = _settings()
        self.level = QComboBox()
        for label, _, _ in self.LEVELS:
            self.level.addItem(label)
        self.level.setCurrentIndex(int(s.value("compress/level", 1)))
        self.subset = QCheckBox("글꼴에서 쓰지 않는 글자 빼기 (한글 글꼴이 통째로 들어간 파일에 효과 큼)")
        self.subset.setChecked(s.value("compress/subset", True, type=bool))
        self.gray = QCheckBox("이미지를 흑백(회색조)으로")
        self.gray.setChecked(s.value("compress/gray", False, type=bool))
        self.out = PathRow("pdf")
        base = os.path.splitext(doc.path)[0]
        self.out.set_path(E.unique_path(base + "_압축.pdf"))
        self.chk_open = QCheckBox("완료 후 열기")
        self.chk_open.setChecked(s.value("compress/open", True, type=bool))
        try:
            size = os.path.getsize(doc.path)
        except OSError:
            size = 0
        f = QFormLayout()
        f.addRow("현재 크기", QLabel(_human_size(size)))
        f.addRow("압축 정도", self.level)
        f.addRow("", self.subset)
        f.addRow("", self.gray)
        f.addRow("저장할 파일", self.out)
        f.addRow("", self.chk_open)
        ok = _primary_button("줄이기")
        ok.clicked.connect(self._run)
        lay = QVBoxLayout(self)
        lay.addLayout(f)
        lay.addWidget(_intro("원본은 그대로 두고 새 파일로 저장합니다. 저장 전 주석·머리글도 함께 들어갑니다."))
        lay.addLayout(_button_row(ok, dlg=self))

    def _run(self):
        out = self.out.path()
        if not out:
            return
        if not out.lower().endswith(".pdf"):
            out += ".pdf"
        if os.path.normcase(out) == os.path.normcase(self.doc.path):
            QMessageBox.warning(self, self.windowTitle(), "원본과 다른 이름으로 저장하세요.")
            return
        if not _confirm_overwrite(self, out):
            return
        _, dpi, q = self.LEVELS[self.level.currentIndex()]
        ok, res = run_tasks(self, "용량 줄이기", [(E.job_compress, (self.doc.plan(), out, dpi, q or 75,
                                                                   self.subset.isChecked(),
                                                                   self.gray.isChecked()))], total=1)
        if ok:
            s = _settings()
            s.setValue("compress/level", self.level.currentIndex())
            s.setValue("compress/subset", self.subset.isChecked())
            s.setValue("compress/gray", self.gray.isChecked())
            s.setValue("compress/open", self.chk_open.isChecked())
            path, before, after = res[0][0]
            self.outputs = [path]
            self.summary = (before, after)
            self.accept()

    @property
    def open_after(self):
        return self.chk_open.isChecked()


# ====================================================================== 측정 축척
class ScaleDialog(QDialog):
    """축척: 1:N (도면 축척) 또는 두 점 길이로 맞추기. 결과는 '실제 m / PDF pt'"""
    UNITS = ["mm", "cm", "m", "km"]

    def __init__(self, parent, current, measured_pt=None):
        super().__init__(parent)
        self.setWindowTitle("측정 축척")
        self.setMinimumWidth(440)
        self.result_scale = None
        factor, unit, dec, n = current
        self.r_ratio = QRadioButton("도면 축척으로")
        self.r_points = QRadioButton("두 점 사이 실제 길이로")
        grp = QButtonGroup(self)
        grp.addButton(self.r_ratio)
        grp.addButton(self.r_points)
        self.ratio = QDoubleSpinBox()
        self.ratio.setRange(0.001, 10_000_000)
        self.ratio.setDecimals(3)
        self.ratio.setValue(n or 1)
        self.ratio.setPrefix("1 : ")
        self.real = QDoubleSpinBox()
        self.real.setRange(0.000001, 1e9)
        self.real.setDecimals(4)
        self.real_unit = QComboBox()
        self.real_unit.addItems(self.UNITS)
        self.real_unit.setCurrentText("m")
        self.measured_pt = measured_pt
        if measured_pt:
            self.r_points.setChecked(True)
            self.real.setValue(round(measured_pt * factor, 4))
        else:
            self.r_ratio.setChecked(True)
            self.r_points.setEnabled(False)
            self.r_points.setToolTip("[두 점으로 맞추기] 도구로 도면 위 아는 길이를 그은 뒤 쓸 수 있습니다")
        self.unit = QComboBox()
        self.unit.addItems(self.UNITS)
        self.unit.setCurrentText(unit)
        self.dec = QSpinBox()
        self.dec.setRange(0, 6)
        self.dec.setValue(dec)
        self.all_pages = QCheckBox("모든 페이지에 적용")
        self.all_pages.setChecked(True)
        g = QGridLayout()
        g.addWidget(self.r_ratio, 0, 0)
        g.addWidget(self.ratio, 0, 1, 1, 2)
        g.addWidget(self.r_points, 1, 0)
        g.addWidget(self.real, 1, 1)
        g.addWidget(self.real_unit, 1, 2)
        if measured_pt:
            g.addWidget(_intro(f"그은 선 길이: 종이 위 {measured_pt * 25.4 / 72:.1f} mm"), 2, 1, 1, 2)
        f = QFormLayout()
        f.addRow("표시 단위", self.unit)
        f.addRow("소수 자리", self.dec)
        f.addRow("", self.all_pages)
        ok = _primary_button("확인")
        ok.clicked.connect(self._ok)
        lay = QVBoxLayout(self)
        lay.addWidget(_intro("도면 축척은 PDF를 '실제 용지 크기'로 출력했을 때 기준입니다. "
                             "확대·축소 출력된 PDF라면 두 점 길이로 맞추세요."))
        lay.addLayout(g)
        lay.addLayout(f)
        lay.addLayout(_button_row(ok, "취소", dlg=self))

    def _ok(self):
        mul = {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0}
        if self.r_points.isChecked() and self.measured_pt:
            factor = self.real.value() * mul[self.real_unit.currentText()] / self.measured_pt
            n = factor / (25.4 / 72 / 1000)
        else:
            n = self.ratio.value()
            factor = 25.4 / 72 / 1000 * n
        self.result_scale = (factor, self.unit.currentText(), self.dec.value(), round(n, 3))
        self.accept()


# ====================================================================== OCR (글자 인식)
_OCR_STATUS = None          # 엔진 확인 결과 (프로그램을 켜 둔 동안 다시 쓰기)
_PROBE = None               # 확인 스레드 (창을 닫아도 끝날 때까지 살아 있도록 모듈에 보관)


class _ProbeThread(QThread):
    done = Signal(object)

    def run(self):
        try:
            res = procpool.run([(ocr.probe, ())], lambda *a: None, lambda: False)[0]
        except Exception as e:
            res = {"windows": {"ok": False, "langs": [], "note": str(e)},
                   "rapidocr": {"ok": False, "langs": [], "note": str(e)}}
        self.done.emit(res)


def _store_status(res):
    global _OCR_STATUS
    _OCR_STATUS = res


def _clear_probe():
    global _PROBE
    _PROBE = None             # 스레드가 완전히 끝난 뒤에 놓아준다


class OcrDialog(QDialog):
    DPIS = [(200, "200 dpi (빠름)"), (300, "300 dpi — 권장"), (400, "400 dpi (작은 글씨)")]

    def __init__(self, parent, doc, sel_rows):
        super().__init__(parent)
        self.doc = doc
        self.outputs = []
        self.summary = None
        self.setWindowTitle("OCR — 글자 인식")
        self.setMinimumWidth(580)
        s = _settings()
        self.target = PageTargetBox(doc, sel_rows)
        self.engine = QComboBox()
        for k, label in ocr.ENGINES:
            self.engine.addItem(label, k)
        self.engine.setCurrentIndex(max(0, self.engine.findData(s.value("ocr/engine", "auto"))))
        self.lang = QComboBox()
        for k, label in ocr.LANGS:
            self.lang.addItem(label, k)
        self.lang.setCurrentIndex(max(0, self.lang.findData(s.value("ocr/lang", "ko"))))
        self.dpi = QComboBox()
        for v, label in self.DPIS:
            self.dpi.addItem(label, v)
        self.dpi.setCurrentIndex(max(0, self.dpi.findData(int(s.value("ocr/dpi", 300)))))
        self.status = QLabel("OCR 엔진 확인 중…")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.skip = QCheckBox("이미 글자가 있는 페이지는 건너뛰기")
        self.skip.setChecked(s.value("ocr/skip", True, type=bool))
        self.out = PathRow("pdf")
        base = os.path.splitext(doc.path)[0]
        self.out.set_path(E.unique_path(base + "_OCR.pdf"))
        self.chk_open = QCheckBox("완료 후 열기")
        self.chk_open.setChecked(s.value("ocr/open", True, type=bool))
        f = QFormLayout()
        f.addRow("엔진", self.engine)
        f.addRow("", self.status)
        f.addRow("언어", self.lang)
        f.addRow("해상도", self.dpi)
        f.addRow("", self.skip)
        f.addRow("저장할 파일", self.out)
        f.addRow("", self.chk_open)
        self.ok = _primary_button("인식 시작")
        self.ok.clicked.connect(self._run)
        self.ok.setEnabled(False)
        lay = QVBoxLayout(self)
        lay.addWidget(_intro("스캔한 페이지의 글자를 인식해 보이지 않는 글자층으로 넣습니다. 화면은 그대로이고 "
                             "검색·복사·선택이 됩니다. 원본은 그대로 두고 새 파일로 저장합니다."))
        lay.addWidget(self.target)
        lay.addLayout(f)
        lay.addWidget(_intro("인쇄된 글자는 잘 읽지만 손글씨, 흐리거나 기울어진 스캔, 아주 작은 글씨는 틀릴 수 있습니다."))
        lay.addLayout(_button_row(self.ok, dlg=self))
        self.engine.currentIndexChanged.connect(self._update)
        self.lang.currentIndexChanged.connect(self._update)
        self.target.changed.connect(self._update)
        self._waiting = False
        if _OCR_STATUS is None:
            self._start_probe()
        else:
            self._update()

    def _start_probe(self):
        global _PROBE
        if _PROBE is None:
            _PROBE = _ProbeThread()
            _PROBE.done.connect(_store_status)
            _PROBE.finished.connect(_clear_probe)
            _PROBE.start()
        _PROBE.done.connect(self._probed)
        self._waiting = True

    def _probed(self, res):
        self._waiting = False
        self._update()

    def _update(self):
        if not hasattr(self, "ok"):
            return
        if _OCR_STATUS is None:
            self.ok.setEnabled(False)
            return
        ok, self._engine_id, note = ocr.lang_ok(_OCR_STATUS, self.engine.currentData(), self.lang.currentData())
        self.status.setText(("✔ " if ok else "✖ ") + note)
        self.status.setStyleSheet("color:#15803d;" if ok else "color:#b4471f;")
        try:
            has_rows = bool(self.target.rows())
        except ValueError:
            has_rows = False
        self.ok.setEnabled(ok and has_rows)

    def _run(self):
        out = self.out.path()
        if not out:
            return
        if not out.lower().endswith(".pdf"):
            out += ".pdf"
        if os.path.normcase(os.path.abspath(out)) == os.path.normcase(self.doc.path):
            QMessageBox.warning(self, self.windowTitle(), "원본과 다른 이름으로 저장하세요.")
            return
        try:
            rows = self.target.rows()
        except ValueError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            return
        if not rows or not _confirm_overwrite(self, out):
            return
        ok, res = run_tasks(self, "OCR — 글자 인식", [(ocr.job_ocr, (self.doc.plan(), rows, self._engine_id,
                                                                    self.lang.currentData(), self.dpi.currentData(),
                                                                    out, self.skip.isChecked()))],
                            total=len(rows))
        if ok:
            s = _settings()
            s.setValue("ocr/engine", self.engine.currentData())
            s.setValue("ocr/lang", self.lang.currentData())
            s.setValue("ocr/dpi", self.dpi.currentData())
            s.setValue("ocr/skip", self.skip.isChecked())
            s.setValue("ocr/open", self.chk_open.isChecked())
            path, stats = res[0][0]
            self.outputs = [path]
            self.summary = stats
            self.accept()

    def done(self, r):
        if self._waiting and _PROBE is not None:
            try:
                _PROBE.done.disconnect(self._probed)
            except (RuntimeError, TypeError):
                pass
        super().done(r)

    @property
    def open_after(self):
        return self.chk_open.isChecked()


# ====================================================================== 두 PDF 비교
class CompareDialog(QDialog):
    DPIS = [(100, "100 dpi (빠름)"), (150, "150 dpi — 권장"), (200, "200 dpi (작은 글씨·세밀한 도면)")]

    def __init__(self, parent, doc=None):
        super().__init__(parent)
        self.doc = doc
        self.outputs = []
        self.summary = None
        self.setWindowTitle("두 PDF 비교")
        self.setMinimumWidth(620)
        s = _settings()
        self.old = PathRow("open_pdf")
        self.new = PathRow("open_pdf")
        if doc is not None and doc.path:
            self.old.set_path(doc.path)
        swap = QPushButton("⇅ 이전·새 판 바꾸기")
        swap.clicked.connect(self._swap)
        self.offset = QSpinBox()
        self.offset.setRange(-9999, 9999)
        self.offset.setPrefix("새 판 쪽 = 이전 판 쪽 + ")
        self.dpi = QComboBox()
        for v, label in self.DPIS:
            self.dpi.addItem(label, v)
        self.dpi.setCurrentIndex(max(0, self.dpi.findData(int(s.value("compare/dpi", 150)))))
        self.chk_text = QCheckBox("글자 차이도 정리 (요약 쪽에 지운 말·새로 쓴 말)")
        self.chk_text.setChecked(s.value("compare/text", True, type=bool))
        self.chk_box = QCheckBox("바뀐 곳에 상자와 번호")
        self.chk_box.setChecked(s.value("compare/box", True, type=bool))
        self.out = PathRow("pdf")
        self.chk_open = QCheckBox("완료 후 열기")
        self.chk_open.setChecked(s.value("compare/open", True, type=bool))
        self.info = QLabel("")
        self.info.setObjectName("Muted")
        f = QFormLayout()
        f.addRow("이전 판", self.old)
        f.addRow("새 판", self.new)
        f.addRow("", swap)
        f.addRow("쪽 맞추기", self.offset)
        f.addRow("", self.info)
        f.addRow("해상도", self.dpi)
        f.addRow("", self.chk_text)
        f.addRow("", self.chk_box)
        f.addRow("저장할 파일", self.out)
        f.addRow("", self.chk_open)
        self.ok = _primary_button("비교 시작")
        self.ok.clicked.connect(self._run)
        lay = QVBoxLayout(self)
        lay.addWidget(_intro("두 판을 겹쳐 그려 바뀐 곳을 보여 줍니다. 검정: 같음 · 빨강: 이전 판에만 있음(지워짐) · "
                             "파랑: 새 판에만 있음(추가). 결과는 새 PDF로 저장합니다 (앞쪽에 요약)."))
        lay.addLayout(f)
        lay.addLayout(_button_row(self.ok, dlg=self))
        self._counts = {}
        self.old.changed.connect(self._update)
        self.new.changed.connect(self._update)
        self.offset.valueChanged.connect(self._update)
        self._update()

    def _swap(self):
        a, b = self.old.path(), self.new.path()
        self.old.set_path(b)
        self.new.set_path(a)

    def _count(self, path):
        if not path or not os.path.isfile(path):
            return None
        if path not in self._counts:
            try:
                self._counts[path] = len(self._plan(path)["refs"])
            except Exception:
                self._counts[path] = None
        return self._counts[path]

    def _plan(self, path):
        """열어 둔 문서면 그 문서(저장 전 편집 포함), 아니면 파일 그대로"""
        if self.doc is not None and self.doc.path and \
                os.path.normcase(os.path.abspath(path)) == os.path.normcase(self.doc.path):
            return self.doc.plan()
        return compare.plan_for_file(path)

    def _update(self):
        if not hasattr(self, "ok"):
            return
        a, b = self.old.path(), self.new.path()
        na, nb = self._count(a), self._count(b)
        if b and not self.out.edit.isModified():
            self.out.set_path(E.unique_path(os.path.splitext(b)[0] + "_비교.pdf"))
        ok = bool(na) and bool(nb)
        if ok:
            pairs = compare.pair_pages(na, nb, self.offset.value())
            both = sum(1 for p in pairs if p[0] is not None and p[1] is not None)
            self.info.setText(f"이전 판 {na}쪽 · 새 판 {nb}쪽 → 짝지은 쪽 {both}, 한쪽에만 있는 쪽 {len(pairs) - both}")
        else:
            self.info.setText("이전 판과 새 판 PDF를 고르세요." if not (a and b) else "열 수 없는 파일이 있습니다.")
        self.ok.setEnabled(ok)

    def _run(self):
        a, b, out = self.old.path(), self.new.path(), self.out.path()
        if not (a and b and out):
            return
        if not out.lower().endswith(".pdf"):
            out += ".pdf"
        if os.path.normcase(out) in (os.path.normcase(a), os.path.normcase(b)):
            QMessageBox.warning(self, self.windowTitle(), "비교 결과는 다른 이름으로 저장하세요.")
            return
        if not _confirm_overwrite(self, out):
            return
        try:
            pa, pb = self._plan(a), self._plan(b)
        except Exception as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            return
        pairs = compare.pair_pages(len(pa["refs"]), len(pb["refs"]), self.offset.value())
        dpi = self.dpi.currentData()
        size = sum(os.path.getsize(p) for p in (a, b) if os.path.exists(p))
        groups = E.chunks(pairs, procpool.workers_for(size))
        ok, parts = run_tasks(self, "두 PDF 비교", [(compare.job_compare_pages,
                                                    (pa, pb, g, dpi, self.chk_text.isChecked(),
                                                     self.chk_box.isChecked())) for g in groups],
                              total=len(pairs))
        if not ok:
            return
        ok, res = run_tasks(self, "비교 결과 저장", [(compare.job_compare_assemble,
                                                    (parts, os.path.basename(a), os.path.basename(b), out, dpi))],
                            total=1)
        if ok:
            st = _settings()
            st.setValue("compare/dpi", dpi)
            st.setValue("compare/text", self.chk_text.isChecked())
            st.setValue("compare/box", self.chk_box.isChecked())
            st.setValue("compare/open", self.chk_open.isChecked())
            path, self.summary = res[0][0]
            self.outputs = [path]
            self.accept()
        else:
            for tmp, _ in parts or []:
                E._remove_quiet(tmp)

    @property
    def open_after(self):
        return self.chk_open.isChecked()

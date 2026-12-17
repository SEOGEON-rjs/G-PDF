# -*- coding: utf-8 -*-
"""
PDF 엔진 어댑터 (PyMuPDF)

UI 코드는 이 모듈만 통해서 PDF에 접근한다.

[문서 모델]
  열린 문서(PdfDoc) = "페이지 참조(PageRef) 목록"
    PageRef(src, index, rot) : 원본 파일(Source)의 index 번째 페이지를 rot 만큼 더 돌린 것
  → 순서 변경 / 삭제 / 회전 / 다른 파일 페이지 끼워넣기가 목록 조작만으로 즉시 끝나고,
    실행 취소도 목록을 되돌리면 된다. 실제 PDF는 저장할 때 한 번에 만든다.

PyMuPDF는 여러 스레드에서 동시에 호출하면 안 되므로 모든 호출을 LOCK 으로 직렬화한다.

[일괄 작업]
  변환·병합·분할·추출·저장은 별도 프로세스(procpool.py)에서 실행한다.
  열린 문서는 plan()으로 "파일 경로 + 페이지 목록"만 넘기고, 작업 프로세스가 doc_from_plan()으로 다시 연다.
  → 화면 쪽 잠금(LOCK)과 부딪히지 않아 작업 중에도 화면이 멈추지 않고, 여러 코어를 쓴다.
  이 모듈은 작업 프로세스에서도 import 되므로 맨 위에서 Qt 를 import 하지 않는다.
"""
import bisect
import io
import itertools
import os
import re
import tempfile
import threading
import weakref
from collections import OrderedDict, namedtuple

import pymupdf

import textedit

LOCK = threading.RLock()
MEM_OPEN_LIMIT = 256 * 1024 * 1024     # 이 크기 이하 파일은 메모리로 읽어 파일 잠금을 피함

PDF_EXTS = {".pdf"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".jpx", ".jp2",
              ".jxr", ".pnm", ".pgm", ".pbm", ".ppm", ".psd", ".webp"}
DOC_EXTS = {".xps", ".oxps", ".epub", ".cbz", ".fb2", ".mobi", ".svg"}
OPEN_EXTS = PDF_EXTS | IMAGE_EXTS | DOC_EXTS

OPEN_FILTER = ("PDF 파일 (*.pdf);;"
               "지원 문서 전체 (" + " ".join("*" + e for e in sorted(OPEN_EXTS)) + ");;"
               "모든 파일 (*.*)")
IMAGE_FILTER = "이미지 파일 (" + " ".join("*" + e for e in sorted(IMAGE_EXTS)) + ");;모든 파일 (*.*)"

# 용지 크기 (pt, 세로 기준)
PAPERS = {
    "A3": (841.9, 1190.6), "A4": (595.3, 841.9), "A5": (419.5, 595.3),
    "B4": (728.5, 1031.8), "B5": (515.9, 728.5),
    "Letter": (612.0, 792.0), "Legal": (612.0, 1008.0),
}

try:
    from PIL import Image as _PILImage, TiffImagePlugin as _PILTiff   # 선택 사항
    HAS_PIL = True
except Exception:
    HAS_PIL = False


class Cancelled(Exception):
    pass


def ext_of(path):
    return os.path.splitext(path)[1].lower()


def is_pdf_path(path):
    return ext_of(path) in PDF_EXTS


def is_image_path(path):
    return ext_of(path) in IMAGE_EXTS


# ====================================================================== 좌표 변환
class PageGeom:
    """페이지 좌표 변환.

    - text 공간 : PyMuPDF 텍스트/검색 좌표 (페이지 자체 회전 적용 전)
    - disp 공간 : page.rect 공간 (페이지 /Rotate 적용 후, 렌더링 clip 기준)
    - item 공간 : 화면 아이템 좌표 (편집 회전 + 보기 회전 적용 후, 왼쪽 위 = 0,0, 단위 pt)
    """

    def __init__(self, w, h, rot_matrix, view_rot):
        self.w, self.h = w, h
        self.rm = rot_matrix
        self.rm_inv = ~rot_matrix
        self.view_rot = view_rot
        self.M = pymupdf.Matrix(view_rot)
        self.M_inv = ~self.M
        box = pymupdf.Rect(0, 0, w, h) * self.M
        self.off = pymupdf.Point(box.x0, box.y0)
        self.iw, self.ih = box.width, box.height

    def disp_to_item_rect(self, r):
        r = pymupdf.Rect(r) * self.M
        return pymupdf.Rect(r.x0 - self.off.x, r.y0 - self.off.y,
                            r.x1 - self.off.x, r.y1 - self.off.y)

    def item_to_disp_rect(self, r):
        r = pymupdf.Rect(r.x0 + self.off.x, r.y0 + self.off.y,
                         r.x1 + self.off.x, r.y1 + self.off.y)
        return r * self.M_inv

    def text_to_item_rect(self, r):
        return self.disp_to_item_rect(pymupdf.Rect(r) * self.rm)

    def item_to_text_point(self, x, y):
        p = (pymupdf.Point(x + self.off.x, y + self.off.y) * self.M_inv) * self.rm_inv
        return p.x, p.y

    def text_to_item_point(self, x, y):
        p = (pymupdf.Point(x, y) * self.rm) * self.M
        return p.x - self.off.x, p.y - self.off.y

    def disp_to_item_affine(self):
        """disp 공간(보이는 페이지) → item 공간 변환 계수 — 머리글·워터마크 미리보기용"""
        def f(x, y):
            p = pymupdf.Point(x, y) * self.M
            return p.x - self.off.x, p.y - self.off.y
        x0, y0 = f(0, 0)
        x1, y1 = f(1, 0)
        x2, y2 = f(0, 1)
        return (x1 - x0, y1 - y0, x2 - x0, y2 - y0, x0, y0)

    def text_to_item_affine(self):
        """text 공간 → item 공간 변환 계수 (m11, m12, m21, m22, dx, dy) — 주석을 text 좌표로 그릴 때 사용"""
        x0, y0 = self.text_to_item_point(0, 0)
        x1, y1 = self.text_to_item_point(1, 0)
        x2, y2 = self.text_to_item_point(0, 1)
        return (x1 - x0, y1 - y0, x2 - x0, y2 - y0, x0, y0)


_GEOM_CACHE = {}


# ====================================================================== 원본 파일
_SOURCES = weakref.WeakSet()


class Source:
    """원본 파일 하나. 여러 문서(탭)가 같은 Source 의 페이지를 함께 참조할 수 있다 (참조 수 관리)."""
    _ids = itertools.count(1)

    def __init__(self, path, password=None):
        self.id = next(Source._ids)
        self.path = os.path.abspath(path)
        self.password = None
        self.users = 0
        self.closed = False
        self.sizes = self.mats = None
        self._pdf = None
        self._data = None
        ext = ext_of(path).lstrip(".") or "pdf"
        with LOCK:
            if ext == "webp":
                self._data = _webp_to_png(path)
                self.doc = pymupdf.open(stream=self._data, filetype="png")
            elif os.path.getsize(self.path) <= MEM_OPEN_LIMIT:
                with open(self.path, "rb") as f:
                    self._data = f.read()
                self.doc = pymupdf.open(stream=self._data, filetype=ext)
            else:
                self.doc = pymupdf.open(self.path)
        self.in_memory = self._data is not None
        self._locked = bool(self.doc.needs_pass)
        _SOURCES.add(self)
        if password and self.needs_pass:
            self.authenticate(password)

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def needs_pass(self):
        """아직 암호를 넣지 않아 잠겨 있는지 (암호를 넣은 뒤에는 False)
        주의: 암호를 넣은 뒤 doc.is_encrypted 를 읽으면 MuPDF 복호화 상태가 꼬여 저장 내용이 깨진다"""
        return self._locked

    def authenticate(self, pw):
        with LOCK:
            ok = bool(self.doc.authenticate(pw))
        if ok:
            self.password = pw
            self._locked = False
        return ok

    def load(self):
        if self.sizes is not None:
            return
        with LOCK:
            sizes, mats, rots = [], [], []
            for i in range(self.doc.page_count):
                p = self.doc.load_page(i)
                r = p.rect
                sizes.append((r.width, r.height))
                mats.append(pymupdf.Matrix(p.rotation_matrix))
                rots.append(p.rotation if self.doc.is_pdf else 0)
            self.sizes, self.mats, self.rots = sizes, mats, rots

    @property
    def page_count(self):
        return self.doc.page_count

    def as_pdf(self):
        """insert_pdf 에 넣을 PDF.
        - PDF가 아닌 원본(이미지, XPS 등)은 PDF로 바꾼 사본
        - 암호 걸린 PDF는 암호를 푼 사본 (암호 걸린 원본을 그대로 넣으면 저장할 때 내용이 깨짐)"""
        if self.doc.is_pdf and not self.password:
            return self.doc
        if self._pdf is None:
            with LOCK:
                if self.doc.is_pdf:
                    data = self.doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_NONE)
                else:
                    data = self.doc.convert_to_pdf()
                self._pdf = pymupdf.open("pdf", data)
        return self._pdf

    def reopen(self):
        """저장용 새 핸들 (select 등으로 원본을 건드리지 않기 위해)"""
        with LOCK:
            if self._data is not None and self.doc.is_pdf:
                d = pymupdf.open(stream=self._data, filetype="pdf")
            else:
                d = pymupdf.open(self.path)
            if d.needs_pass and self.password:
                d.authenticate(self.password)
        return d

    def acquire(self):
        self.users += 1

    def release(self):
        self.users -= 1
        if self.users <= 0:
            self.close()

    def close(self):
        with LOCK:
            if not self.closed:
                self.closed = True
                try:
                    self.doc.close()
                except Exception:
                    pass
                if self._pdf is not None:
                    self._pdf.close()
                self._data = None


def _webp_to_png(path):
    if not HAS_PIL:
        raise RuntimeError("WebP 파일을 열려면 Pillow 가 필요합니다 (pip install pillow).")
    with _PILImage.open(path) as im:
        buf = io.BytesIO()
        im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB").save(buf, "PNG")
    return buf.getvalue()


PageRef = namedtuple("PageRef", "src index rot uid")    # uid: 문서 안 페이지 고유번호(주석 연결용)
_uids = itertools.count(1)


def new_ref(src, index, rot=0):
    return PageRef(src, index, rot, next(_uids))


# ====================================================================== 페이지 범위
def parse_ranges(text, n):
    """'1-3, 5, 8-' → [0,1,2,4,7,...] (입력 순서 유지, 중복 제거). 잘못되면 ValueError"""
    out, seen = [], set()
    text = (text or "").replace(" ", "").replace("~", "-")
    if not text:
        raise ValueError("페이지 범위를 입력하세요.")
    for part in text.split(","):
        if not part:
            continue
        m = re.fullmatch(r"(\d*)-(\d*)|(\d+)", part)
        if not m:
            raise ValueError(f"'{part}' 은(는) 올바른 범위가 아닙니다. 예) 1-3, 5, 8-")
        if m.group(3):
            a = b = int(m.group(3))
        else:
            a = int(m.group(1)) if m.group(1) else 1
            b = int(m.group(2)) if m.group(2) else n
        if a < 1 or b > n or a > b:
            raise ValueError(f"'{part}' 이(가) 문서 범위(1~{n})를 벗어납니다.")
        for p in range(a - 1, b):
            if p not in seen:
                seen.add(p)
                out.append(p)
    if not out:
        raise ValueError("페이지 범위를 입력하세요.")
    return out


def format_ranges(rows):
    """[0,1,2,4] → '1-3, 5'"""
    rows = sorted(set(rows))
    parts, i = [], 0
    while i < len(rows):
        j = i
        while j + 1 < len(rows) and rows[j + 1] == rows[j] + 1:
            j += 1
        parts.append(f"{rows[i] + 1}" if i == j else f"{rows[i] + 1}-{rows[j] + 1}")
        i = j + 1
    return ", ".join(parts)


def safe_name(s):
    return re.sub(r'[\\/:*?"<>|]+', "_", s).strip() or "문서"


def unique_path(path, taken=None):
    """같은 이름 파일이 있으면 'name (1).ext' 식으로. taken: 이번 작업에서 이미 쓰기로 한 경로들"""
    taken = taken if taken is not None else set()

    def free(p):
        return not os.path.exists(p) and os.path.normcase(p) not in taken
    if free(path):
        taken.add(os.path.normcase(path))
        return path
    base, ext = os.path.splitext(path)
    for k in itertools.count(1):
        p = f"{base} ({k}){ext}"
        if free(p):
            taken.add(os.path.normcase(p))
            return p


def _fix_toc_levels(toc):
    out, prev = [], 0
    for ent in toc:
        lvl = max(1, min(ent[0], prev + 1))
        out.append([lvl] + list(ent[1:]))
        prev = lvl
    return out


def _write_temp(doc, path, keep_encryption=False, garbage=3):
    """path 와 같은 폴더의 임시 파일에 저장하고 임시 파일 경로를 돌려준다"""
    folder = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".pdf", prefix="~gpdf_", dir=folder)
    os.close(fd)
    try:
        with LOCK:
            kw = dict(garbage=garbage, deflate=True)
            if garbage >= 3:
                kw.update(deflate_images=True, deflate_fonts=True)
            if keep_encryption:
                kw["encryption"] = pymupdf.PDF_ENCRYPT_KEEP
            doc.save(tmp, **kw)
    except Exception:
        _remove_quiet(tmp)
        raise
    return tmp


def _remove_quiet(p):
    try:
        os.remove(p)
    except OSError:
        pass


def finalize_replace(tmp, path):
    """임시 파일을 목적 파일로 바꿔치기. 같은 파일을 핸들로 열고 있는 원본은 먼저 닫음 (Windows)"""
    target = os.path.normcase(os.path.abspath(path))
    for s in list(_SOURCES):
        if not s.closed and not s.in_memory and os.path.normcase(s.path) == target:
            s.close()
    try:
        os.replace(tmp, path)
    except Exception:
        _remove_quiet(tmp)
        raise


def _save_doc(doc, path, keep_encryption=False, garbage=3):
    """임시 파일에 저장한 뒤 바꿔치기 (저장 도중 실패해도 기존 파일이 깨지지 않음)"""
    finalize_replace(_write_temp(doc, path, keep_encryption, garbage), path)


# ====================================================================== 열린 문서
class PdfDoc:
    MAX_UNDO = 200

    WORDS_CACHE = 300

    def __init__(self, path, password=None):
        self.path = os.path.abspath(path) if path else ""
        self.sources = []
        self.refs = []
        self.primary = self._add_source(Source(path, password)) if path else None
        self._words = OrderedDict()
        self.annots = {}          # 페이지 uid -> [주석 dict, ...]  (좌표는 text 공간)
        self.images = {}          # 이미지 id -> 바이트 (도장·서명)
        self.annot_ver = 0
        self.saved_annot_ver = 0
        self.decor = {}           # "header" / "watermark" -> 설정 dict (저장할 때 모든 페이지에 찍음)
        self.undo_stack, self.redo_stack = [], []
        self.saved_state = ()
        self.version = 0
        self.closed = False

    # ---------- 열기 / 닫기 ----------
    def _add_source(self, src):
        if src not in self.sources:
            src.acquire()
            self.sources.append(src)
        return src

    @property
    def needs_pass(self):
        return self.primary.needs_pass

    def authenticate(self, pw):
        return self.primary.authenticate(pw)

    def load(self):
        self.primary.load()
        self.refs = [new_ref(self.primary, i) for i in range(self.primary.page_count)]
        self.saved_state = tuple(self.refs)

    def close(self):
        if not self.closed:
            self.closed = True
            for s in self.sources:
                s.release()
            self.sources = []

    # ---------- 정보 ----------
    @property
    def page_count(self):
        return len(self.refs)

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def is_pdf(self):
        return is_pdf_path(self.path) and self.primary.doc.is_pdf

    @property
    def modified(self):
        return tuple(self.refs) != self.saved_state or self.annot_ver != self.saved_annot_ver

    def ref_key(self, i):
        r = self.refs[i]
        return (r.src.id, r.index, r.rot)

    def page_size(self, i):
        """편집 회전까지 반영한 페이지 크기 (pt)"""
        r = self.refs[i]
        w, h = r.src.sizes[r.index]
        return (h, w) if r.rot in (90, 270) else (w, h)

    def page_rotation(self, i):
        """저장했을 때 페이지에 붙는 회전 (원본 /Rotate + 편집 회전)"""
        r = self.refs[i]
        return (r.src.rots[r.index] + r.rot) % 360

    def geom(self, i, view_rot):
        """좌표 변환 객체 — 크기·회전이 같은 페이지끼리는 같은 객체를 공유 (수천 쪽에서도 빠르게)"""
        r = self.refs[i]
        w, h = r.src.sizes[r.index]
        m = r.src.mats[r.index]
        vr = (view_rot + r.rot) % 360
        key = (w, h, m.a, m.b, m.c, m.d, m.e, m.f, vr)
        g = _GEOM_CACHE.get(key)
        if g is None:
            if len(_GEOM_CACHE) > 5000:
                _GEOM_CACHE.clear()
            g = _GEOM_CACHE[key] = PageGeom(w, h, m, vr)
        return g

    def toc(self):
        """[(레벨, 제목, 페이지(0부터), 페이지 안 y(text 공간) 또는 None)] — 현재 페이지 순서에 맞게 변환"""
        pos = {}
        for k, r in enumerate(self.refs):
            pos.setdefault((r.src.id, r.index), k)
        out = []
        for src in self.sources:
            if src.closed or not any(r.src is src for r in self.refs):
                continue
            with LOCK:
                raw = src.doc.get_toc(simple=False) if src.doc.is_pdf else []
            for ent in raw:
                k = pos.get((src.id, ent[2] - 1))
                if k is None:
                    continue
                y = None
                if len(ent) > 3 and isinstance(ent[3], dict) and ent[3].get("to") is not None:
                    y = ent[3]["to"].y
                out.append((ent[0], ent[1], k, y))
        return out

    def metadata(self):
        with LOCK:
            d = self.primary.doc
            md = dict(d.metadata or {})
            md["_encrypted"] = bool(self.primary.password)
        md["_pages"] = self.page_count
        try:
            md["_filesize"] = os.path.getsize(self.path)
        except OSError:
            md["_filesize"] = 0
        return md

    # ---------- 텍스트 ----------
    def word_index(self, i):
        """페이지 단어 + 빠른 위치 찾기용 색인 (최근 WORDS_CACHE 쪽만 보관)"""
        r = self.refs[i]
        key = (r.src.id, r.index)
        wi = self._words.get(key)
        if wi is None:
            with LOCK:
                if r.src.closed:
                    return WordIndex([])
                words = r.src.doc.load_page(r.index).get_text("words")
            wi = WordIndex(words)
            self._words[key] = wi
            while len(self._words) > self.WORDS_CACHE:
                self._words.popitem(last=False)
        else:
            self._words.move_to_end(key)
        return wi

    def words(self, i):
        return self.word_index(i).words

    def text_segments(self, i):
        """텍스트 편집용 조각 목록 (textedit.segments, 최근 쪽만 보관)"""
        r = self.refs[i]
        key = ("seg", r.src.id, r.index)
        segs = self._words.get(key)
        if segs is None:
            with LOCK:
                if r.src.closed:
                    return []
                segs = textedit.segments(r.src.doc.load_page(r.index))
            self._words[key] = segs
            while len(self._words) > self.WORDS_CACHE:
                self._words.popitem(last=False)
        else:
            self._words.move_to_end(key)
        return segs

    def source_page(self, i):
        """페이지 i 의 원본 페이지 객체 (호출하는 쪽이 LOCK 을 잡고 써야 함)"""
        r = self.refs[i]
        return None if r.src.closed else r.src.doc.load_page(r.index)

    def search_page(self, i, text):
        return self.search_ref(self.refs[i], text)

    def search_ref(self, r, text):
        with LOCK:
            if r.src.closed:
                return []
            page = r.src.doc.load_page(r.index)
            out = []
            for hit in page.search_for(text, quads=False):
                clip = pymupdf.Rect(hit.x0 - 120, hit.y0 - 1, hit.x1 + 120, hit.y1 + 1)
                ctx = page.get_text("text", clip=clip).replace("\n", " ").strip()
                out.append((hit, ctx))
        return out

    # ---------- 렌더링 ----------
    # ---------- 글자 고치기 미리보기: 고친 내용을 실제로 반영한 한 쪽짜리 문서로 렌더 ----------
    PATCH_CACHE = 24

    def textedit_sig(self, uid):
        """이 페이지의 글자 고치기 상태를 나타내는 값 (바뀌면 다시 렌더)"""
        eds = [a for a in self.annots.get(uid, ()) if a.get("type") == "textedit"]
        if not eds:
            return None
        return hash(tuple((a.get("text", ""), tuple(map(tuple, a.get("segs") or [])), str(a.get("color")),
                           bool(a.get("color_set"))) for a in eds))

    def _patched_page(self, r):
        """고친 글자가 있으면 그것을 반영한 페이지 (LOCK 안에서 호출), 없으면 None"""
        sig = self.textedit_sig(r.uid)
        if sig is None:
            return None
        cache = self.__dict__.setdefault("_patch_cache", OrderedDict())
        hit = cache.get(r.uid)
        if hit is not None and hit[0] == sig and hit[2] is r.src:
            cache.move_to_end(r.uid)
            return hit[1][0]
        eds = [a for a in self.annots.get(r.uid, ()) if a.get("type") == "textedit"]
        tmp = pymupdf.open()
        tmp.insert_pdf(r.src.as_pdf(), from_page=r.index, to_page=r.index, links=False, annots=True)
        textedit.write_textedits(tmp[0], eds)
        if hit is not None:
            hit[1].close()
        cache[r.uid] = (sig, tmp, r.src)
        cache.move_to_end(r.uid)
        while len(cache) > self.PATCH_CACHE:
            cache.popitem(last=False)[1][1].close()
        return tmp[0]

    def render(self, i, scale, view_rot=0, clip_disp=None, ref=None, gray=False, with_annots=False):
        """페이지를 scale(픽셀/pt) 배율로 렌더해 QImage 반환. clip_disp: disp 공간 Rect"""
        from PySide6.QtGui import QImage
        r = ref or self.refs[i]
        if with_annots and (self.annots.get(r.uid) or self.decor) and clip_disp is None:
            # 인쇄용: 저장 전 주석까지 그린 그림
            pix = self.page_pixmap(i, scale * 72.0, gray, view_rot)
            with LOCK:
                fmt = QImage.Format_Grayscale8 if gray else QImage.Format_RGB888
                return QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()
        with LOCK:
            if r.src.closed:
                return None
            page = None
            try:
                page = self._patched_page(r)
            except Exception:
                import traceback
                traceback.print_exc()
            if page is None:
                page = r.src.doc.load_page(r.index)
            mat = pymupdf.Matrix(scale, scale).prerotate((view_rot + r.rot) % 360)
            pix = page.get_pixmap(matrix=mat, clip=clip_disp, alpha=False, annots=True,
                                  colorspace=pymupdf.csGRAY if gray else pymupdf.csRGB)
            fmt = QImage.Format_Grayscale8 if gray else QImage.Format_RGB888
            img = QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()
        return img

    # ---------- 편집 (모두 실행 취소 가능) ----------
    def _snapshot(self):
        return (list(self.refs), {k: list(v) for k, v in self.annots.items()}, self.annot_ver, dict(self.decor))

    def _restore(self, snap):
        self.refs, self.annots, self.annot_ver, self.decor = snap[0], snap[1], snap[2], dict(snap[3])

    def set_decor(self, kind, settings):
        """머리글·바닥글(header) / 워터마크(watermark) 설정. settings=None 이면 제거"""
        self._push()
        if settings:
            self.decor[kind] = dict(settings)
        else:
            self.decor.pop(kind, None)
        self.annot_ver = next(PdfDoc._annot_seq) + 1000000
        self._changed()

    def _push(self):
        self.undo_stack.append(self._snapshot())
        if len(self.undo_stack) > self.MAX_UNDO:
            self.undo_stack.pop(0)
        self.redo_stack.clear()

    def _changed(self):
        self.version += 1

    # ---------- 레이어(OCG): 보기만 바꿈 (파일에는 저장되지 않음) ----------
    def layers(self):
        src = self.primary
        if src is None or src.closed:
            return []
        with LOCK:
            try:
                return src.doc.layer_ui_configs() if src.doc.is_pdf else []
            except Exception:
                return []

    def set_layer(self, number, on):
        src = self.primary
        if src is None or src.closed:
            return
        with LOCK:
            src.doc.set_layer_ui_config(number, action=0 if on else 2)
        self.version += 1            # 바뀌기 전 상태로 요청한 렌더 결과를 버리게
        cache = self.__dict__.get("_patch_cache")
        if cache:
            with LOCK:
                for v in cache.values():
                    v[1].close()
                cache.clear()

    def can_undo(self):
        return bool(self.undo_stack)

    def can_redo(self):
        return bool(self.redo_stack)

    def undo(self):
        if self.undo_stack:
            self.redo_stack.append(self._snapshot())
            self._restore(self.undo_stack.pop())
            self._changed()
            return True
        return False

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append(self._snapshot())
            self._restore(self.redo_stack.pop())
            self._changed()
            return True
        return False

    # ---------- 주석 ----------
    _annot_seq = itertools.count(1)

    def annots_for(self, i):
        return self.annots.get(self.refs[i].uid, [])

    def has_annots(self):
        return any(self.annots.get(r.uid) for r in self.refs)

    def set_annots(self, i, lst, push=True):
        """페이지 i 의 주석 목록을 통째로 바꿈 (push=False 는 드래그 중 미리보기용 — 시작할 때 begin_annot_edit)"""
        if push:
            self._push()
        uid = self.refs[i].uid
        if lst:
            self.annots[uid] = list(lst)
        else:
            self.annots.pop(uid, None)
        self.annot_ver = next(PdfDoc._annot_seq) + 1000000
        return True

    def begin_annot_edit(self):
        self._push()

    def add_image_data(self, data):
        import hashlib
        key = hashlib.sha1(data).hexdigest()[:16]
        self.images.setdefault(key, data)
        return key

    def move_pages(self, rows, target):
        """rows 를 target 위치(현재 목록 기준 삽입 지점) 앞으로 옮김. 새 위치 목록 반환"""
        rows = sorted(set(r for r in rows if 0 <= r < len(self.refs)))
        if not rows:
            return None
        rowset = set(rows)
        moving = [self.refs[r] for r in rows]
        rest = [ref for k, ref in enumerate(self.refs) if k not in rowset]
        t = target - sum(1 for r in rows if r < target)
        t = max(0, min(t, len(rest)))
        new = rest[:t] + moving + rest[t:]
        if new == self.refs:
            return None
        self._push()
        self.refs = new
        self._changed()
        return list(range(t, t + len(moving)))

    def delete_pages(self, rows):
        rows = set(r for r in rows if 0 <= r < len(self.refs))
        if not rows:
            return False
        if len(rows) >= len(self.refs):
            raise ValueError("모든 페이지를 삭제할 수는 없습니다.")
        self._push()
        self.refs = [r for k, r in enumerate(self.refs) if k not in rows]
        self._changed()
        return True

    def rotate_pages(self, rows, delta):
        rows = [r for r in rows if 0 <= r < len(self.refs)]
        if not rows:
            return False
        self._push()
        for k in rows:
            ref = self.refs[k]
            self.refs[k] = ref._replace(rot=(ref.rot + delta) % 360)
        self._changed()
        return True

    def insert_refs(self, refs, at, annots_from=None):
        """다른 문서(탭)의 페이지나 새 파일의 페이지를 at 위치에 끼워넣음
        annots_from: 주석을 함께 복사해 올 원본 문서"""
        if not refs:
            return []
        old = refs
        refs = [r._replace(uid=next(_uids)) for r in refs]     # 복사해 온 페이지는 새 페이지
        copied = {}
        if annots_from is not None:
            for o, n in zip(old, refs):
                lst = annots_from.annots.get(o.uid)
                if lst:
                    copied[n.uid] = list(lst)
                    for a in lst:
                        if a.get("image_id") in annots_from.images:
                            self.images[a["image_id"]] = annots_from.images[a["image_id"]]
        for r in refs:
            self._add_source(r.src)
        at = max(0, min(at, len(self.refs)))
        self._push()
        self.refs = self.refs[:at] + refs + self.refs[at:]
        if copied:
            self.annots.update(copied)
            self.annot_ver = next(PdfDoc._annot_seq) + 1000000
        self._changed()
        return list(range(at, at + len(refs)))

    def insert_source(self, src, at, pages=None):
        src.load()
        idx = range(src.page_count) if pages is None else pages
        return self.insert_refs([new_ref(src, i) for i in idx], at)

    # ---------- 저장 / 내보내기 ----------
    def build_output(self, refs=None, numbering=None):
        """현재(또는 지정한) 페이지 목록으로 새 PDF 문서 객체를 만든다. (doc, 암호유지여부) 반환"""
        refs = list(self.refs if refs is None else refs)
        srcs = {r.src for r in refs}
        with LOCK:
            if len(srcs) == 1:
                src = next(iter(srcs))
                if src.doc.is_pdf:
                    # 한 파일 안에서의 순서 변경/삭제/회전 → select 사용 (책갈피·링크·양식 보존)
                    out = src.reopen()
                    out.select([r.index for r in refs])
                    for k, r in enumerate(refs):
                        if r.rot:
                            p = out[k]
                            p.set_rotation((p.rotation + r.rot) % 360)
                    self._write_all_annots(out, refs, numbering)
                    return out, bool(src.password)
            out = pymupdf.open()
            k = 0
            while k < len(refs):
                r = refs[k]
                j = k
                while j + 1 < len(refs) and refs[j + 1].src is r.src \
                        and refs[j + 1].index == refs[j].index + 1:
                    j += 1
                out.insert_pdf(r.src.as_pdf(), from_page=r.index, to_page=refs[j].index,
                               links=True, annots=True)
                k = j + 1
            for k, r in enumerate(refs):
                if r.rot:
                    p = out[k]
                    p.set_rotation((p.rotation + r.rot) % 360)
            # 책갈피 옮겨 붙이기
            pos = {}
            for k, r in enumerate(refs):
                pos.setdefault((r.src.id, r.index), k)
            toc = []
            for src in self.sources:
                if src.closed or not src.doc.is_pdf or src not in srcs:
                    continue
                for ent in src.doc.get_toc(simple=True):
                    k = pos.get((src.id, ent[2] - 1))
                    if k is not None:
                        toc.append([ent[0], ent[1], k + 1])
            if toc:
                try:
                    out.set_toc(_fix_toc_levels(toc))
                except Exception:
                    pass
            md = dict(self.primary.doc.metadata or {}) if self.primary and not self.primary.closed else {}
            try:
                out.set_metadata({k: v for k, v in md.items()
                                  if k in ("title", "author", "subject", "keywords", "creator")})
            except Exception:
                pass
            self._write_all_annots(out, refs, numbering)
        return out, False

    def _write_all_annots(self, out, refs, numbering=None):
        """numbering: 출력 페이지마다 (전체 문서에서의 번호, 전체 쪽수) — 한 쪽만 따로 만들 때 번호 유지용"""
        for k, r in enumerate(refs):
            lst = self.annots.get(r.uid, ())
            edits = [a for a in lst if a.get("type") == "textedit"]
            if edits:
                # 글자 고치기를 먼저: 원래 글자를 지울 때 위에 얹는 텍스트상자 등을 건드리지 않도록
                try:
                    with LOCK:
                        textedit.write_textedits(out[k], edits)
                except Exception:
                    import traceback
                    traceback.print_exc()
            reds = [a for a in lst if a.get("type") == "redact"]
            if reds:
                # 가림: 아래 글자·그림·선을 실제로 지우고 색 상자로 (되돌릴 수 없음)
                try:
                    with LOCK:
                        write_redactions(out[k], reds)
                except Exception:
                    import traceback
                    traceback.print_exc()
            for a in lst:
                if a.get("type") in ("textedit", "redact"):
                    continue
                try:
                    write_annot(out[k], a, self.images)
                except Exception:
                    import traceback
                    traceback.print_exc()
        if self.decor:
            name = os.path.splitext(os.path.basename(self.path or ""))[0]
            n = numbering[0][1] if numbering else len(refs)
            for kind in ("watermark", "header"):
                d = self.decor.get(kind)
                if not d:
                    continue
                pages = set(decor_pages(d, n))
                for k in range(len(refs)):
                    num = numbering[k][0] if numbering else k
                    if num not in pages:
                        continue
                    try:
                        if kind == "header":
                            write_header(out[k], d, num, n, name)
                        else:
                            write_watermark(out[k], d)
                    except Exception:
                        import traceback
                        traceback.print_exc()

    def save(self, path=None):
        """(같은 프로세스에서) 저장. 저장 후 다시 열어야 하는 경로를 돌려줌"""
        target = os.path.abspath(path or self.path)
        finalize_replace(self.write_temp(target), target)
        return target

    def _single_page_output(self, i):
        """페이지 i 하나만 담은 출력 문서 — 머리글의 {page}/{total} 이 전체 문서 기준이 되도록 번호를 맞춤"""
        return self.build_output([self.refs[i]], numbering=[(i, len(self.refs))])

    def write_temp(self, target, rows=None, garbage=1):
        """현재 페이지 목록을 target 옆 임시 파일로 저장하고 그 경로를 반환 (바꿔치기는 호출한 쪽에서)"""
        refs = None if rows is None else [self.refs[r] for r in rows]
        out, keep_enc = self.build_output(refs)
        if rows is not None:
            keep_enc = False          # 추출·분할로 만든 새 파일에는 암호를 걸지 않음 (화면에 안내함)
        try:
            return _write_temp(out, target, keep_encryption=keep_enc, garbage=garbage)
        finally:
            with LOCK:
                out.close()

    def export_pdf(self, rows, path):
        finalize_replace(self.write_temp(path, rows, garbage=3), path)

    # ---------- 작업 프로세스로 넘길 계획 ----------
    def plan(self, rows=None):
        """작업 프로세스가 같은 문서를 다시 만들 수 있도록 파일 경로·암호·페이지 목록만 담는다"""
        refs = self.refs if rows is None else [self.refs[r] for r in rows]
        srcs, idx = [], {}
        for s in [self.primary] + [r.src for r in refs] if self.primary else [r.src for r in refs]:
            if s is not None and s.id not in idx:
                idx[s.id] = len(srcs)
                srcs.append({"path": s.path, "password": s.password})
        annots = [self.annots.get(r.uid, []) for r in refs]
        used = {a.get("image_id") for lst in annots for a in lst if a.get("image_id")}
        return {"path": self.path, "sources": srcs,
                "refs": [(idx[r.src.id], r.index, r.rot) for r in refs],
                "annots": annots, "images": {k: v for k, v in self.images.items() if k in used},
                "decor": dict(self.decor)}

    @property
    def total_source_bytes(self):
        tot = 0
        for s in {r.src for r in self.refs}:
            try:
                tot += os.path.getsize(s.path)
            except OSError:
                pass
        return tot

    def page_pixmap(self, i, dpi, gray=False, extra_rot=0):
        r = self.refs[i]
        if self.annots.get(r.uid) or self.decor:
            # 저장 전 주석·머리글·워터마크까지 들어간 그림: 이 페이지만 임시 PDF로 만들어 렌더
            # (페이지 번호가 맞도록 전체 순서 기준으로 만든 뒤 그 페이지만 씀)
            out, _ = self.build_output([r]) if not self.decor else self._single_page_output(i)
            try:
                with LOCK:
                    mat = pymupdf.Matrix(dpi / 72.0, dpi / 72.0).prerotate(extra_rot % 360)
                    cs = pymupdf.csGRAY if gray else pymupdf.csRGB
                    pix = out[0].get_pixmap(matrix=mat, colorspace=cs, alpha=False, annots=True)
                    pix.set_dpi(int(dpi), int(dpi))
                return pix
            finally:
                with LOCK:
                    out.close()
        with LOCK:
            page = r.src.doc.load_page(r.index)
            mat = pymupdf.Matrix(dpi / 72.0, dpi / 72.0).prerotate((r.rot + extra_rot) % 360)
            cs = pymupdf.csGRAY if gray else pymupdf.csRGB
            pix = page.get_pixmap(matrix=mat, colorspace=cs, alpha=False, annots=True)
            pix.set_dpi(int(dpi), int(dpi))
        return pix


# ====================================================================== 주석 → PDF 기록
def _hex(c):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v * 255)))) for v in c)


def _esc(t):
    return (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")


def write_redactions(page, reds):
    """가림 영역의 내용을 지움 (호출하는 쪽이 LOCK). 글자는 지우고, 그림은 그 부분 픽셀을 지우고,
    선·도형은 영역에 완전히 덮인 것만 지운다 (표 테두리처럼 지나가는 긴 선은 남김)"""
    boxes = []
    for a in reds:
        r = pymupdf.Rect(a["rect"]).normalize()
        if r.is_empty:
            continue
        # cut: 실제로 지울 영역. 검색으로 만든 가림은 글줄 높이의 가운데만 (위아래 줄 글자는 남기도록)
        cut = pymupdf.Rect(a.get("cut") or r).normalize()
        page.add_redact_annot(cut, fill=False, cross_out=False)
        boxes.append((r, tuple(a.get("color", (0, 0, 0)))))
    kw = {"images": getattr(pymupdf, "PDF_REDACT_IMAGE_PIXELS", 2),
          "graphics": getattr(pymupdf, "PDF_REDACT_LINE_ART_REMOVE_IF_COVERED", 1)}
    try:
        page.apply_redactions(text=getattr(pymupdf, "PDF_REDACT_TEXT_REMOVE", 0), **kw)
    except TypeError:
        page.apply_redactions(**kw)
    for r, col in boxes:                      # 가린 자리는 색 상자로
        page.draw_rect(r, color=None, fill=col, overlay=True)


def write_annot(page, a, images):
    """주석 dict 를 PDF 페이지에 실제 주석(또는 도장 이미지)으로 기록. 좌표는 text(회전 전) 공간"""
    t = a["type"]
    if t == "measure":
        write_measure(page, a)
        return
    color = tuple(a.get("color", (1, 0, 0)))
    width = float(a.get("width", 1.5))
    op = float(a.get("opacity", 1.0))
    annot = None
    with LOCK:
        if t in ("highlight", "underline", "strike"):
            rects = [pymupdf.Rect(q) for q in a["quads"]]
            fn = {"highlight": page.add_highlight_annot, "underline": page.add_underline_annot,
                  "strike": page.add_strikeout_annot}[t]
            annot = fn(quads=rects)
            annot.set_colors(stroke=color)
        elif t == "note":
            annot = page.add_text_annot(pymupdf.Point(a["pos"]), a.get("text", ""), icon="Note")
            annot.set_colors(stroke=color)
        elif t == "text":
            # 텍스트 상자는 페이지 내용으로 기록 (한글 글꼴을 함께 넣어 어떤 뷰어에서도 똑같이 보이고, 검색·복사도 됨)
            fs = float(a.get("fontsize", 14))
            r = pymupdf.Rect(a["rect"])
            if a.get("frame"):
                page.draw_rect(r, color=color, width=width, overlay=True)
            css = (f"* {{font-family: sans-serif; font-size: {fs:g}pt; color: {_hex(color)}; "
                   f"line-height: 1.2; margin: 0; padding: 0;}}")
            inner = pymupdf.Rect(r.x0 + 2, r.y0 + 1, r.x1 - 2, r.y1 - 1)
            page.insert_htmlbox(inner, _esc(a.get("text", "")), css=css,
                                rotate=int(a.get("rot", page.rotation)) % 360, opacity=op)
            return
        elif t in ("rect", "ellipse"):
            r = pymupdf.Rect(a["rect"])
            annot = page.add_rect_annot(r) if t == "rect" else page.add_circle_annot(r)
            annot.set_border(width=width)
            fill = a.get("fill")
            annot.set_colors(stroke=color, fill=tuple(fill) if fill else None)
        elif t in ("line", "arrow"):
            annot = page.add_line_annot(pymupdf.Point(a["p1"]), pymupdf.Point(a["p2"]))
            annot.set_border(width=width)
            annot.set_colors(stroke=color, fill=color)
            if t == "arrow":
                annot.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW)
        elif t == "ink":
            annot = page.add_ink_annot([[tuple(p) for p in s] for s in a["strokes"]])
            annot.set_border(width=width)
            annot.set_colors(stroke=color)
        elif t == "image":
            data = images.get(a.get("image_id"))
            if data:
                page.insert_image(pymupdf.Rect(a["rect"]), stream=data, keep_proportion=False,
                                  rotate=int(a.get("rot", page.rotation)) % 360, overlay=True)
            return
        if annot is not None:
            if op < 1.0:
                annot.set_opacity(op)
            annot.set_info(title=a.get("author", "G-PDF"))
            annot.update()


# ====================================================================== 머리글·바닥글·워터마크
HEADER_SLOTS = ("tl", "tc", "tr", "bl", "bc", "br")


def decor_pages(d, n):
    """설정이 적용될 페이지 번호(0부터) 목록"""
    rng = (d.get("pages") or "").strip()
    try:
        pages = parse_ranges(rng, n) if rng else list(range(n))
    except ValueError:
        pages = list(range(n))
    if d.get("skip_first"):
        pages = [p for p in pages if p != 0]
    return pages


def header_text(tpl, k, n, name, start=1):
    import datetime
    num = k + int(start)
    try:
        return tpl.format(page=num, total=n + int(start) - 1, name=name,
                          date=datetime.date.today().strftime("%Y-%m-%d"))
    except (KeyError, IndexError, ValueError):
        return tpl


def header_boxes(w, h, d):
    """보이는 페이지(disp) 기준 머리글/바닥글 상자 [(자리, x0, y0, x1, y1, 정렬)]"""
    m = float(d.get("margin_mm", 10)) * 72 / 25.4
    fs = float(d.get("fontsize", 9))
    bh = fs * 1.6
    out = []
    for slot in HEADER_SLOTS:
        y0 = m if slot[0] == "t" else h - m - bh
        align = {"l": "left", "c": "center", "r": "right"}[slot[1]]
        out.append((slot, m, y0, w - m, y0 + bh, align))
    return out


def write_header(page, d, k, n, name):
    color = _hex(d.get("color", (0.2, 0.2, 0.2)))
    fs = float(d.get("fontsize", 9))
    dr = page.rect
    css = f"* {{font-family: sans-serif; font-size: {fs:g}pt; color: {color}; margin: 0; padding: 0;}}"
    with LOCK:
        for slot, x0, y0, x1, y1, align in header_boxes(dr.width, dr.height, d):
            tpl = (d.get("items") or {}).get(slot, "")
            if not tpl:
                continue
            text = header_text(tpl, k, n, name, d.get("start", 1))
            rect = pymupdf.Rect(x0, y0, x1, y1) * page.derotation_matrix
            page.insert_htmlbox(rect, f'<div style="text-align:{align}">{_esc(text)}</div>', css=css,
                                rotate=page.rotation)


def write_watermark(page, d):
    import math
    text = d.get("text", "")
    if not text:
        return
    fs = float(d.get("fontsize", 60))
    angle = float(d.get("angle", 45))
    W = max(200.0, fs * (len(text) * 0.75 + 1))
    H = fs * 1.5
    with LOCK:
        tmp = pymupdf.open()
        try:
            tp = tmp.new_page(width=W, height=H)
            tp.insert_htmlbox(tp.rect, f'<div style="text-align:center">{_esc(text)}</div>',
                              css=f"* {{font-family: sans-serif; font-size: {fs:g}pt; "
                                  f"color: {_hex(d.get('color', (0.8, 0, 0)))}; margin: 0;}}",
                              opacity=float(d.get("opacity", 0.2)))
            a = math.radians(angle)
            bw = W * abs(math.cos(a)) + H * abs(math.sin(a))
            bh = W * abs(math.sin(a)) + H * abs(math.cos(a))
            dr = page.rect
            cx, cy = dr.width / 2, dr.height / 2
            vis = pymupdf.Rect(cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2)
            page.show_pdf_page(vis * page.derotation_matrix, tmp, 0, rotate=angle + page.rotation,
                               overlay=not d.get("under"), keep_proportion=True)
        finally:
            tmp.close()


# ====================================================================== 측정 주석 → PDF
def measure_label_rect(a):
    """측정 라벨 위치(text 공간): 거리=선 가운데, 면적=무게중심, 둘레=마지막 점"""
    pts = a["points"]
    fs = float(a.get("fontsize", 9))
    if a["kind"] == "area":
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
    elif a["kind"] == "dist":
        cx, cy = (pts[0][0] + pts[-1][0]) / 2, (pts[0][1] + pts[-1][1]) / 2
    else:
        cx, cy = pts[-1]
    w = max(40.0, fs * 0.62 * len(a.get("label", "")) + 8)
    h = fs * 1.6
    return [cx - w / 2, cy - h - 2, cx + w / 2, cy - 2]


def write_measure(page, a):
    color = tuple(a.get("color", (0.1, 0.35, 0.9)))
    width = float(a.get("width", 1.2))
    pts = [pymupdf.Point(p) for p in a["points"]]
    with LOCK:
        if a["kind"] == "area":
            annot = page.add_polygon_annot(pts)
            annot.set_colors(stroke=color, fill=color)
            annot.set_opacity(0.35)
        elif a["kind"] == "dist":
            annot = page.add_line_annot(pts[0], pts[-1])
            annot.set_colors(stroke=color, fill=color)
            annot.set_line_ends(pymupdf.PDF_ANNOT_LE_BUTT, pymupdf.PDF_ANNOT_LE_BUTT)
        else:
            annot = page.add_polyline_annot(pts)
            annot.set_colors(stroke=color)
        annot.set_border(width=width)
        annot.set_info(title="G-PDF 측정", content=a.get("label", ""))
        annot.update()
        r = pymupdf.Rect(measure_label_rect(a))
        page.draw_rect(r, color=color, fill=(1, 1, 1), width=0.6, overlay=True)
        fs = float(a.get("fontsize", 9))
        page.insert_htmlbox(r, f'<div style="text-align:center">{_esc(a.get("label", ""))}</div>',
                            css=f"* {{font-family: sans-serif; font-size: {fs:g}pt; color: {_hex(color)};"
                                f" margin: 0; padding: 0;}}",
                            rotate=int(a.get("rot", page.rotation)) % 360)


# ====================================================================== 용량 줄이기
def job_compress(plan, out_path, dpi=150, quality=75, subset=True, gray=False):
    """이미지 해상도 낮추기 + 글꼴 서브셋 + 중복 정리. 반환: [(경로, 원래 크기, 줄인 크기)]"""
    d = doc_from_plan(plan)
    try:
        _tick("이미지 다시 압축 중…", 0)
        out, _ = d.build_output()
        try:
            with LOCK:
                if dpi:
                    out.rewrite_images(dpi_threshold=int(dpi * 1.3) + 1, dpi_target=int(dpi),
                                       quality=int(quality), set_to_gray=bool(gray))
                _check()
                if subset:
                    _tick("글꼴 줄이는 중…", 0)
                    try:
                        out.subset_fonts()
                    except Exception:
                        pass
                _check()
                _tick("저장 중…", 0)
                tmp = _write_temp(out, out_path, garbage=4)
        finally:
            with LOCK:
                out.close()
        finalize_replace(tmp, out_path)
        before = sum(os.path.getsize(s["path"]) for s in plan["sources"] if os.path.exists(s["path"]))
        _tick("완료")
        return [(out_path, before, os.path.getsize(out_path))]
    finally:
        d.close()


# ====================================================================== 단어 색인 (텍스트 선택용)
class WordIndex:
    """단어를 세로 12pt 칸으로 나눠 두고, 마우스 위치 근처 칸만 검사한다.
    글자가 수만 개인 도면 PDF에서도 드래그 선택이 끊기지 않게 하기 위함"""
    BIN = 12.0

    def __init__(self, words):
        self.words = words
        bins = {}
        for k, w in enumerate(words):
            for b in range(int(w[1] // self.BIN), int(w[3] // self.BIN) + 1):
                bins.setdefault(b, []).append(k)
        self.bins = bins
        self.keys = sorted(bins)

    def _best(self, cands, x, y):
        best, bestd = None, 1e18
        for k in cands:
            w = self.words[k]
            if w[0] <= x <= w[2] and w[1] <= y <= w[3]:
                return k, 0.0
            dx = max(w[0] - x, 0.0, x - w[2])
            dy = max(w[1] - y, 0.0, y - w[3])
            d = dx + dy * 4.0
            if d < bestd:
                best, bestd = k, d
        return best, bestd

    def at(self, x, y, strict):
        """(x, y) 위치의 단어 번호. strict 면 가까운 단어가 없을 때 None"""
        if not self.words:
            return None
        b = int(y // self.BIN)
        cands = []
        for bb in (b - 1, b, b + 1):
            cands.extend(self.bins.get(bb, ()))
        k, d = self._best(cands, x, y)
        if strict:
            return k if k is not None and d <= 6.0 else None
        if k is not None:
            return k
        # 근처에 없으면 가장 가까운 칸부터 넓혀 가며 찾음
        pos = bisect.bisect_left(self.keys, b)
        lo, hi = pos - 1, pos
        while lo >= 0 or hi < len(self.keys):
            ring = []
            if lo >= 0:
                ring.extend(self.bins[self.keys[lo]])
                lo -= 1
            if hi < len(self.keys):
                ring.extend(self.bins[self.keys[hi]])
                hi += 1
            k, d = self._best(ring, x, y)
            if k is not None:
                return k
        return None


# ====================================================================== 작업 프로세스 공용
_CHANNEL = None          # (진행 큐, 취소 이벤트) — procpool 이 작업 프로세스 시작 때 넣어 줌


def set_channel(q, ev):
    global _CHANNEL
    _CHANNEL = (q, ev)


def _tick(msg="", n=1):
    if _CHANNEL is not None:
        try:
            _CHANNEL[0].put((n, msg))
        except Exception:
            pass


def _check():
    if _CHANNEL is not None and _CHANNEL[1].is_set():
        raise Cancelled()


def doc_from_plan(plan):
    """PdfDoc.plan() 으로 만든 계획에서 문서를 다시 연다 (작업 프로세스 안)"""
    d = PdfDoc(None)
    d.path = plan["path"]
    srcs = []
    for info in plan["sources"]:
        src = Source(info["path"], info.get("password"))
        if src.needs_pass:
            src.close()
            raise ValueError(f"암호가 필요한 파일입니다: {os.path.basename(info['path'])}")
        src.load()
        d._add_source(src)
        srcs.append(src)
    d.primary = srcs[0] if srcs else None
    d.refs = [new_ref(srcs[a], b, c) for a, b, c in plan["refs"]]
    for r, lst in zip(d.refs, plan.get("annots") or []):
        if lst:
            d.annots[r.uid] = list(lst)
    d.images = dict(plan.get("images") or {})
    d.decor = dict(plan.get("decor") or {})
    d.saved_state = tuple(d.refs)
    return d


def open_for_batch(path, password=None):
    s = Source(path, password)
    if s.needs_pass:
        s.close()
        raise ValueError(f"암호가 필요한 파일입니다: {os.path.basename(path)}")
    s.load()
    return s


def chunks(items, n):
    """목록을 n 개의 연속 묶음으로 (작업 프로세스마다 하나씩)"""
    n = max(1, min(n, len(items)))
    k, m = divmod(len(items), n)
    out, start = [], 0
    for i in range(n):
        end = start + k + (1 if i < m else 0)
        out.append(items[start:end])
        start = end
    return [c for c in out if c]


def pad_pattern(pattern, width):
    """{n} {page} {last} 를 자릿수 맞춘 형식으로"""
    return re.sub(r"\{(n|page|last)\}", lambda m: "{%s:0%dd}" % (m.group(1), width), pattern)


def names_for_groups(doc_name, page_count, groups, folder, pattern, ext=".pdf"):
    """분할·이미지 저장 파일 이름을 미리 정해 둔다 (여러 프로세스가 같은 이름을 쓰지 않게)"""
    name = os.path.splitext(doc_name)[0]
    pat = pad_pattern(pattern, max(3, len(str(page_count))))
    taken = set()
    out = []
    for n, rows in enumerate(groups, 1):
        fn = pat.format(name=name, n=n, page=rows[0] + 1, last=rows[-1] + 1)
        out.append(unique_path(os.path.join(folder, safe_name(fn) + ext), taken))
    return out


# ====================================================================== 작업 함수 (작업 프로세스에서 실행)
def job_write_temp(plan, target):
    """저장: 임시 파일까지만 쓰고 경로 반환 (바꿔치기는 화면 쪽 프로세스가 원본 핸들을 닫은 뒤)"""
    d = doc_from_plan(plan)
    try:
        _tick("저장 중…", 0)
        tmp = d.write_temp(target, garbage=1)
        _tick("완료")
        return tmp
    finally:
        d.close()


def job_split(plan, groups):
    """groups: [(rows, 저장경로)] — 묶음마다 PDF 하나"""
    d = doc_from_plan(plan)
    outs = []
    try:
        for rows, path in groups:
            _check()
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            d.export_pdf(rows, path)
            outs.append(path)
            _tick(f"{os.path.basename(path)} 저장")
    finally:
        d.close()
    return outs


def save_page_image(pix, path, fmt, quality=90, dpi=150, gray=False):
    if fmt in ("jpg", "png"):
        with LOCK:
            if fmt == "jpg":
                pix.save(path, output="jpg", jpg_quality=int(quality))
            else:
                pix.save(path, output="png")
        return
    if HAS_PIL:
        with LOCK:
            im = _PILImage.frombytes("L" if gray else "RGB", (pix.width, pix.height), pix.samples)
        if fmt == "tif":
            im.save(path, format="TIFF", compression="tiff_lzw", dpi=(dpi, dpi))
        else:
            im.save(path, format="BMP", dpi=(dpi, dpi))
        return
    from PySide6.QtGui import QImage, QImageWriter          # Pillow 가 없을 때만
    with LOCK:
        qfmt = QImage.Format_Grayscale8 if gray else QImage.Format_RGB888
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, qfmt).copy()
    dpm = int(round(dpi / 0.0254))
    img.setDotsPerMeterX(dpm)
    img.setDotsPerMeterY(dpm)
    w = QImageWriter(path, b"tiff" if fmt == "tif" else b"bmp")
    if fmt == "tif":
        w.setCompression(1)
    if not w.write(img):
        raise RuntimeError(f"이미지를 저장하지 못했습니다: {w.errorString()}")


def job_images(plan, items, fmt, dpi, quality=90, gray=False):
    """items: [(페이지번호, 저장경로)]"""
    d = doc_from_plan(plan)
    outs = []
    try:
        for row, path in items:
            _check()
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            pix = d.page_pixmap(row, dpi, gray)
            save_page_image(pix, path, fmt, quality, dpi, gray)
            del pix
            outs.append(path)
            _tick(f"{row + 1}쪽 저장")
    finally:
        d.close()
    return outs


def job_multitif(plan, rows, path, dpi, gray=False):
    """여러 페이지 TIF 하나 — 한 장씩 파일에 이어 써서 메모리를 적게 씀"""
    if not HAS_PIL:
        raise RuntimeError("여러 페이지 TIF 저장에는 Pillow 가 필요합니다 (pip install pillow).")
    d = doc_from_plan(plan)
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w+b") as fh:
            tf = _PILTiff.AppendingTiffWriter(fh)
            for row in rows:
                _check()
                pix = d.page_pixmap(row, dpi, gray)
                with LOCK:
                    im = _PILImage.frombytes("L" if gray else "RGB", (pix.width, pix.height), pix.samples)
                del pix
                im.save(tf, format="TIFF", compression="tiff_lzw", dpi=(dpi, dpi))
                tf.newFrame()
                del im
                _tick(f"{row + 1}쪽 저장")
            tf.close()
            del tf
    except Cancelled:
        _remove_quiet(path)
        raise
    finally:
        d.close()
    return [path]


def job_merge(items, out_path, bookmarks=True):
    """items: [(경로, 암호)] → 하나의 PDF. 이미지 파일도 페이지로 들어감"""
    out = pymupdf.open()
    toc = []
    opened = []      # 저장이 끝날 때까지 원본을 열어 둔다 (MuPDF가 저장할 때 원본 내용을 읽음)
    try:
        for path, pw in items:
            _check()
            src = open_for_batch(path, pw)
            opened.append(src)
            with LOCK:
                start = out.page_count
                out.insert_pdf(src.as_pdf(), links=True, annots=True)
                sub = src.doc.get_toc(simple=True) if src.doc.is_pdf else []
            base = 1
            if bookmarks:
                toc.append([1, os.path.splitext(os.path.basename(path))[0], start + 1])
                base = 2
            for lvl, title, pno in sub:
                toc.append([lvl + base - 1, title, pno + start])
            _tick(f"{os.path.basename(path)} 합침")
        _check()
        if toc:
            with LOCK:
                try:
                    out.set_toc(_fix_toc_levels(toc))
                except Exception:
                    pass
        _tick("파일로 저장 중…", 0)
        _save_doc(out, out_path)
        _tick("완료")
    finally:
        with LOCK:
            out.close()
        for s in opened:
            s.close()
    return [out_path]


def _paper_rect(size_key, orient, img_w, img_h):
    pw, ph = PAPERS[size_key]
    if orient == "landscape" or (orient == "auto" and img_w > img_h):
        pw, ph = ph, pw
    return pymupdf.Rect(0, 0, pw, ph)


def _add_image(out, path, paper, orient, margin, keep):
    """keep: 저장이 끝날 때까지 열어 둘 문서 목록 (여기에 추가됨)"""
    if ext_of(path) == ".webp":
        data, ftype = _webp_to_png(path), "png"
    else:
        with open(path, "rb") as f:
            data = f.read()
        ftype = ext_of(path).lstrip(".")
    with LOCK:
        img = pymupdf.open(stream=data, filetype=ftype)
        keep.append(img)
        if True:
            for pg in range(img.page_count):
                src_rect = img[pg].rect
                if paper == "original":
                    prect = pymupdf.Rect(0, 0, src_rect.width + 2 * margin, src_rect.height + 2 * margin)
                else:
                    prect = _paper_rect(paper, orient, src_rect.width, src_rect.height)
                page = out.new_page(width=prect.width, height=prect.height)
                box = pymupdf.Rect(margin, margin, prect.width - margin, prect.height - margin)
                s = 1.0 if paper == "original" else min(box.width / src_rect.width, box.height / src_rect.height)
                w, h = src_rect.width * s, src_rect.height * s
                x = box.x0 + (box.width - w) / 2
                y = box.y0 + (box.height - h) / 2
                target = pymupdf.Rect(x, y, x + w, y + h)
                if img.page_count == 1:
                    page.insert_image(target, stream=data)      # 원본 압축(JPG 등) 그대로
                else:
                    pdfimg = pymupdf.open("pdf", img.convert_to_pdf(from_page=pg, to_page=pg))
                    page.show_pdf_page(target, pdfimg, 0)
                    keep.append(pdfimg)


def job_images_to_one_pdf(paths, out_path, paper="original", orient="auto", margin_mm=0.0):
    margin = margin_mm * 72.0 / 25.4
    out = pymupdf.open()
    keep = []
    try:
        for p in paths:
            _check()
            _add_image(out, p, paper, orient, margin, keep)
            _tick(f"{os.path.basename(p)} 넣음")
        _tick("파일로 저장 중…", 0)
        _save_doc(out, out_path)
    finally:
        with LOCK:
            out.close()
            for k in keep:
                k.close()
    return [out_path]


def job_images_to_each_pdf(items, paper="original", orient="auto", margin_mm=0.0):
    """items: [(이미지 경로, 저장할 PDF 경로)]"""
    margin = margin_mm * 72.0 / 25.4
    outs = []
    for p, dst in items:
        _check()
        out = pymupdf.open()
        keep = []
        try:
            _add_image(out, p, paper, orient, margin, keep)
            os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
            _save_doc(out, dst)
            outs.append(dst)
        finally:
            with LOCK:
                out.close()
                for k in keep:
                    k.close()
        _tick(f"{os.path.basename(p)} 변환")
    return outs

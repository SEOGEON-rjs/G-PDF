# -*- coding: utf-8 -*-
"""
OCR — 스캔한 PDF에 보이지 않는 글자층을 넣어 검색·복사·선택이 되게 한다.

엔진
- windows : Windows 10/11 내장 OCR (Windows.Media.Ocr). 한국어 Windows에는 한국어 인식기가 기본으로 들어 있다.
            필요한 것: pip install winrt-runtime winrt-Windows.Media.Ocr … (수 MB, requirements.txt 에 포함)
- rapidocr: PaddleOCR PP-OCRv5 한국어 모델을 ONNX 로 돌린다. 설치가 크다(약 100MB) 대신 정확도가 더 높은 편.
            필요한 것: pip install rapidocr onnxruntime  + 처음 한 번 모델 내려받기(약 20MB)

처리 순서 (작업 프로세스 안에서)
  출력 문서 만들기 → 페이지마다 300dpi로 조각(타일) 렌더 → 인식 → 단어 상자 위치에 투명 글자(render_mode=3) 삽입
  → 글꼴 서브셋 → 새 파일로 저장

이 모듈은 작업 프로세스에서 import 되므로 Qt 를 import 하지 않는다.
"""
import importlib.util
import os
import sys

import pymupdf

import engine as E
from engine import LOCK, _check, _tick

LANGS = [("ko", "한국어 (영문·숫자 포함)"), ("en", "영어")]
ENGINES = [("auto", "자동 (Windows 내장 OCR 우선)"),
           ("windows", "Windows 내장 OCR"),
           ("rapidocr", "RapidOCR (PaddleOCR 한국어 모델)")]

WIN_PACKAGES = ("winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Globalization "
                "winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams "
                "winrt-Windows.Foundation winrt-Windows.Foundation.Collections")
RAPID_PACKAGES = "rapidocr onnxruntime"
WIN_LANG_CMD = 'Add-WindowsCapability -Online -Name "Language.OCR~~~ko-KR~0.0.1.0"'
_WIN_TAGS = {"ko": "ko", "en": "en-US"}

TEXT_FONT = "GPDFocr"
MIN_EXISTING_CHARS = 10        # 이보다 글자가 많으면 '이미 글자가 있는 페이지'로 본다


def model_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, "G-PDF", "ocr_models")
    os.makedirs(d, exist_ok=True)
    return d


def _has(mod):
    try:
        return importlib.util.find_spec(mod) is not None
    except Exception:
        return False


# ====================================================================== 엔진 상태 확인
def probe():
    """어떤 엔진을 쓸 수 있는지 (작업 프로세스에서 실행: 화면 쪽 COM 설정과 부딪히지 않게)
    반환 {"windows": {...}, "rapidocr": {...}}  각 값: ok, note, langs"""
    out = {}
    # --- Windows 내장
    w = {"ok": False, "langs": [], "note": ""}
    if sys.platform != "win32":
        w["note"] = "Windows에서만 쓸 수 있습니다."
    elif not _has("winrt.windows.media.ocr"):
        w["note"] = "필요한 구성요소가 없습니다. install_requirements.bat 을 다시 실행하세요."
    else:
        try:
            OcrEngine, Language = _win_import()[:2]
            w["langs"] = [l.language_tag for l in OcrEngine.available_recognizer_languages]
            w["ok"] = bool(w["langs"])
            w["note"] = "설치된 인식 언어: " + (", ".join(w["langs"]) or "없음")
        except Exception as e:
            w["note"] = f"Windows OCR을 불러오지 못했습니다: {e}"
    out["windows"] = w
    # --- RapidOCR
    r = {"ok": False, "langs": ["ko", "en"], "note": ""}
    if "__compiled__" in globals() and not _has("rapidocr"):
        r["note"] = "설치판에는 들어 있지 않습니다 (크기 때문에). Windows 내장 OCR을 쓰세요."
    elif not (_has("rapidocr") and _has("onnxruntime")):
        r["note"] = "설치되어 있지 않습니다 (install_ocr_rapid.bat, 약 100MB)."
    else:
        r["ok"] = True
        r["note"] = ("한국어 모델 준비됨" if _rapid_model_ready()
                     else "처음 쓸 때 한국어 모델(약 20MB)을 인터넷에서 내려받습니다.")
    out["rapidocr"] = r
    return out


def lang_ok(status, engine_id, lang):
    """status: probe() 결과. (쓸 수 있는지, 실제 쓸 엔진 id, 안내문)"""
    w, r = status.get("windows", {}), status.get("rapidocr", {})
    win_lang = any(t.lower().startswith(_WIN_TAGS[lang][:2]) for t in w.get("langs", []))
    if engine_id == "auto":
        if w.get("ok") and win_lang:
            return True, "windows", "Windows 내장 OCR을 씁니다."
        if r.get("ok"):
            return True, "rapidocr", "RapidOCR을 씁니다. " + r.get("note", "")
        return False, "", _no_engine_text(w, lang)
    if engine_id == "windows":
        if not w.get("ok"):
            return False, "", w.get("note", "")
        if not win_lang:
            return False, "", ("Windows에 이 언어의 OCR 인식기가 없습니다. 관리자 PowerShell에서 다음을 실행하세요:\n"
                               + (WIN_LANG_CMD if lang == "ko" else WIN_LANG_CMD.replace("ko-KR", "en-US")))
        return True, "windows", w.get("note", "")
    if not r.get("ok"):
        return False, "", r.get("note", "")
    return True, "rapidocr", r.get("note", "")


def _no_engine_text(w, lang):
    if sys.platform == "win32" and w.get("ok"):
        return ("Windows에 한국어 OCR 인식기가 없습니다. 관리자 PowerShell에서 다음을 실행하거나 "
                "RapidOCR을 설치하세요:\n" + WIN_LANG_CMD)
    return "쓸 수 있는 OCR 엔진이 없습니다. " + (w.get("note") or "")


# ====================================================================== Windows 내장 OCR
def _win_import():
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    return OcrEngine, Language, SoftwareBitmap, BitmapPixelFormat


class WinOcr:
    name = "Windows 내장 OCR"

    def __init__(self, lang):
        try:                                   # 작업 스레드에서 불릴 수도 있으므로 MTA 로
            from winrt.runtime import ApartmentType, init_apartment
            init_apartment(ApartmentType.MULTI_THREADED)
        except Exception:
            pass
        OcrEngine, Language, self.SoftwareBitmap, self.Fmt = _win_import()
        tag = _WIN_TAGS.get(lang, lang)
        eng = OcrEngine.try_create_from_language(Language(tag))
        if eng is None:
            for l in OcrEngine.available_recognizer_languages:
                if l.language_tag.lower().startswith(tag[:2]):
                    eng = OcrEngine.try_create_from_language(Language(l.language_tag))
                    break
        if eng is None:
            raise RuntimeError("Windows에 이 언어의 OCR 인식기가 없습니다.\n관리자 PowerShell에서 실행: " + WIN_LANG_CMD)
        self.eng = eng
        try:
            md = int(OcrEngine.max_image_dimension)
        except Exception:
            md = 0
        self.max_dim = max(1000, min(md or 4000, 4000))

    def _bitmap(self, data, w, h):
        try:
            return self.SoftwareBitmap.create_copy_from_buffer(data, self.Fmt.RGBA8, w, h)
        except TypeError:                      # 예전 pywinrt: IBuffer 가 필요
            from winrt.windows.storage.streams import DataWriter
            dw = DataWriter()
            dw.write_bytes(bytearray(data))
            return self.SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), self.Fmt.RGBA8, w, h)

    def recognize(self, pix):
        """pix: RGB Pixmap → [(x0, y0, x1, y1, 글자)] 픽셀 좌표"""
        with LOCK:
            rgba = pymupdf.Pixmap(pix, 1)
            data, w, h = bytes(rgba.samples), rgba.width, rgba.height
            del rgba
        op = self.eng.recognize_async(self._bitmap(data, w, h))
        if hasattr(op, "get"):
            res = op.get()
        else:                                  # pywinrt 2.x
            import asyncio

            async def _aw():
                return await op
            res = asyncio.run(_aw())
        out = []
        for line in res.lines:
            for wd in line.words:
                b = wd.bounding_rect
                out.append((b.x, b.y, b.x + b.width, b.y + b.height, wd.text))
        return out


# ====================================================================== RapidOCR (PaddleOCR 모델)
_RAPID_KO_FILE = "korean_PP-OCRv5_rec_mobile"


def _rapid_model_ready():
    try:
        return any(_RAPID_KO_FILE in f for f in os.listdir(model_dir()))
    except OSError:
        return False


class RapidOcr:
    name = "RapidOCR"

    def __init__(self, lang):
        from rapidocr import LangDet, LangRec, ModelType, OCRVersion, RapidOCR
        # 검출 모델은 긴 변 2000px 안팎에서 가장 잘 찾는다 (더 크게 주면 작은 글자를 놓침) → 2000px 조각으로 나눔
        params = {"Global.log_level": "error", "Global.return_word_box": True,
                  "Global.max_side_len": 2000, "Global.model_root_dir": model_dir()}
        if lang == "ko":
            if not _rapid_model_ready():
                _tick("한국어 OCR 모델 내려받는 중… (처음 한 번)", 0)
            params.update({"Det.lang_type": LangDet.CH, "Det.ocr_version": OCRVersion.PPOCRV5,
                           "Det.model_type": ModelType.MOBILE, "Rec.lang_type": LangRec.KOREAN,
                           "Rec.ocr_version": OCRVersion.PPOCRV5, "Rec.model_type": ModelType.MOBILE})
        else:
            params.pop("Global.model_root_dir")   # 영어는 패키지에 들어 있는 다국어 모델을 그대로 씀
        self.eng = RapidOCR(params=params)
        self.max_dim = 2000
        self._warm = False

    def recognize(self, pix):
        import numpy as np
        with LOCK:
            w, h = pix.width, pix.height
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(h, w, pix.n)[:, :, :3].copy()
        try:
            r = self.eng(img)
        except Exception as e:
            if not self._warm and "download" in str(e).lower():
                raise RuntimeError("OCR 모델을 내려받지 못했습니다. 인터넷 연결(modelscope.cn)을 확인하거나 "
                                   "Windows 내장 OCR을 쓰세요.\n" + str(e))
            raise
        self._warm = True
        out = []
        if r is None or not getattr(r, "txts", None):
            return out
        words = getattr(r, "word_results", None)
        if words:
            for line in words:
                for item in line:
                    t, _score, quad = item[0], item[1], item[2]
                    xs = [p[0] for p in quad]
                    ys = [p[1] for p in quad]
                    out.append((min(xs), min(ys), max(xs), max(ys), t))
            return out
        for t, quad in zip(r.txts, r.boxes):       # 단어 상자가 없으면 줄 단위로
            xs = [p[0] for p in quad]
            ys = [p[1] for p in quad]
            out.extend(_split_line(min(xs), min(ys), max(xs), max(ys), t))
        return out


def _split_line(x0, y0, x1, y1, text):
    """줄 상자를 띄어쓰기 기준으로 나눠 단어 상자로 (글자 수 비례)"""
    parts = text.split()
    if len(parts) <= 1:
        return [(x0, y0, x1, y1, text)]
    total = sum(len(p) for p in parts) + len(parts) - 1
    unit = (x1 - x0) / max(total, 1)
    out, x = [], x0
    for p in parts:
        out.append((x, y0, x + unit * len(p), y1, p))
        x += unit * (len(p) + 1)
    return out


def make_engine(engine_id, lang):
    if engine_id == "windows":
        return WinOcr(lang)
    if engine_id == "rapidocr":
        return RapidOcr(lang)
    # 자동
    if sys.platform == "win32" and _has("winrt.windows.media.ocr"):
        try:
            return WinOcr(lang)
        except Exception:
            pass
    if _has("rapidocr") and _has("onnxruntime"):
        return RapidOcr(lang)
    raise RuntimeError("쓸 수 있는 OCR 엔진이 없습니다.")


# ====================================================================== 페이지 인식
def page_has_text(page, min_chars=MIN_EXISTING_CHARS):
    with LOCK:
        t = page.get_text("text")
    return len("".join(t.split())) >= min_chars


def _tiles(w, h, size, overlap):
    """화면 좌표(pt) 기준 조각 목록: (조각, 남길 영역) — 겹친 부분의 단어는 한 조각에서만 남긴다"""
    if w <= size and h <= size:
        return [(pymupdf.Rect(0, 0, w, h), pymupdf.Rect(0, 0, w, h))]
    step = size - overlap
    xs = list(range(0, max(1, int(w - overlap)), int(step))) or [0]
    ys = list(range(0, max(1, int(h - overlap)), int(step))) or [0]
    half = overlap / 2
    out = []
    for y in ys:
        for x in xs:
            t = pymupdf.Rect(x, y, min(x + size, w), min(y + size, h))
            keep = pymupdf.Rect(t.x0 + (half if t.x0 > 0 else 0), t.y0 + (half if t.y0 > 0 else 0),
                                t.x1 - (half if t.x1 < w else 0), t.y1 - (half if t.y1 < h else 0))
            out.append((t, keep))
    return out


def recognize_page(eng, page, dpi):
    """페이지를 조각내 렌더해 인식 → [(x0, y0, x1, y1, 글자)] 화면 좌표(pt, 회전 적용)"""
    zoom = dpi / 72.0
    with LOCK:
        disp = page.rect
    size_pt = eng.max_dim / zoom
    words = []
    for tile, keep in _tiles(disp.width, disp.height, size_pt, 72.0):   # 겹침 1인치
        _check()
        with LOCK:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=tile + (disp.x0, disp.y0, disp.x0, disp.y0),
                                  colorspace=pymupdf.csRGB, alpha=False, annots=False)
        if pix.width < 8 or pix.height < 8:
            continue
        for x0, y0, x1, y1, t in eng.recognize(pix):
            t = (t or "").strip()
            if not t:
                continue
            r = pymupdf.Rect(tile.x0 + x0 / zoom, tile.y0 + y0 / zoom, tile.x0 + x1 / zoom, tile.y0 + y1 / zoom)
            cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
            if keep.x0 <= cx < keep.x1 + 0.01 and keep.y0 <= cy < keep.y1 + 0.01:
                words.append((r.x0, r.y0, r.x1, r.y1, t))
        del pix
    return words


_FONT = None


def _font():
    global _FONT
    if _FONT is None:
        _FONT = pymupdf.Font("cjk")            # 한글·한자·영문이 모두 있는 MuPDF 내장 글꼴 (저장 때 쓴 글자만 남김)
    return _FONT


def add_text_layer(page, words):
    """단어 상자마다 보이지 않는 글자를 넣는다. 상자 길이에 맞게 글자를 늘이거나 줄인다.
    세로로 긴 상자(도면의 세로 글씨)는 아래→위 방향 글자로 넣는다"""
    if not words:
        return 0
    f = _font()
    n = 0
    with LOCK:
        page.insert_font(fontname=TEXT_FONT, fontbuffer=f.buffer)
        rot = page.rotation % 360
        derot = page.derotation_matrix
        ox, oy = page.rect.x0, page.rect.y0
        for x0, y0, x1, y1, t in words:
            w, h = x1 - x0, y1 - y0
            if w <= 0.5 or h <= 0.5:
                continue
            vertical = h > 1.5 * w and len(t) >= 2
            length, thick = (h, w) if vertical else (w, h)
            fs = max(1.0, thick * 0.8)
            tl = f.text_length(t, fontsize=fs)
            if tl <= 0:
                continue
            sx = max(0.05, min(length / tl, 20.0))
            if vertical:
                pd = pymupdf.Point(ox + x1 - 0.22 * w, oy + y1)
            else:
                pd = pymupdf.Point(ox + x0, oy + y1 - 0.22 * h)
            pt = pd * derot
            tot = (rot + (90 if vertical else 0)) % 360
            R = pymupdf.Matrix(-tot)
            M = (~R) * pymupdf.Matrix(sx, 1) * R if tot else pymupdf.Matrix(sx, 1)
            try:
                # 뒤에 띄어쓰기를 붙여야 글자 추출·검색 때 옆 단어와 붙지 않는다 (폭 맞춤은 단어만 기준)
                page.insert_text(pt, t + " ", fontsize=fs, fontname=TEXT_FONT, render_mode=3,
                                 rotate=tot, morph=(pt, M))
                n += 1
            except Exception:
                pass
    return n


# ====================================================================== 작업 함수
def job_ocr(plan, rows, engine_id, lang, dpi, out_path, skip_text=True):
    """반환: [(저장 경로, {"pages": 인식한 쪽수, "words": 단어 수, "skipped": 건너뛴 쪽수, "engine": 이름})]"""
    d = E.doc_from_plan(plan)
    try:
        _tick("OCR 엔진 준비 중…", 0)
        eng = make_engine(engine_id, lang)
        _check()
        out, _ = d.build_output()
        stats = {"pages": 0, "words": 0, "skipped": 0, "engine": eng.name}
        try:
            for row in rows:
                _check()
                with LOCK:
                    page = out[row]
                if skip_text and page_has_text(page):
                    stats["skipped"] += 1
                    _tick(f"{row + 1}쪽 건너뜀 (이미 글자 있음)")
                    continue
                words = recognize_page(eng, page, dpi)
                stats["words"] += add_text_layer(page, words)
                stats["pages"] += 1
                _tick(f"{row + 1}쪽 인식 — 단어 {len(words)}개")
            _check()
            _tick("저장 중…", 0)
            with LOCK:
                if stats["words"]:
                    try:
                        out.subset_fonts()
                    except Exception:
                        pass
            tmp = E._write_temp(out, out_path, garbage=3)
        finally:
            with LOCK:
                out.close()
        E.finalize_replace(tmp, out_path)
        return [(out_path, stats)]
    finally:
        d.close()


# ====================================================================== 스캔 문서 알아보기 (화면 쪽에서 호출)
def looks_scanned(pdfdoc, sample=3):
    """앞쪽 몇 페이지에 글자가 거의 없고 그림만 있으면 스캔 문서로 본다"""
    refs = pdfdoc.refs[:sample]
    if not refs:
        return False
    try:
        with LOCK:
            for r in refs:
                page = r.src.doc.load_page(r.index)
                if len("".join(page.get_text("text").split())) >= MIN_EXISTING_CHARS:
                    return False
                if not page.get_images(full=False):
                    return False
        return True
    except Exception:
        return False

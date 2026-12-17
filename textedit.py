# -*- coding: utf-8 -*-
"""
텍스트 직접 편집 — 원래 글자를 지우고 같은 자리에 새 글자를 쓴다.

편집 단위 '조각(segment)': 한 줄 안에서 글자가 이어진 덩어리.
  - 글자 사이가 글자 크기만큼 넘게 벌어지거나, 사이에 세로 선(표 칸막이)이 지나가면 다른 조각으로 나눈다.
  - 그래서 표의 칸마다 따로 고칠 수 있다.

저장할 때 (write_textedits)
  1. 고친 조각의 원래 글자만 지운다 (redaction: 그림·선은 그대로, 채우기 없음)
  2. 원래 기준선·방향·크기·색으로 새 글자를 쓴다
  3. 글꼴: 원본 글꼴에 필요한 글자가 다 있으면 그대로, 없으면 비슷한 시스템 글꼴(맑은 고딕·바탕 등)

주석과 같은 목록(PdfDoc.annots)에 type="textedit" 으로 들어가므로 실행 취소·저장 흐름을 그대로 쓴다.
좌표는 모두 text 공간(회전하지 않은 페이지 좌표).
이 모듈은 작업 프로세스에서도 import 되므로 Qt 를 import 하지 않는다.
"""
import math
import os
import sys

import pymupdf

_SEG_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES
MAX_DRAWINGS_FOR_TABLES = 20000


# ====================================================================== 조각 찾기
def _vertical_lines(page):
    """표 칸막이 후보: 거의 세로인 선분 (x, y0, y1)"""
    out = []
    try:
        paths = page.get_drawings()
    except Exception:
        return out
    if len(paths) > MAX_DRAWINGS_FOR_TABLES:
        return out
    for p in paths:
        for it in p.get("items", []):
            if it[0] == "l":
                a, b = it[1], it[2]
                if abs(a.x - b.x) < 0.8 and abs(a.y - b.y) > 2:
                    out.append((a.x, min(a.y, b.y), max(a.y, b.y)))
            elif it[0] == "re":
                r = it[1]
                if r.width < 1.5 and r.height > 2:          # 가는 사각형으로 그린 선
                    out.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
                elif r.height > 2:
                    out.append((r.x0, r.y0, r.y1))
                    out.append((r.x1, r.y0, r.y1))
    return out


def _crossed(vlines, x0, x1, y0, y1):
    for x, a, b in vlines:
        if x0 - 0.5 <= x <= x1 + 0.5 and a <= y1 and b >= y0:
            return True
    return False


def _hex_color(c):
    return [((c >> 16) & 255) / 255.0, ((c >> 8) & 255) / 255.0, (c & 255) / 255.0]


def segments(page):
    """페이지의 편집 조각 목록. 각 조각 dict:
    text, bbox[4], font, size, color[3], flags, origin[2], dir[2], line_bbox[4]"""
    raw = page.get_text("rawdict", flags=_SEG_FLAGS)
    vlines = None
    out = []
    for b in raw.get("blocks", []):
        for l in b.get("lines", []):
            dx, dy = l["dir"]
            horiz = abs(dx) > 0.99
            cur = None
            prev_box = None
            for s in l["spans"]:
                for ch in s["chars"]:
                    c = ch["c"]
                    bb = pymupdf.Rect(ch["bbox"])
                    o = ch["origin"]
                    pos = o[0] * dx + o[1] * dy
                    if cur is not None:
                        gap = pos - cur["_end"]
                        split = gap > s["size"] * 1.0
                        vis_gap = (bb.x0 - prev_box.x1) if (horiz and prev_box is not None) else 0
                        if not split and horiz and not c.isspace() and vis_gap > s["size"] * 0.15:
                            if vlines is None:
                                vlines = _vertical_lines(page)
                            if vlines and _crossed(vlines, prev_box.x1, bb.x0, bb.y0 + bb.height * 0.3,
                                                   bb.y1 - bb.height * 0.3):
                                split = True
                        if split:
                            out.append(cur)
                            cur = None
                        elif gap > s["size"] * 0.2 and not cur["text"].endswith(" ") and c != " ":
                            cur["text"] += " "
                    if cur is None:
                        if c.isspace():
                            continue
                        cur = {"text": "", "bbox": pymupdf.Rect(bb), "font": s["font"], "size": s["size"],
                               "color": _hex_color(s["color"]), "flags": s["flags"], "origin": list(o),
                               "dir": [dx, dy], "line_bbox": list(l["bbox"]), "_end": pos}
                    cur["text"] += c
                    if not c.isspace():
                        cur["bbox"] |= bb
                        prev_box = bb
                    adv = (bb.x1 - bb.x0) if abs(dx) >= abs(dy) else (bb.y1 - bb.y0)
                    cur["_end"] = pos + adv
                if cur is None:
                    prev_box = None
            if cur is not None:
                out.append(cur)
    res = []
    for s in out:
        s["text"] = s["text"].replace("\xa0", " ").rstrip()
        if s["text"]:
            s.pop("_end", None)
            s["bbox"] = list(s["bbox"])
            res.append(s)
    return res


def segment_at(segs, x, y, tol=2.0):
    """점(text 공간) 아래 조각. 여러 개면 가장 작은 것"""
    best = None
    for s in segs:
        r = pymupdf.Rect(s["bbox"])
        r = pymupdf.Rect(r.x0 - tol, r.y0 - tol, r.x1 + tol, r.y1 + tol)
        if r.contains(pymupdf.Point(x, y)):
            area = r.width * r.height
            if best is None or area < best[0]:
                best = (area, s)
    return best[1] if best else None


def segments_in(segs, rect):
    """사각형(text 공간)에 걸친 조각들을 읽는 순서로 (같은 방향 조각만)"""
    rect = pymupdf.Rect(rect)
    hit = [s for s in segs if pymupdf.Rect(s["bbox"]).intersects(rect)]
    if not hit:
        return []
    d0 = hit[0]["dir"]
    hit = [s for s in hit if abs(s["dir"][0] - d0[0]) < 0.01 and abs(s["dir"][1] - d0[1]) < 0.01]
    # 줄 방향의 수직축(아래쪽)으로 정렬, 같은 줄이면 줄 방향으로
    nx, ny = -d0[1], d0[0]
    hit.sort(key=lambda s: (round((s["origin"][0] * nx + s["origin"][1] * ny) / 2.0),
                            s["origin"][0] * d0[0] + s["origin"][1] * d0[1]))
    return hit


def make_edit(segs_sel, new_text=None):
    """조각 하나 이상 → 편집 dict (주석 목록에 들어감).
    줄마다 원래 기준선·크기·글꼴·색을 따로 기억한다 (제목+본문을 함께 골라도 크기가 섞이지 않게)"""
    first = segs_sel[0]
    nx, ny = -first["dir"][1], first["dir"][0]
    groups, cur_key = [], None
    for s in segs_sel:
        k = round((s["origin"][0] * nx + s["origin"][1] * ny) / 2.0)
        if cur_key is None or k != cur_key:
            groups.append([])
        cur_key = k
        groups[-1].append(s)
    lines, metas = [], []
    for g in groups:
        lines.append(" ".join(x["text"] for x in g))
        h = g[0]
        metas.append({"origin": list(h["origin"]), "size": h["size"], "font": h["font"],
                      "flags": h["flags"], "color": list(h["color"])})
    orig = "\n".join(lines)
    if len(metas) > 1:          # 늘어난 줄의 간격: 마지막 두 줄 사이 거리
        a, b = metas[-2]["origin"], metas[-1]["origin"]
        gap = abs((b[0] - a[0]) * nx + (b[1] - a[1]) * ny) or metas[-1]["size"] * 1.25
    else:
        gap = first["size"] * 1.25
    union = pymupdf.Rect(first["bbox"])
    for s in segs_sel[1:]:
        union |= pymupdf.Rect(s["bbox"])
    return {"type": "textedit", "rect": list(union), "segs": [list(s["bbox"]) for s in segs_sel],
            "orig": orig, "text": orig if new_text is None else new_text,
            "font": first["font"], "flags": first["flags"], "size": first["size"],
            "color": list(first["color"]), "origin": list(first["origin"]), "dir": list(first["dir"]),
            "gap": gap, "lines": metas, "bg": [1, 1, 1]}


def line_layout(e):
    """새 글자 줄마다 (글자, 기준선 x, y, 크기, 글꼴 이름, flags, 색)
    원래 있던 줄 수까지는 그 줄의 자리·모양, 넘치는 줄은 마지막 줄 아래로 같은 간격"""
    d = e.get("dir", [1, 0])
    nx, ny = -d[1], d[0]
    metas = e.get("lines") or [{"origin": e["origin"], "size": e["size"], "font": e.get("font", ""),
                                "flags": e.get("flags", 0), "color": e.get("color", [0, 0, 0])}]
    gap = float(e.get("gap") or metas[-1]["size"] * 1.25)
    out = []
    for i, line in enumerate((e.get("text") or "").split("\n")):
        if i < len(metas):
            m = metas[i]
            x, y = m["origin"]
        else:
            m = metas[-1]
            extra = i - len(metas) + 1
            x = m["origin"][0] + nx * gap * extra
            y = m["origin"][1] + ny * gap * extra
        col = e.get("color") if e.get("color_set") else m.get("color", e.get("color", [0, 0, 0]))
        out.append((line, x, y, float(m["size"]), m.get("font", ""), m.get("flags", 0), col))
    return out


def background_color(page, rect):
    """조각 주변의 바탕색 (미리보기에서 원래 글자를 가릴 색). 테두리 한 줄의 가장 흔한 색"""
    try:
        r = pymupdf.Rect(rect)
        r = pymupdf.Rect(r.x0 - 1.5, r.y0 - 1.5, r.x1 + 1.5, r.y1 + 1.5) & page.rect
        pix = page.get_pixmap(matrix=pymupdf.Matrix(1, 1), clip=r, alpha=False, annots=False)
        w, h, n, s = pix.width, pix.height, pix.n, pix.samples
        if w < 2 or h < 2:
            return [1, 1, 1]
        counts = {}
        pts = [(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)] + \
              [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)]
        for x, y in pts:
            i = (y * w + x) * n
            k = (s[i] // 8, s[i + 1] // 8, s[i + 2] // 8)
            counts[k] = counts.get(k, 0) + 1
        k = max(counts, key=counts.get)
        return [min(1.0, (v * 8 + 4) / 255.0) for v in k]
    except Exception:
        return [1, 1, 1]


# ====================================================================== 글꼴 고르기
def _font_dirs():
    if sys.platform == "win32":
        win = os.environ.get("WINDIR", r"C:\Windows")
        local = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts")
        return [os.path.join(win, "Fonts"), local]
    return ["/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.fonts"),
            "/System/Library/Fonts", "/Library/Fonts"]


# (스타일, 굵게) → 후보 파일 (앞쪽 우선). ttc 는 첫 번째 글꼴을 씀
_SYSTEM = {
    ("sans", False): ["malgun.ttf", "NanumGothic.ttf", "NotoSansKR-Regular.otf", "NotoSansCJK-Regular.ttc", "gulim.ttc"],
    ("sans", True): ["malgunbd.ttf", "NanumGothicBold.ttf", "NotoSansKR-Bold.otf", "NotoSansCJK-Bold.ttc", "malgun.ttf"],
    ("serif", False): ["batang.ttc", "NanumMyeongjo.ttf", "NotoSerifKR-Regular.otf", "NotoSerifCJK-Regular.ttc", "malgun.ttf"],
    ("serif", True): ["batang.ttc", "NanumMyeongjoBold.ttf", "NotoSerifKR-Bold.otf", "NotoSerifCJK-Bold.ttc", "malgunbd.ttf"],
    ("mono", False): ["gulim.ttc", "D2Coding.ttf", "NotoSansMonoCJK-Regular.ttc", "NotoSansCJK-Regular.ttc", "malgun.ttf"],
    ("mono", True): ["gulim.ttc", "D2CodingBold.ttf", "NotoSansCJK-Bold.ttc", "malgunbd.ttf"],
}
_BASE14 = {("sans", False): "helv", ("sans", True): "hebo", ("serif", False): "tiro", ("serif", True): "tibo",
           ("mono", False): "cour", ("mono", True): "cobo"}
_FILE_CACHE = {}
_LATIN_FONTS = ("arial", "helvetica", "times", "courier", "liberation", "calibri", "cambria", "verdana",
                "tahoma", "segoe", "georgia", "garamond", "dejavu", "symbol")


def style_of(fontname, flags=0):
    n = (fontname or "").lower()
    if any(k in n for k in ("mono", "courier", "consol", "coding", "gulimche", "굴림체", "dotum che")):
        st = "mono"
    elif any(k in n for k in ("serif", "batang", "myeongjo", "myungjo", "명조", "바탕", "times", "mincho",
                              "song", "roman", "georgia", "garamond", "hymjre", "smjre")) and "sans" not in n:
        st = "serif"
    else:
        st = "sans"
    bold = bool(flags & 16) or any(k in n for k in ("bold", "black", "heavy", "bd", "굵은"))
    return st, bold


def _find_file(name):
    if name in _FILE_CACHE:
        return _FILE_CACHE[name]
    found = None
    for d in _font_dirs():
        if not os.path.isdir(d):
            continue
        p = os.path.join(d, name)
        if os.path.isfile(p):
            found = p
            break
        for root, _, files in os.walk(d):
            if name in files:
                found = os.path.join(root, name)
                break
        if found:
            break
    _FILE_CACHE[name] = found
    return found


def _covers(font, text):
    try:
        return all(font.has_glyph(ord(c)) for c in text if not c.isspace())
    except Exception:
        return False


def _page_font_buffer(page, fontname):
    """페이지에 들어 있는 같은 이름의 글꼴 바이트 (없으면 None)"""
    doc = page.parent
    want = (fontname or "").split("+")[-1]
    for f in page.get_fonts(full=True):
        xref, ext, base = f[0], f[1], f[3]
        if base.split("+")[-1] != want or ext in ("n/a", ""):
            continue
        try:
            info = doc.extract_font(xref)
            buf = info[3] if len(info) > 3 else b""
            if buf:
                return bytes(buf)
        except Exception:
            pass
    return None


def resolve_font(page, fontname, flags, text):
    """새 글자를 쓸 글꼴 → (설명, kind, 값)
    kind: "buffer"(값=bytes) / "file"(값=경로) / "base14"(값=이름)"""
    text = text or ""
    buf = _page_font_buffer(page, fontname) if page is not None else None
    if buf:
        try:
            f = pymupdf.Font(fontbuffer=buf)
            if _covers(f, text):
                return f"원본 글꼴 ({fontname.split('+')[-1]})", "buffer", buf
        except Exception:
            pass
    st, bold = style_of(fontname, flags)
    latin_font = any(k in (fontname or "").lower() for k in _LATIN_FONTS)
    if latin_font and all(ord(c) < 256 for c in text):
        return f"기본 글꼴 ({_BASE14[(st, bold)]})", "base14", _BASE14[(st, bold)]
    for name in _SYSTEM[(st, bold)]:
        p = _find_file(name)
        if p:
            try:
                f = pymupdf.Font(fontfile=p)
                if _covers(f, text):
                    return f"대체 글꼴 ({os.path.splitext(name)[0]})", "file", p
            except Exception:
                pass
    return "대체 글꼴 (내장 한글)", "buffer", pymupdf.Font("cjk").buffer


def _font_obj(kind, val):
    if kind == "buffer":
        return pymupdf.Font(fontbuffer=val)
    if kind == "file":
        return pymupdf.Font(fontfile=val)
    return pymupdf.Font(val)


# ====================================================================== 저장할 때 쓰기
def _angle(d):
    """text 공간 방향 벡터 → insert_text 회전 각(도, 반시계)"""
    return math.degrees(math.atan2(-d[1], d[0]))


def write_textedits(page, edits):
    """한 페이지의 편집들을 실제 PDF에 반영 (호출하는 쪽이 LOCK 을 잡는다)"""
    if not edits:
        return
    # 1) 원래 글자 지우기 — 위아래 줄을 건드리지 않게 높이 가운데 부분만 표시
    for e in edits:
        for b in e.get("segs") or [e["rect"]]:
            r = pymupdf.Rect(b)
            dx, dy = e.get("dir", (1, 0))
            if abs(dx) >= abs(dy):
                m = r.height * 0.25
                r = pymupdf.Rect(r.x0 + 0.2, r.y0 + m, r.x1 - 0.2, r.y1 - m)
            else:
                m = r.width * 0.25
                r = pymupdf.Rect(r.x0 + m, r.y0 + 0.2, r.x1 - m, r.y1 - 0.2)
            page.add_redact_annot(r, fill=False, cross_out=False)
    try:
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=getattr(pymupdf, "PDF_REDACT_LINE_ART_NONE", 0),
                              text=getattr(pymupdf, "PDF_REDACT_TEXT_REMOVE", 0))
    except TypeError:                     # 예전 PyMuPDF: text 인자 없음
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=getattr(pymupdf, "PDF_REDACT_LINE_ART_NONE", 0))
    # 2) 새 글자 쓰기 (줄마다 원래 줄의 자리·크기·글꼴)
    aliases = {}
    for e in edits:
        if not (e.get("text") or "").strip():
            continue
        ang = _angle(e.get("dir", [1, 0]))
        for line, x, y, size, fontname, flags, color in line_layout(e):
            if not line.strip():
                continue
            _, kind, val = resolve_font(page, fontname, flags, line)
            key = (kind, val if kind != "buffer" else hash(val))
            if key not in aliases:
                alias = val if kind == "base14" else f"GTE{len(aliases)}"
                if kind == "buffer":
                    page.insert_font(fontname=alias, fontbuffer=val)
                elif kind == "file":
                    page.insert_font(fontname=alias, fontfile=val)
                aliases[key] = alias
            pt = pymupdf.Point(x, y)
            kw = {"morph": (pt, pymupdf.Matrix(ang))} if abs(ang) > 0.01 else {}
            page.insert_text(pt, line, fontsize=size, fontname=aliases[key], color=tuple(color), **kw)

# -*- coding: utf-8 -*-
"""
두 PDF 비교 (개정 전·후 문서/도면)

결과는 새 PDF 한 개:
  1쪽~ : 요약 — 파일 이름, 색 설명, 쪽마다 바뀐 곳 수, 글자 차이(지운 말 / 새로 쓴 말)
  이후 : 쪽마다 겹쳐 그린 그림
         - 검정: 두 판에 다 있는 것 / 빨강: 이전 판에만 있는 것(지워짐) / 파랑: 새 판에만 있는 것(추가)
         - 바뀐 곳마다 보라색 상자와 번호

처리 순서
  1) job_compare_pages: 쪽 묶음마다 작업 프로세스에서 두 쪽을 회색조로 렌더 → 겹친 그림, 바뀐 곳 상자, 글자 차이
     → 임시 PDF + 통계 반환
  2) job_compare_assemble: 요약 쪽을 만들고 임시 PDF들을 이어 붙여 저장, 책갈피 달기

Pillow 가 필요하다 (requirements.txt 에 있음).
이 모듈은 작업 프로세스에서 import 되므로 Qt 를 import 하지 않는다.
"""
import datetime
import difflib
import html
import os
import tempfile

import pymupdf

import engine as E
from engine import LOCK, _check, _tick

try:
    from PIL import Image, ImageChops, ImageFilter
    HAS_PIL = True
except Exception:          # pragma: no cover
    HAS_PIL = False

C_BOX = (0.62, 0.0, 0.78)          # 바뀐 곳 상자 (보라)
CELL = 6                           # 바뀐 곳 찾기 칸 크기 (픽셀)
DIFF_LEVEL = 70                    # 회색 값 차이가 이보다 크면 다른 픽셀
MIN_CELLS = 2                      # 이보다 작은 덩어리는 잡티로 봄


def plan_for_file(path, password=None):
    """열지 않은 파일의 작업 계획 (모든 쪽)"""
    with LOCK:
        d = pymupdf.open(path)
        try:
            if d.needs_pass and not (password and d.authenticate(password)):
                raise ValueError(f"암호가 필요한 파일입니다: {os.path.basename(path)}")
            n = d.page_count
        finally:
            d.close()
    return {"path": os.path.abspath(path), "sources": [{"path": os.path.abspath(path), "password": password}],
            "refs": [(0, i, 0) for i in range(n)], "annots": [], "images": {}, "decor": {}}


def pair_pages(n_old, n_new, offset=0):
    """쪽 짝짓기: 새 쪽 = 이전 쪽 + offset. 짝이 없는 쪽은 None 과 짝"""
    pairs = []
    for i in range(n_old):
        j = i + offset
        pairs.append((i, j if 0 <= j < n_new else None))
    used = {j for _, j in pairs if j is not None}
    for j in range(n_new):
        if j not in used:
            pairs.append((None, j))
    pairs.sort(key=lambda p: (p[1] if p[1] is not None else p[0] - offset + 0.5))
    return pairs


# ---------------------------------------------------------------- 그림 비교
def _gray(d, i, dpi):
    pix = d.page_pixmap(i, dpi, gray=True)
    with LOCK:
        im = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    return im


def _fit_to(im, size):
    """크기가 조금 다르면 늘려 맞추고, 많이 다르면 흰 바탕 왼쪽 위에 놓음"""
    if im.size == size:
        return im
    w, h = im.size
    W, H = size
    if abs(w / h - W / H) < 0.02:
        return im.resize(size, Image.BILINEAR)
    out = Image.new("L", size, 255)
    out.paste(im.crop((0, 0, min(w, W), min(h, H))), (0, 0))
    return out


def overlay(old, new):
    """빨강=이전에만, 파랑=새 것에만, 검정=둘 다"""
    return Image.merge("RGB", (new, ImageChops.darker(old, new), old))


def change_boxes(old, new):
    """바뀐 곳을 묶은 사각형 목록 (픽셀 좌표). 가까운 변경은 하나로 묶음"""
    diff = ImageChops.difference(old, new).point(lambda v: 255 if v > DIFF_LEVEL else 0)
    W, H = diff.size
    gw, gh = max(1, W // CELL), max(1, H // CELL)
    grid = diff.resize((gw, gh), Image.BOX).point(lambda v: 255 if v > 8 else 0)
    grid = grid.filter(ImageFilter.MaxFilter(5))           # 이웃 칸까지 묶기
    data = grid.load()
    seen = bytearray(gw * gh)
    boxes = []
    for y in range(gh):
        for x in range(gw):
            if data[x, y] == 0 or seen[y * gw + x]:
                continue
            stack = [(x, y)]
            seen[y * gw + x] = 1
            x0 = x1 = x
            y0 = y1 = y
            n = 0
            while stack:
                cx, cy = stack.pop()
                n += 1
                x0, x1, y0, y1 = min(x0, cx), max(x1, cx), min(y0, cy), max(y1, cy)
                for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                    if 0 <= nx < gw and 0 <= ny < gh and not seen[ny * gw + nx] and data[nx, ny]:
                        seen[ny * gw + nx] = 1
                        stack.append((nx, ny))
            if n >= MIN_CELLS + 24:          # MaxFilter 로 불어난 만큼(5x5) 빼고 생각
                boxes.append((x0 * CELL, y0 * CELL, (x1 + 1) * CELL, (y1 + 1) * CELL))
    boxes.sort(key=lambda b: (b[1] // 40, b[0]))
    return boxes


# ---------------------------------------------------------------- 글자 비교
def _page_words(d, i):
    """읽는 순서(위→아래, 왼쪽→오른쪽)의 단어. 고친 줄이 내용 끝에 붙어 있어도 제자리에서 비교되도록"""
    try:
        with LOCK:
            pg = d.source_page(i)
            if pg is None:
                return []
            ws = pg.get_text("words")
        ws.sort(key=lambda w: (round(((w[1] + w[3]) / 2) / 4.0), w[0]))
        return [w[4] for w in ws]
    except Exception:
        return []


def text_changes(old_words, new_words, limit=60):
    """[(종류, 이전 글, 새 글)] 종류: 바뀜/지움/추가"""
    sm = difflib.SequenceMatcher(a=old_words, b=new_words, autojunk=False)
    out = []
    for op, a0, a1, b0, b1 in sm.get_opcodes():
        if op == "equal":
            continue
        a = " ".join(old_words[a0:a1])
        b = " ".join(new_words[b0:b1])
        kind = {"replace": "바뀜", "delete": "지움", "insert": "추가"}[op]
        out.append((kind, a, b))
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------- 작업 함수
def job_compare_pages(plan_old, plan_new, pairs, dpi=150, text_diff=True, boxes_on=True):
    """pairs: [(이전 쪽|None, 새 쪽|None)] → (임시 PDF 경로, [쪽 통계])"""
    if not HAS_PIL:
        raise RuntimeError("비교에는 Pillow 가 필요합니다 (pip install pillow).")
    da = E.doc_from_plan(plan_old)
    db = E.doc_from_plan(plan_new)
    out = pymupdf.open()
    stats = []
    try:
        zoom = dpi / 72.0
        for ia, ib in pairs:
            _check()
            a = _gray(da, ia, dpi) if ia is not None else None
            b = _gray(db, ib, dpi) if ib is not None else None
            size = (b or a).size
            a = _fit_to(a, size) if a is not None else Image.new("L", size, 255)
            b = _fit_to(b, size) if b is not None else Image.new("L", size, 255)
            boxes = change_boxes(a, b) if (ia is not None and ib is not None) else \
                ([(0, 0, size[0], size[1])] if ImageChops.difference(a, b).getbbox() else [])
            img = overlay(a, b)
            del a
            import io
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=False)
            del img, b
            wpt, hpt = size[0] / zoom, size[1] / zoom
            with LOCK:
                pg = out.new_page(width=wpt, height=hpt)
                pg.insert_image(pg.rect, stream=buf.getvalue())
                if boxes_on:
                    for k, (x0, y0, x1, y1) in enumerate(boxes, 1):
                        r = pymupdf.Rect(x0 / zoom - 2, y0 / zoom - 2, x1 / zoom + 2, y1 / zoom + 2) & pg.rect
                        pg.draw_rect(r, color=C_BOX, width=1.2)
                        fs = max(6.0, min(10.0, hpt / 80))
                        tw = pymupdf.get_text_length(str(k), fontname="helv", fontsize=fs)
                        top = max(0.0, r.y0 - fs * 1.3)
                        lab = pymupdf.Rect(r.x0, top, r.x0 + tw + fs * 0.8, top + fs * 1.3)
                        pg.draw_rect(lab, color=None, fill=C_BOX)
                        pg.insert_text((lab.x0 + fs * 0.4, lab.y1 - fs * 0.3), str(k), fontsize=fs,
                                       color=(1, 1, 1), fontname="helv")
            changes = []
            if text_diff and ia is not None and ib is not None:
                changes = text_changes(_page_words(da, ia), _page_words(db, ib))
            stats.append({"old": ia, "new": ib, "boxes": len(boxes), "text": changes})
            _tick(f"{(ib if ib is not None else ia) + 1}쪽 비교 — 바뀐 곳 {len(boxes)}")
        fd, tmp = tempfile.mkstemp(prefix="gpdf_cmp_", suffix=".pdf")
        os.close(fd)
        with LOCK:
            out.save(tmp, garbage=1, deflate=True)
        return tmp, stats
    finally:
        with LOCK:
            out.close()
        da.close()
        db.close()


def _report_html(name_old, name_new, stats, dpi):
    esc = html.escape
    n_changed = sum(1 for s in stats if s["boxes"] or s["text"])
    rows = []
    for k, s in enumerate(stats, 1):
        po = "-" if s["old"] is None else s["old"] + 1
        pn = "-" if s["new"] is None else s["new"] + 1
        note = "새로 생긴 쪽" if s["old"] is None else ("없어진 쪽" if s["new"] is None else "")
        mark = "같음" if not (s["boxes"] or s["text"]) else f"바뀐 곳 {s['boxes']}"
        rows.append(f"<tr><td>{k}</td><td>{po}</td><td>{pn}</td><td>{esc(mark)}</td>"
                    f"<td>{len(s['text'])}</td><td>{esc(note)}</td></tr>")
    details = []
    for k, s in enumerate(stats, 1):
        if not s["text"]:
            continue
        items = []
        for kind, a, b in s["text"]:
            if kind == "바뀜":
                items.append(f"<li><span class='del'>{esc(a)}</span> → <span class='ins'>{esc(b)}</span></li>")
            elif kind == "지움":
                items.append(f"<li>지움: <span class='del'>{esc(a)}</span></li>")
            else:
                items.append(f"<li>추가: <span class='ins'>{esc(b)}</span></li>")
        pn = s["new"] + 1 if s["new"] is not None else s["old"] + 1
        details.append(f"<h3>비교 {k}쪽 (새 판 {pn}쪽)</h3><ul>{''.join(items)}</ul>")
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    return f"""
<style>
body {{ font-size: 10pt; color: #222; font-family: sans-serif; }}
h1 {{ font-size: 18pt; margin: 0 0 6pt 0; }}
h3 {{ font-size: 11pt; margin: 10pt 0 3pt 0; color: #333; }}
table {{ border-collapse: collapse; width: 100%; }}
td, th {{ border: 0.5pt solid #999; padding: 2pt 5pt; font-size: 9pt; text-align: center; }}
th {{ background: #eee; }}
.del {{ color: #c00000; text-decoration: line-through; }}
.ins {{ color: #0040d0; font-weight: bold; }}
.k {{ font-weight: bold; }}
li {{ margin: 1pt 0; }}
</style>
<h1>PDF 비교 결과</h1>
<p><span class='k'>이전 판</span>: {esc(name_old)}<br><span class='k'>새 판</span>: {esc(name_new)}<br>
비교한 때: {now} · 해상도 {dpi}dpi · 바뀐 쪽 {n_changed} / {len(stats)}</p>
<p>그림 색: <b>검정</b> 두 판에 다 있음 · <span style='color:#d00000'><b>빨강</b></span> 이전 판에만 있음(지워짐) ·
<span style='color:#0030e0'><b>파랑</b></span> 새 판에만 있음(추가) · <span style='color:#9e00c7'><b>보라 상자</b></span> 바뀐 곳</p>
<table><tr><th>비교 쪽</th><th>이전 쪽</th><th>새 쪽</th><th>그림</th><th>글자 차이</th><th>비고</th></tr>
{''.join(rows)}</table>
{''.join(details) if details else '<p>글자 차이 없음 (또는 글자가 없는 스캔 문서)</p>'}
"""


def _story_pdf(html_text):
    """HTML을 A4 여러 쪽 PDF 바이트로"""
    import io
    buf = io.BytesIO()
    story = pymupdf.Story(html=html_text)
    writer = pymupdf.DocumentWriter(buf)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (42, 42, -42, -42)
    more = 1
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    return buf.getvalue()


def job_compare_assemble(parts, name_old, name_new, out_path, dpi=150):
    """parts: [(임시 PDF, 통계)] → 요약 + 비교 쪽을 한 파일로"""
    stats = [s for _, st in parts for s in st]
    _tick("요약 쪽 만드는 중…", 0)
    try:
        with LOCK:
            out = pymupdf.open("pdf", _story_pdf(_report_html(name_old, name_new, stats, dpi)))
        n_report = out.page_count
        toc = [[1, "비교 요약", 1]]
        k = 0
        for tmp, st in parts:
            _check()
            with LOCK:
                src = pymupdf.open(tmp)
                out.insert_pdf(src)
                src.close()
            for s in st:
                k += 1
                pn = s["new"] + 1 if s["new"] is not None else None
                po = s["old"] + 1 if s["old"] is not None else None
                title = f"{k}. 이전 {po or '-'}쪽 ↔ 새 {pn or '-'}쪽" + \
                        (" (같음)" if not (s["boxes"] or s["text"]) else f" — 바뀐 곳 {s['boxes']}")
                toc.append([1, title, n_report + k])
        with LOCK:
            out.set_toc(toc)
            out.set_metadata({"title": f"PDF 비교 — {name_old} / {name_new}", "creator": "G-PDF"})
            tmp_out = E._write_temp(out, out_path, garbage=3)
            out.close()
        E.finalize_replace(tmp_out, out_path)
    finally:
        for tmp, _ in parts:
            E._remove_quiet(tmp)
    _tick("완료")
    changed = sum(1 for s in stats if s["boxes"] or s["text"])
    return [(out_path, {"pages": len(stats), "changed": changed, "report_pages": n_report})]

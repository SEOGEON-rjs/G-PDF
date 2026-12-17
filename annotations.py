# -*- coding: utf-8 -*-
"""
주석 그리기·고르기·옮기기 (화면용)

주석은 dict 하나로 표현하고 좌표는 페이지의 text 공간(회전 전 PDF 좌표, pt)에 둔다.
화면에서는 페이지 아이템에 text→item 변환을 걸고 text 좌표 그대로 그린다
→ 페이지 회전·보기 회전과 상관없이 같은 코드로 그리고, 저장할 때도 같은 좌표를 쓴다.

종류(type)
  highlight / underline / strike : quads [[x0,y0,x1,y1], ...]
  note   : pos [x, y], text
  text   : rect, text, fontsize, frame, rot
  rect / ellipse : rect, fill
  line / arrow   : p1, p2
  ink    : strokes [[[x, y], ...], ...]
  image  : rect, image_id, rot
  measure: kind(dist/area/perim), points, label, fontsize
  redact : rect, color — 가림(저장할 때 아래 내용을 실제로 지움)
  textedit: 원래 글자 고치기 (textedit.make_edit) — segs, orig, text, origin, dir, size, gap, bg, font
            화면에서는 고친 내용을 실제로 반영한 페이지를 렌더해 보여 줌 (저장본과 같은 모양)
공통: color [r,g,b] (0~1), width(pt), opacity
"""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF, QTransform

NOTE_SIZE = 20.0
MARKUP = ("highlight", "underline", "strike")
BOXED = ("text", "rect", "ellipse", "image", "redact")       # 모서리 손잡이로 크기 조절


def qcolor(c, alpha=1.0):
    q = QColor.fromRgbF(float(c[0]), float(c[1]), float(c[2]))
    q.setAlphaF(max(0.0, min(1.0, alpha)))
    return q


def transform_for(geom):
    m11, m12, m21, m22, dx, dy = geom.text_to_item_affine()
    return QTransform(m11, m12, m21, m22, dx, dy)


def norm_rect(r):
    x0, y0, x1, y1 = r
    return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]


# ---------------------------------------------------------------- 영역
def bbox(a):
    t = a["type"]
    if t == "measure":
        pts = a["points"]
        lr = measure_label_rect(a)
        return [min([p[0] for p in pts] + [lr[0]]), min([p[1] for p in pts] + [lr[1]]),
                max([p[0] for p in pts] + [lr[2]]), max([p[1] for p in pts] + [lr[3]])]
    if t in MARKUP:
        qs = a["quads"]
        return [min(q[0] for q in qs), min(q[1] for q in qs), max(q[2] for q in qs), max(q[3] for q in qs)]
    if t == "note":
        x, y = a["pos"]
        return [x, y, x + NOTE_SIZE, y + NOTE_SIZE]
    if t in ("line", "arrow"):
        (x1, y1), (x2, y2) = a["p1"], a["p2"]
        return norm_rect([x1, y1, x2, y2])
    if t == "ink":
        pts = [p for s in a["strokes"] for p in s]
        return [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
    if t == "textedit":
        return textedit_bbox(a)
    return norm_rect(a["rect"])


def textedit_bbox(a):
    """고친 글자가 차지할 대략의 영역 (원래 영역 + 길어진 만큼)"""
    x0, y0, x1, y1 = a["rect"]
    lines = (a.get("text") or "").split("\n")
    olines = (a.get("orig") or "").split("\n")
    olen = max((len(l) for l in olines), default=1) or 1
    nlen = max((len(l) for l in lines), default=0)
    dx, dy = a.get("dir", (1, 0))
    gap = float(a.get("gap") or a.get("size", 10) * 1.25)
    extra_lines = max(0, len(lines) - len(olines)) * gap
    if abs(dx) >= abs(dy):
        ext = max(0.0, (x1 - x0) * (nlen / olen - 1))
        x1 = x1 + ext if dx > 0 else x1
        x0 = x0 - ext if dx < 0 else x0
        y1 += extra_lines
    else:
        ext = max(0.0, (y1 - y0) * (nlen / olen - 1))
        y0 = y0 - ext if dy < 0 else y0
        y1 = y1 + ext if dy > 0 else y1
        x1 += extra_lines
    return [x0, y0, x1, y1]


# ---------------------------------------------------------------- 그리기
def _arrow_head(p, x1, y1, x2, y2, w, color):
    ang = math.atan2(y2 - y1, x2 - x1)
    size = max(6.0, w * 4.0)
    a1, a2 = ang + math.radians(150), ang - math.radians(150)
    poly = QPolygonF([QPointF(x2, y2),
                      QPointF(x2 + size * math.cos(a1), y2 + size * math.sin(a1)),
                      QPointF(x2 + size * math.cos(a2), y2 + size * math.sin(a2))])
    p.setBrush(color)
    p.setPen(Qt.NoPen)
    p.drawPolygon(poly)


def _rotated_box(p, rect, rot, draw):
    """text 공간 rect 안에 rot(PDF 반시계 각도)만큼 돌린 좌표계를 만들어 draw(w, h) 호출"""
    x0, y0, x1, y1 = norm_rect(rect)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = x1 - x0, y1 - y0
    rot = int(rot) % 360
    if rot in (90, 270):
        w, h = h, w
    p.save()
    p.translate(cx, cy)
    p.rotate(-rot)                       # PDF 는 반시계, Qt(아래로 +y)는 시계 방향이 +
    p.translate(-w / 2, -h / 2)
    draw(w, h)
    p.restore()


def paint_measure(p, a, px):
    c = a.get("color", (0.1, 0.35, 0.9))
    col = qcolor(c, 1.0)
    w = float(a.get("width", 1.2))
    pts = [QPointF(*pt) for pt in a["points"]]
    p.save()
    pen = QPen(col, w)
    pen.setCapStyle(Qt.FlatCap)
    p.setPen(pen)
    kind = a["kind"]
    if kind == "area" and len(pts) >= 3:
        p.setBrush(qcolor(c, 0.25))
        p.drawPolygon(QPolygonF(pts))
    elif len(pts) >= 2:
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF(pts))
        if kind == "dist":                                  # 양 끝 눈금
            (x1, y1), (x2, y2) = a["points"][0], a["points"][-1]
            d = math.hypot(x2 - x1, y2 - y1) or 1
            nx, ny = -(y2 - y1) / d * 5, (x2 - x1) / d * 5
            for (x, y) in ((x1, y1), (x2, y2)):
                p.drawLine(QPointF(x - nx, y - ny), QPointF(x + nx, y + ny))
    p.setPen(QPen(col, max(0.6, 1.5 * px)))
    p.setBrush(col)
    for q in pts:
        p.drawEllipse(q, 1.6, 1.6)
    label = a.get("label", "")
    if label:
        x0, y0, x1, y1 = measure_label_rect(a)

        def draw(bw, bh):
            p.setPen(QPen(col, 0.6))
            p.setBrush(QColor(255, 255, 255, 235))
            p.drawRoundedRect(QRectF(0, 0, bw, bh), 2, 2)
            fs = float(a.get("fontsize", 9))
            k = fs / 100.0
            f = QFont()
            f.setPixelSize(100)
            f.setBold(True)
            p.setFont(f)
            p.setPen(col)
            p.save()
            p.scale(k, k)
            p.drawText(QRectF(0, 0, bw / k, bh / k), Qt.AlignCenter, label)
            p.restore()
        _rotated_box(p, [x0, y0, x1, y1], a.get("rot", 0), draw)
    p.restore()


def measure_label_rect(a):
    pts = a["points"]
    fs = float(a.get("fontsize", 9))
    if a["kind"] == "area" and len(pts) >= 3:
        cx = sum(q[0] for q in pts) / len(pts)
        cy = sum(q[1] for q in pts) / len(pts)
    elif a["kind"] == "dist":
        cx, cy = (pts[0][0] + pts[-1][0]) / 2, (pts[0][1] + pts[-1][1]) / 2
    else:
        cx, cy = pts[-1]
    w = max(40.0, fs * 0.62 * len(a.get("label", "")) + 8)
    h = fs * 1.6
    return [cx - w / 2, cy - h - 2, cx + w / 2, cy - 2]


def measure_values(points, kind):
    """(길이 pt, 면적 pt²) — 면적은 신발끈 공식"""
    length = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))
    if kind == "area" and len(points) >= 3:
        length += math.hypot(points[0][0] - points[-1][0], points[0][1] - points[-1][1])
        s = 0.0
        for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
            s += x1 * y2 - x2 * y1
        return length, abs(s) / 2
    return length, 0.0


def paint(p, a, images, px, selected=False):
    """p: text 좌표계로 맞춰 둔 QPainter, px: 화면 1픽셀의 pt 크기"""
    t = a["type"]
    if t == "measure":
        paint_measure(p, a, px)
        if selected:
            paint_selection(p, a, px)
        return
    if t == "textedit":
        # 고친 글자는 페이지 그림 자체에 반영되어 나오므로(engine._patched_page) 여기서는 선택 표시만
        if selected:
            paint_selection(p, a, px)
        return
    c = a.get("color", (1, 0, 0))
    w = float(a.get("width", 1.5))
    op = float(a.get("opacity", 1.0))
    col = qcolor(c, op)
    p.save()
    if t == "highlight":
        p.setCompositionMode(QPainter.CompositionMode_Multiply)
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(c, 1.0))
        for q in a["quads"]:
            p.drawRect(QRectF(q[0], q[1], q[2] - q[0], q[3] - q[1]))
    elif t in ("underline", "strike"):
        for q in a["quads"]:
            hgt = q[3] - q[1]
            lw = max(0.8, hgt * 0.08)
            y = q[3] - lw if t == "underline" else (q[1] + q[3]) / 2
            p.setPen(QPen(col, lw))
            p.drawLine(QPointF(q[0], y), QPointF(q[2], y))
    elif t == "note":
        x, y = a["pos"]
        r = QRectF(x, y, NOTE_SIZE, NOTE_SIZE)
        p.setPen(QPen(QColor(0, 0, 0, 120), 0.8))
        p.setBrush(qcolor(c, 1.0))
        p.drawRoundedRect(r, 3, 3)
        p.setPen(QPen(QColor(60, 60, 60), 1.2))
        for k in range(3):
            yy = y + 6 + k * 4
            p.drawLine(QPointF(x + 4.5, yy), QPointF(x + NOTE_SIZE - 4.5, yy))
    elif t == "text":
        fs = float(a.get("fontsize", 14))

        def draw(bw, bh):
            if a.get("frame"):
                p.setPen(QPen(col, w))
                p.setBrush(Qt.NoBrush)
                p.drawRect(QRectF(0, 0, bw, bh))
            # 글자 크기를 정확히 맞추려고 100px 글꼴로 그린 뒤 축소
            k = fs / 100.0
            f = QFont()
            f.setPixelSize(100)
            p.setFont(f)
            p.setPen(col)
            p.save()
            p.scale(k, k)
            p.drawText(QRectF(2 / k, 1 / k, (bw - 4) / k, (bh - 2) / k),
                       Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop, a.get("text", ""))
            p.restore()
        _rotated_box(p, a["rect"], a.get("rot", 0), draw)
    elif t == "redact":
        # 저장 전: 아래가 비치는 어두운 상자 + 빨간 점선 / 저장하면 완전히 지워지고 색 상자만 남음
        r = norm_rect(a["rect"])
        qr = QRectF(r[0], r[1], r[2] - r[0], r[3] - r[1])
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(c, 0.72))
        p.drawRect(qr)
        p.setPen(QPen(QColor(220, 30, 30), 1.4 * px, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawRect(qr)
    elif t in ("rect", "ellipse"):
        r = norm_rect(a["rect"])
        qr = QRectF(r[0], r[1], r[2] - r[0], r[3] - r[1])
        p.setPen(QPen(col, w))
        fill = a.get("fill")
        p.setBrush(qcolor(fill, op) if fill else Qt.NoBrush)
        if t == "rect":
            p.drawRect(qr)
        else:
            p.drawEllipse(qr)
    elif t in ("line", "arrow"):
        (x1, y1), (x2, y2) = a["p1"], a["p2"]
        pen = QPen(col, w)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        if t == "arrow":
            size = max(6.0, w * 4.0)
            d = math.hypot(x2 - x1, y2 - y1) or 1
            ex, ey = x2 - (x2 - x1) / d * size * 0.8, y2 - (y2 - y1) / d * size * 0.8
            p.drawLine(QPointF(x1, y1), QPointF(ex, ey))
            _arrow_head(p, x1, y1, x2, y2, w, col)
        else:
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    elif t == "ink":
        pen = QPen(col, w)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        for s in a["strokes"]:
            if len(s) == 1:
                p.drawPoint(QPointF(*s[0]))
                continue
            path = QPainterPath(QPointF(*s[0]))
            for pt in s[1:]:
                path.lineTo(QPointF(*pt))
            p.drawPath(path)
    elif t == "image":
        pm = images.get(a.get("image_id"))
        if pm is not None:
            def draw(bw, bh):
                p.setRenderHint(QPainter.SmoothPixmapTransform)
                p.drawPixmap(QRectF(0, 0, bw, bh), pm, QRectF(pm.rect()))
            _rotated_box(p, a["rect"], a.get("rot", 0), draw)
    p.restore()
    if selected:
        paint_selection(p, a, px)


def paint_selection(p, a, px):
    b = bbox(a)
    m = 3 * px
    r = QRectF(b[0] - m, b[1] - m, b[2] - b[0] + 2 * m, b[3] - b[1] + 2 * m)
    p.save()
    pen = QPen(QColor("#2f7de1"), 1.2 * px, Qt.DashLine)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawRect(r)
    p.setPen(QPen(QColor("#2f7de1"), 1.2 * px))
    p.setBrush(QColor("#ffffff"))
    hs = 7 * px
    for name, x, y in handles(a, px):
        p.drawRect(QRectF(x - hs / 2, y - hs / 2, hs, hs))
    p.restore()


# ---------------------------------------------------------------- 고르기 / 손잡이
def handles(a, px):
    t = a["type"]
    if t in BOXED:
        x0, y0, x1, y1 = norm_rect(a["rect"])
        xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
        return [("tl", x0, y0), ("t", xm, y0), ("tr", x1, y0), ("r", x1, ym),
                ("br", x1, y1), ("b", xm, y1), ("bl", x0, y1), ("l", x0, ym)]
    if t in ("line", "arrow"):
        return [("p1",) + tuple(a["p1"]), ("p2",) + tuple(a["p2"])]
    return []


def handle_at(a, x, y, px):
    tol = 6 * px
    for name, hx, hy in handles(a, px):
        if abs(x - hx) <= tol and abs(y - hy) <= tol:
            return name
    return None


def _seg_dist(px_, py_, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    L = dx * dx + dy * dy
    if L == 0:
        return math.hypot(px_ - x1, py_ - y1)
    t = max(0.0, min(1.0, ((px_ - x1) * dx + (py_ - y1) * dy) / L))
    return math.hypot(px_ - (x1 + t * dx), py_ - (y1 + t * dy))


def hit(a, x, y, px):
    t = a["type"]
    tol = 5 * px + float(a.get("width", 1.5)) / 2
    if t == "measure":
        pts = a["points"]
        segs = list(zip(pts, pts[1:])) + ([(pts[-1], pts[0])] if a["kind"] == "area" else [])
        if any(_seg_dist(x, y, *s[0], *s[1]) <= tol for s in segs):
            return True
        lr = measure_label_rect(a)
        if lr[0] <= x <= lr[2] and lr[1] <= y <= lr[3]:
            return True
        if a["kind"] == "area" and len(pts) >= 3:
            return QPolygonF([QPointF(*q) for q in pts]).containsPoint(QPointF(x, y), Qt.OddEvenFill)
        return False
    if t in MARKUP:
        return any(q[0] - tol <= x <= q[2] + tol and q[1] - tol <= y <= q[3] + tol for q in a["quads"])
    if t in ("line", "arrow"):
        return _seg_dist(x, y, *a["p1"], *a["p2"]) <= tol
    if t == "ink":
        for s in a["strokes"]:
            for (x1, y1), (x2, y2) in zip(s, s[1:] or s):
                if _seg_dist(x, y, x1, y1, x2, y2) <= tol:
                    return True
        return False
    if t in ("rect", "ellipse") and not a.get("fill"):
        # 속이 빈 도형은 테두리 근처만
        x0, y0, x1, y1 = norm_rect(a["rect"])
        inside = x0 - tol <= x <= x1 + tol and y0 - tol <= y <= y1 + tol
        deep = x0 + tol < x < x1 - tol and y0 + tol < y < y1 - tol
        return inside and not deep
    b = bbox(a)
    return b[0] - tol <= x <= b[2] + tol and b[1] - tol <= y <= b[3] + tol


def hit_index(lst, x, y, px):
    for k in range(len(lst) - 1, -1, -1):
        if hit(lst[k], x, y, px):
            return k
    return None


# ---------------------------------------------------------------- 옮기기 / 크기
def moved(a, dx, dy):
    a = dict(a)
    t = a["type"]
    if t == "textedit":          # 고친 글자는 원래 자리에 고정
        return a
    if t in MARKUP:
        a["quads"] = [[q[0] + dx, q[1] + dy, q[2] + dx, q[3] + dy] for q in a["quads"]]
    elif t == "note":
        a["pos"] = [a["pos"][0] + dx, a["pos"][1] + dy]
    elif t in ("line", "arrow"):
        a["p1"] = [a["p1"][0] + dx, a["p1"][1] + dy]
        a["p2"] = [a["p2"][0] + dx, a["p2"][1] + dy]
    elif t == "ink":
        a["strokes"] = [[[p[0] + dx, p[1] + dy] for p in s] for s in a["strokes"]]
    elif t == "measure":
        a["points"] = [[p[0] + dx, p[1] + dy] for p in a["points"]]
    else:
        r = a["rect"]
        a["rect"] = [r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy]
        a.pop("cut", None)          # 가림을 옮기거나 크기를 바꾸면 상자 전체를 지움
    return a


def resized(orig, handle, x, y, keep_aspect=False):
    """handle 을 (x, y)로 끌었을 때의 새 주석 (text 좌표)"""
    a = dict(orig)
    if handle in ("p1", "p2"):
        a[handle] = [x, y]
        return a
    x0, y0, x1, y1 = norm_rect(orig["rect"])
    if "l" in handle:
        x0 = x
    if "r" in handle:
        x1 = x
    if handle in ("tl", "t", "tr"):
        y0 = y
    if handle in ("bl", "b", "br"):
        y1 = y
    if keep_aspect and handle in ("tl", "tr", "bl", "br"):
        ow, oh = orig["rect"][2] - orig["rect"][0], orig["rect"][3] - orig["rect"][1]
        if ow and oh:
            ratio = abs(ow / oh)
            w, h = abs(x1 - x0), abs(y1 - y0)
            if w / max(h, 1e-6) > ratio:
                w = h * ratio
            else:
                h = w / ratio
            ox, oy = norm_rect(orig["rect"])[0:2]
            ex, ey = norm_rect(orig["rect"])[2:4]
            if handle == "br":
                x0, y0, x1, y1 = ox, oy, ox + w, oy + h
            elif handle == "tl":
                x0, y0, x1, y1 = ex - w, ey - h, ex, ey
            elif handle == "tr":
                x0, y0, x1, y1 = ox, ey - h, ox + w, ey
            else:
                x0, y0, x1, y1 = ex - w, oy, ex, oy + h
    a["rect"] = norm_rect([x0, y0, x1, y1])
    if a["rect"][2] - a["rect"][0] < 2:
        a["rect"][2] = a["rect"][0] + 2
    if a["rect"][3] - a["rect"][1] < 2:
        a["rect"][3] = a["rect"][1] + 2
    a.pop("cut", None)
    return a


def markup_quads(words_by_line):
    """같은 줄 단어 사각형들 → 줄마다 사각형 하나"""
    out = []
    for rects in words_by_line:
        x0 = min(r[0] for r in rects)
        y0 = min(r[1] for r in rects)
        x1 = max(r[2] for r in rects)
        y1 = max(r[3] for r in rects)
        out.append([x0, y0, x1, y1])
    return out

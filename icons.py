# -*- coding: utf-8 -*-
"""툴바 아이콘 — 외부 이미지 파일 없이 코드로 그린다 (배포 시 리소스 파일 불필요)."""
import math
import os

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF)

FG = QColor("#3b3f45")
ACC = QColor("#d93a2b")   # 포인트 색 (PDF 빨강 계열)


def _pen(p, w=1.8, c=FG):
    pen = QPen(c, w)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)


def _arrow_head(p, tip, angle_deg, size=4.5, c=FG):
    a = math.radians(angle_deg)
    left = QPointF(tip.x() - size * math.cos(a - 0.5), tip.y() - size * math.sin(a - 0.5))
    right = QPointF(tip.x() - size * math.cos(a + 0.5), tip.y() - size * math.sin(a + 0.5))
    p.setBrush(c)
    p.setPen(Qt.NoPen)
    p.drawPolygon(QPolygonF([tip, left, right]))


def _page(p, x, y, w, h):
    """귀퉁이가 접힌 문서 모양"""
    c = min(w, h) * 0.3
    path = QPainterPath()
    path.moveTo(x, y); path.lineTo(x + w - c, y); path.lineTo(x + w, y + c); path.lineTo(x + w, y + h)
    path.lineTo(x, y + h); path.closeSubpath()
    p.drawPath(path)


def _draw(kind, p):
    if kind == "open":
        _pen(p)
        path = QPainterPath()
        path.moveTo(3, 7); path.lineTo(9, 7); path.lineTo(11, 9); path.lineTo(20, 9)
        path.lineTo(20, 19); path.lineTo(3, 19); path.closeSubpath()
        p.drawPath(path)
        _pen(p, 1.8, ACC)
        p.drawLine(QPointF(5, 12.5), QPointF(18, 12.5))
    elif kind == "print":
        _pen(p)
        p.drawRect(QRectF(7, 3, 10, 6))
        p.drawRoundedRect(QRectF(3, 9, 18, 8), 2, 2)
        p.drawRect(QRectF(7, 14, 10, 7))
        p.setBrush(ACC); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(17.5, 12), 1.2, 1.2)
    elif kind in ("prev", "next"):
        _pen(p, 2.2)
        if kind == "prev":
            p.drawPolyline(QPolygonF([QPointF(6, 15), QPointF(12, 9), QPointF(18, 15)]))
        else:
            p.drawPolyline(QPolygonF([QPointF(6, 9), QPointF(12, 15), QPointF(18, 9)]))
    elif kind in ("zoom_in", "zoom_out", "search"):
        _pen(p, 2)
        p.drawEllipse(QPointF(10, 10), 6, 6)
        p.drawLine(QPointF(14.5, 14.5), QPointF(20, 20))
        if kind != "search":
            _pen(p, 1.8, ACC)
            p.drawLine(QPointF(7, 10), QPointF(13, 10))
            if kind == "zoom_in":
                p.drawLine(QPointF(10, 7), QPointF(10, 13))
    elif kind in ("rot_cw", "rot_ccw"):
        _pen(p, 2)
        rect = QRectF(5, 5, 14, 14)
        if kind == "rot_cw":
            p.drawArc(rect, 100 * 16, -280 * 16)
            _arrow_head(p, QPointF(9.8, 5.6), 200, 5)
        else:
            p.drawArc(rect, 80 * 16, 280 * 16)
            _arrow_head(p, QPointF(14.2, 5.6), -20, 5)
    elif kind == "select":
        _pen(p, 1.8)
        p.drawLine(QPointF(12, 4), QPointF(12, 20))
        p.drawLine(QPointF(9, 4), QPointF(15, 4))
        p.drawLine(QPointF(9, 20), QPointF(15, 20))
    elif kind == "hand":
        _pen(p, 1.6)
        path = QPainterPath()
        path.moveTo(8, 20); path.lineTo(5, 13); path.quadTo(5, 11, 7, 12); path.lineTo(8.5, 14)
        path.lineTo(8.5, 6); path.quadTo(10, 4.5, 11, 6); path.lineTo(11, 12)
        path.lineTo(11, 4.5); path.quadTo(12.5, 3, 13.5, 4.5); path.lineTo(13.5, 12)
        path.lineTo(13.5, 5.5); path.quadTo(15, 4, 16, 5.5); path.lineTo(16, 12)
        path.lineTo(16, 8); path.quadTo(17.5, 6.5, 18.5, 8); path.lineTo(18.5, 15)
        path.quadTo(18.5, 20, 15, 20); path.closeSubpath()
        p.drawPath(path)
    elif kind == "sidebar":
        _pen(p)
        p.drawRoundedRect(QRectF(3, 5, 18, 14), 2, 2)
        p.drawLine(QPointF(9, 5), QPointF(9, 19))
        _pen(p, 1.5, ACC)
        for y in (9, 12, 15):
            p.drawLine(QPointF(5, y), QPointF(7, y))
    elif kind == "fit_width":
        _pen(p)
        p.drawRect(QRectF(6, 3, 12, 18))
        _pen(p, 1.8, ACC)
        p.drawLine(QPointF(3, 12), QPointF(21, 12))
        _arrow_head(p, QPointF(2.5, 12), 180, 4, ACC)
        _arrow_head(p, QPointF(21.5, 12), 0, 4, ACC)
    elif kind == "fit_page":
        _pen(p)
        p.drawRect(QRectF(6, 3, 12, 18))
        _pen(p, 1.6, ACC)
        p.drawRect(QRectF(8.5, 6, 7, 12))
    elif kind == "info":
        _pen(p)
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawLine(QPointF(12, 11), QPointF(12, 16.5))
        p.setBrush(FG); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(12, 7.8), 1.2, 1.2)
    elif kind in ("save", "save_as"):
        _pen(p)
        path = QPainterPath()
        path.moveTo(4, 4); path.lineTo(16, 4); path.lineTo(20, 8); path.lineTo(20, 20); path.lineTo(4, 20)
        path.closeSubpath()
        p.drawPath(path)
        p.drawRect(QRectF(8, 4, 7, 5))
        _pen(p, 1.8, ACC)
        p.drawRect(QRectF(7.5, 13, 9, 7))
        if kind == "save_as":
            p.setBrush(QColor("white")); _pen(p, 1.6, FG)
            p.drawEllipse(QPointF(18.5, 18.5), 3.6, 3.6)
            p.drawLine(QPointF(18.5, 16.8), QPointF(18.5, 20.2)); p.drawLine(QPointF(16.8, 18.5), QPointF(20.2, 18.5))
    elif kind in ("undo", "redo"):
        _pen(p, 2)
        path = QPainterPath()
        if kind == "undo":
            path.moveTo(7, 10); path.lineTo(15, 10); path.cubicTo(21, 10, 21, 19, 15, 19); path.lineTo(10, 19)
            p.drawPath(path)
            _arrow_head(p, QPointF(4.5, 10), 180, 5)
        else:
            path.moveTo(17, 10); path.lineTo(9, 10); path.cubicTo(3, 10, 3, 19, 9, 19); path.lineTo(14, 19)
            p.drawPath(path)
            _arrow_head(p, QPointF(19.5, 10), 0, 5)
    elif kind == "grid":
        _pen(p, 1.6)
        for x, y in ((4, 4), (13, 4), (4, 13), (13, 13)):
            p.drawRoundedRect(QRectF(x, y, 7, 7), 1.2, 1.2)
        p.setBrush(ACC); p.setPen(Qt.NoPen); p.drawRoundedRect(QRectF(13, 13, 7, 7), 1.2, 1.2)
    elif kind == "insert":
        _pen(p)
        _page(p, 4, 3, 12, 16)
        p.setPen(Qt.NoPen); p.setBrush(ACC); p.drawEllipse(QPointF(17, 17), 5, 5)
        _pen(p, 1.8, QColor("white"))
        p.drawLine(QPointF(17, 14.5), QPointF(17, 19.5)); p.drawLine(QPointF(14.5, 17), QPointF(19.5, 17))
    elif kind == "delete":
        _pen(p)
        p.drawLine(QPointF(4, 6.5), QPointF(20, 6.5))
        p.drawRect(QRectF(9.5, 3.5, 5, 3))
        path = QPainterPath()
        path.moveTo(6, 6.5); path.lineTo(7.2, 20.5); path.lineTo(16.8, 20.5); path.lineTo(18, 6.5)
        p.drawPath(path)
        _pen(p, 1.6, ACC)
        p.drawLine(QPointF(10, 10), QPointF(10.4, 17)); p.drawLine(QPointF(14, 10), QPointF(13.6, 17))
    elif kind in ("page_cw", "page_ccw"):
        _pen(p, 1.6)
        _page(p, 7, 7, 10, 13)
        _pen(p, 1.8, ACC)
        if kind == "page_cw":
            p.drawArc(QRectF(3, 2, 15, 12), 160 * 16, -120 * 16)
            _arrow_head(p, QPointF(17.6, 6.8), 60, 4.5, ACC)
        else:
            p.drawArc(QRectF(6, 2, 15, 12), 20 * 16, 120 * 16)
            _arrow_head(p, QPointF(6.4, 6.8), 120, 4.5, ACC)
    elif kind == "extract":
        _pen(p)
        _page(p, 3, 3, 12, 16)
        _pen(p, 2, ACC)
        p.drawLine(QPointF(11, 14), QPointF(20, 14))
        _arrow_head(p, QPointF(21.5, 14), 0, 4.5, ACC)
    elif kind == "split":
        _pen(p)
        _page(p, 3, 4, 8, 12)
        _page(p, 13, 8, 8, 12)
        _pen(p, 1.6, ACC)
        p.drawLine(QPointF(12, 2), QPointF(12, 22))
    elif kind == "merge":
        _pen(p, 1.5)
        _page(p, 2, 3, 7, 9)
        _page(p, 2, 13, 7, 9)
        _pen(p, 1.8)
        _page(p, 14, 6, 8, 12)
        _pen(p, 1.8, ACC)
        p.drawLine(QPointF(9.5, 7.5), QPointF(12, 12)); p.drawLine(QPointF(9.5, 16.5), QPointF(12, 12))
        _arrow_head(p, QPointF(13, 12), 0, 3.5, ACC)
    elif kind in ("to_image", "from_image"):
        _pen(p, 1.6)
        p.drawRoundedRect(QRectF(3, 5, 18, 14), 2, 2)
        _pen(p, 1.6, ACC)
        p.drawPolyline(QPolygonF([QPointF(5, 17), QPointF(10, 11), QPointF(13.5, 14.5), QPointF(16, 12), QPointF(19.5, 16.5)]))
        p.setBrush(ACC); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(16, 8.8), 1.5, 1.5)
        p.setBrush(QColor("white")); _pen(p, 1.4, FG)
        p.drawRoundedRect(QRectF(13, 13.5, 9.5, 8), 1.5, 1.5)
        f = QFont("Arial"); f.setPixelSize(5); f.setBold(True); p.setFont(f)
        p.setPen(ACC if kind == "to_image" else FG)
        p.drawText(QRectF(13, 13.5, 9.5, 8), Qt.AlignCenter, "JPG" if kind == "to_image" else "PDF")
    elif kind == "pdf_file":
        p.setPen(QPen(QColor("#b9bfc6"), 1.2))
        p.setBrush(QColor("white"))
        _page(p, 4.5, 2, 15, 20)
        p.setPen(Qt.NoPen)
        p.setBrush(ACC)
        p.drawRoundedRect(QRectF(2, 12.5, 14.5, 7), 1.5, 1.5)
        f = QFont("Arial")
        f.setPixelSize(6)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("white"))
        p.drawText(QRectF(2, 12.5, 14.5, 7), Qt.AlignCenter, "PDF")
    elif kind == "dot":
        p.setPen(Qt.NoPen)
        p.setBrush(ACC)
        p.drawEllipse(QPointF(12, 12), 5, 5)
    elif kind == "highlight":
        p.setPen(Qt.NoPen); p.setBrush(QColor("#ffd400")); p.drawRect(QRectF(3, 15, 18, 6))
        _pen(p, 1.7)
        path = QPainterPath(); path.moveTo(8, 14); path.lineTo(15, 3); path.lineTo(20, 6); path.lineTo(13, 17); path.closeSubpath()
        p.drawPath(path); p.drawLine(QPointF(8, 14), QPointF(7, 18)); p.drawLine(QPointF(7, 18), QPointF(11, 17))
    elif kind in ("underline", "strike"):
        f = QFont("Arial"); f.setPixelSize(15); f.setBold(True); p.setFont(f); p.setPen(FG)
        p.drawText(QRectF(2, 1, 20, 18), Qt.AlignCenter, "U" if kind == "underline" else "S")
        _pen(p, 2, ACC)
        y = 20.5 if kind == "underline" else 10.5
        p.drawLine(QPointF(4, y), QPointF(20, y))
    elif kind == "note":
        p.setPen(QPen(FG, 1.5)); p.setBrush(QColor("#ffd400"))
        path = QPainterPath(); path.moveTo(4, 4); path.lineTo(20, 4); path.lineTo(20, 15); path.lineTo(15, 20); path.lineTo(4, 20); path.closeSubpath()
        p.drawPath(path)
        _pen(p, 1.3)
        for y in (8.5, 12):
            p.drawLine(QPointF(7, y), QPointF(17, y))
    elif kind == "textbox":
        _pen(p, 1.5); p.drawRect(QRectF(3, 4, 18, 16))
        f = QFont("Arial"); f.setPixelSize(13); f.setBold(True); p.setFont(f); p.setPen(ACC)
        p.drawText(QRectF(3, 4, 18, 16), Qt.AlignCenter, "T")
    elif kind == "shape_rect":
        _pen(p, 2, ACC); p.drawRect(QRectF(4, 6, 16, 12))
    elif kind == "shape_ellipse":
        _pen(p, 2, ACC); p.drawEllipse(QRectF(3, 5, 18, 14))
    elif kind == "shape_line":
        _pen(p, 2, ACC); p.drawLine(QPointF(4, 19), QPointF(20, 5))
    elif kind == "shape_arrow":
        _pen(p, 2, ACC); p.drawLine(QPointF(4, 19), QPointF(17, 7)); _arrow_head(p, QPointF(20.5, 3.5), -45, 6, ACC)
    elif kind == "pen":
        _pen(p, 1.6)
        path = QPainterPath(); path.moveTo(14, 4); path.lineTo(19, 9); path.lineTo(9, 19); path.lineTo(4, 20); path.lineTo(5, 15); path.closeSubpath()
        p.drawPath(path)
        _pen(p, 1.6, ACC)
        w = QPainterPath(QPointF(3, 22)); w.cubicTo(8, 18, 12, 24, 21, 21)
        p.drawPath(w)
    elif kind == "stamp":
        _pen(p, 1.6)
        p.drawRoundedRect(QRectF(9, 3, 6, 8), 2, 2)
        p.drawLine(QPointF(12, 11), QPointF(12, 14))
        p.drawRoundedRect(QRectF(4, 14, 16, 4), 1.5, 1.5)
        _pen(p, 1.8, ACC)
        p.drawLine(QPointF(4, 21), QPointF(20, 21))
    elif kind == "m_dist":
        _pen(p, 1.6)
        p.drawRect(QRectF(2.5, 8, 19, 8))
        for k, x in enumerate(range(5, 21, 3)):
            p.drawLine(QPointF(x, 8), QPointF(x, 11.5 if k % 2 else 13))
        _pen(p, 1.6, ACC)
        p.drawLine(QPointF(3, 20), QPointF(21, 20))
        _arrow_head(p, QPointF(2.5, 20), 180, 3.5, ACC)
        _arrow_head(p, QPointF(21.5, 20), 0, 3.5, ACC)
    elif kind == "m_area":
        p.setPen(QPen(ACC, 1.6)); p.setBrush(QColor(217, 58, 43, 60))
        p.drawPolygon(QPolygonF([QPointF(4, 6), QPointF(16, 3), QPointF(21, 15), QPointF(9, 21)]))
        p.setBrush(FG); p.setPen(Qt.NoPen)
        for pt in ((4, 6), (16, 3), (21, 15), (9, 21)):
            p.drawEllipse(QPointF(*pt), 1.6, 1.6)
    elif kind == "m_perim":
        _pen(p, 1.6, ACC)
        p.drawPolyline(QPolygonF([QPointF(3, 19), QPointF(8, 7), QPointF(15, 14), QPointF(21, 4)]))
        p.setBrush(FG); p.setPen(Qt.NoPen)
        for pt in ((3, 19), (8, 7), (15, 14), (21, 4)):
            p.drawEllipse(QPointF(*pt), 1.6, 1.6)
    elif kind == "m_cal":
        _pen(p, 1.6)
        p.drawLine(QPointF(3, 16), QPointF(21, 16))
        p.drawLine(QPointF(3, 13), QPointF(3, 19)); p.drawLine(QPointF(21, 13), QPointF(21, 19))
        f = QFont("Arial"); f.setPixelSize(8); f.setBold(True); p.setFont(f); p.setPen(ACC)
        p.drawText(QRectF(0, 2, 24, 10), Qt.AlignCenter, "1:N")
    elif kind == "header_footer":
        _pen(p, 1.5)
        _page(p, 4, 2, 16, 20)
        _pen(p, 1.8, ACC)
        p.drawLine(QPointF(7, 6), QPointF(15, 6)); p.drawLine(QPointF(9, 18.5), QPointF(15, 18.5))
        _pen(p, 1, QColor("#9aa0a6"))
        for y in (9.5, 12, 14.5):
            p.drawLine(QPointF(7, y), QPointF(17, y))
    elif kind == "watermark":
        _pen(p, 1.5)
        _page(p, 4, 2, 16, 20)
        p.save(); p.translate(12, 12); p.rotate(-45)
        f = QFont("Arial"); f.setPixelSize(7); f.setBold(True); p.setFont(f)
        p.setPen(QColor(217, 58, 43, 170)); p.drawText(QRectF(-10, -5, 20, 10), Qt.AlignCenter, "대외비")
        p.restore()
    elif kind == "compress":
        _pen(p, 1.5)
        _page(p, 6, 5, 12, 14)
        _pen(p, 1.8, ACC)
        p.drawLine(QPointF(12, 1), QPointF(12, 5)); _arrow_head(p, QPointF(12, 6.5), 90, 3.5, ACC)
        p.drawLine(QPointF(12, 23), QPointF(12, 19)); _arrow_head(p, QPointF(12, 17.5), -90, 3.5, ACC)
    elif kind in ("redact", "redact_find"):
        # 검은 막대로 가린 글줄
        _pen(p, 1.6)
        p.drawLine(QPointF(3, 6), QPointF(21, 6))
        p.drawLine(QPointF(3, 18), QPointF(21, 18))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#111111"))
        p.drawRect(QRectF(3, 9.5, 14 if kind == "redact" else 10, 5))
        if kind == "redact_find":
            _pen(p, 1.8, ACC)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(17, 12), 3.2, 3.2)
            p.drawLine(QPointF(19.3, 14.3), QPointF(22, 17))
    elif kind == "compare":
        # 겹친 두 장: 빨강·파랑
        _pen(p, 1.7, QColor("#d93a2b"))
        _page(p, 3, 3, 12, 15)
        _pen(p, 1.7, QColor("#1d5fd1"))
        _page(p, 9, 7, 12, 15)
    elif kind == "textedit":
        # 글자 T 와 입력 커서
        _pen(p, 2.2)
        p.drawLine(QPointF(3, 5), QPointF(13, 5))
        p.drawLine(QPointF(8, 5), QPointF(8, 19))
        _pen(p, 1.8, ACC)
        p.drawLine(QPointF(17, 4), QPointF(17, 20))
        p.drawLine(QPointF(14.5, 4), QPointF(19.5, 4))
        p.drawLine(QPointF(14.5, 20), QPointF(19.5, 20))
    elif kind == "ocr":
        # 스캔 테두리(네 모서리) 안의 'T' 글자
        _pen(p, 1.8)
        for (x, y, dx, dy) in ((3, 3, 1, 1), (21, 3, -1, 1), (3, 21, 1, -1), (21, 21, -1, -1)):
            p.drawLine(QPointF(x, y), QPointF(x + 5 * dx, y))
            p.drawLine(QPointF(x, y), QPointF(x, y + 5 * dy))
        _pen(p, 2.2, ACC)
        p.drawLine(QPointF(8, 8), QPointF(16, 8))
        p.drawLine(QPointF(12, 8), QPointF(12, 17))
    elif kind == "menu":
        _pen(p, 2)
        for y in (7, 12, 17):
            p.drawLine(QPointF(5, y), QPointF(19, y))
    elif kind == "app":
        p.setPen(Qt.NoPen)
        p.setBrush(ACC)
        path = QPainterPath()
        path.moveTo(5, 2); path.lineTo(15, 2); path.lineTo(20, 7); path.lineTo(20, 22)
        path.lineTo(5, 22); path.closeSubpath()
        p.drawPath(path)
        p.setBrush(QColor(255, 255, 255, 120))
        path2 = QPainterPath()
        path2.moveTo(15, 2); path2.lineTo(15, 7); path2.lineTo(20, 7); path2.closeSubpath()
        p.drawPath(path2)
        _pen(p, 1.6, QColor("white"))
        for y in (11, 14, 17):
            p.drawLine(QPointF(8, y), QPointF(17, y))


# ---------------------------------------------------------------- 프로그램 아이콘 (G-PDF)
def paint_app_icon(p, size):
    """빨간 둥근 사각형 + 귀퉁이 접힌 흰 문서 + 빨간 G. 256 기준 좌표로 그린 뒤 크기 맞춤"""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 256.0, size / 256.0)
    # 배경
    g = QLinearGradient(0, 0, 0, 256)
    g.setColorAt(0, QColor("#f0563f"))
    g.setColorAt(1, QColor("#c42a1c"))
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawRoundedRect(QRectF(8, 8, 240, 240), 52, 52)
    # 문서
    x0, y0, x1, y1, c = 54, 30, 202, 226, 46
    doc = QPainterPath()
    doc.moveTo(x0 + 10, y0)
    doc.lineTo(x1 - c, y0)
    doc.lineTo(x1, y0 + c)
    doc.lineTo(x1, y1 - 10)
    doc.quadTo(x1, y1, x1 - 10, y1)
    doc.lineTo(x0 + 10, y1)
    doc.quadTo(x0, y1, x0, y1 - 10)
    doc.lineTo(x0, y0 + 10)
    doc.quadTo(x0, y0, x0 + 10, y0)
    p.setBrush(QColor(0, 0, 0, 40))                 # 그림자
    p.drawPath(doc.translated(0, 5))
    p.setBrush(QColor("#ffffff"))
    p.drawPath(doc)
    fold = QPainterPath()
    fold.moveTo(x1 - c, y0)
    fold.lineTo(x1 - c, y0 + c - 8)
    fold.quadTo(x1 - c, y0 + c, x1 - c + 8, y0 + c)
    fold.lineTo(x1, y0 + c)
    fold.closeSubpath()
    p.setBrush(QColor("#f6b8ae"))
    p.drawPath(fold)
    # G
    cx, cy, r = 128, 138, 50
    pen = QPen(QColor("#d32f1f"), 27)
    pen.setCapStyle(Qt.FlatCap)
    pen.setJoinStyle(Qt.MiterJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(cx - r, cy - r, 2 * r, 2 * r), 42 * 16, 300 * 16)
    bar = QPainterPath()
    bar.moveTo(cx + 4, cy + 1)
    bar.lineTo(cx + r + 13.5, cy + 1)
    p.drawPath(bar)
    p.drawLine(QPointF(cx + r, cy), QPointF(cx + r, cy + 30))
    p.restore()


def app_pixmap(size):
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    paint_app_icon(p, size)
    p.end()
    return pm


_cache = {}


def color_icon(rgb, size=24):
    """색 고르기 버튼에 쓰는 색 견본 아이콘"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(0, 0, 0, 90), 1))
    p.setBrush(QColor.fromRgbF(*rgb))
    p.drawRoundedRect(QRectF(3.5, 3.5, size - 7, size - 7), 4, 4)
    p.end()
    return QIcon(pm)


def icon(kind):
    if kind in _cache:
        return _cache[kind]
    ic = QIcon()
    if kind == "app":
        # 프로그램 아이콘: assets/G-PDF.ico (exe·설치 파일과 같은 그림). 못 읽으면 코드로 그린 예전 아이콘
        f = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "G-PDF.ico")
        if os.path.isfile(f):
            ic = QIcon(f)
        if ic.isNull():
            ic = QIcon()
            for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
                ic.addPixmap(app_pixmap(size))
        _cache[kind] = ic
        return ic
    for size in (24, 48, 96):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(size / 24.0, size / 24.0)
        _draw(kind, p)
        p.end()
        ic.addPixmap(pm)
    _cache[kind] = ic
    return ic

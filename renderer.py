# -*- coding: utf-8 -*-
"""
백그라운드 렌더 스레드

요청은 key(소유자, 종류, 페이지)로 관리한다. 같은 key로 새 요청이 오면 이전 요청을 덮어쓴다
(확대/스크롤 중 쌓이는 쓸모없는 렌더를 버리기 위함). 우선순위 숫자가 작을수록 먼저 처리.
"""
import itertools
import threading

from PySide6.QtCore import QThread, Signal


class RenderRequest:
    __slots__ = ("owner", "kind", "page", "doc", "scale", "rot", "clip_disp",
                 "clip_item", "prio", "seq", "image", "tag", "ver", "ref", "te")

    def __init__(self, owner, kind, page, doc, scale, rot=0, clip_disp=None,
                 clip_item=None, prio=0, tag=None):
        # ver: 요청 당시 문서 편집 버전, ref: 요청 당시 페이지 참조 (편집 후 늦게 도착한 결과 구분용)
        self.ver = doc.version
        self.ref = doc.refs[page] if 0 <= page < len(doc.refs) else None
        sig = getattr(doc, "textedit_sig", None)
        self.te = sig(self.ref.uid) if (sig and self.ref is not None) else None   # 글자 고치기 상태
        self.owner, self.kind, self.page, self.doc = owner, kind, page, doc
        self.scale, self.rot = scale, rot
        self.clip_disp, self.clip_item = clip_disp, clip_item
        self.prio, self.tag = prio, tag
        self.seq = 0
        self.image = None

    @property
    def key(self):
        return (self.owner, self.kind, self.page)


class Renderer(QThread):
    done = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cv = threading.Condition()
        self._reqs = {}
        self._stop = False
        self._seq = itertools.count()

    def submit(self, req):
        with self._cv:
            req.seq = next(self._seq)
            self._reqs[req.key] = req
            self._cv.notify()

    def cancel(self, owner, kind=None):
        with self._cv:
            for k in [k for k in self._reqs if k[0] == owner and (kind is None or k[1] == kind)]:
                del self._reqs[k]

    def cancel_where(self, pred):
        with self._cv:
            for k in [k for k, r in self._reqs.items() if pred(r)]:
                del self._reqs[k]

    def stop(self):
        with self._cv:
            self._stop = True
            self._reqs.clear()
            self._cv.notify()
        self.wait(3000)

    def run(self):
        while True:
            with self._cv:
                while not self._reqs and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                key = min(self._reqs, key=lambda k: (self._reqs[k].prio, -self._reqs[k].seq))
                req = self._reqs.pop(key)
            try:
                req.image = None if req.ref is None else \
                    req.doc.render(req.page, req.scale, req.rot, req.clip_disp, ref=req.ref)
            except Exception:
                req.image = None
            if req.image is not None:
                self.done.emit(req)

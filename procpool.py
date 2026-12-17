# -*- coding: utf-8 -*-
"""
작업 프로세스 풀

변환·병합·분할·추출·저장을 화면과 다른 프로세스에서 실행한다.
- 화면 쪽 PDF 잠금(LOCK)과 부딪히지 않으므로 오래 걸리는 작업 중에도 화면이 멈추지 않는다.
- 여러 프로세스가 페이지를 나눠 처리하므로 코어 수만큼 빨라진다.
- 진행률은 큐로, 취소는 이벤트로 주고받는다.
- 프로세스를 만들 수 없는 환경이면 같은 함수를 현재 프로세스에서 그대로 실행한다(대체 경로).

이 모듈과 engine 은 작업 프로세스에서도 import 되므로 Qt 를 import 하지 않는다.
"""
import multiprocessing as mp
import os
import queue
import threading
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool

import engine

_pool = None
_q = None
_ev = None
_lock = threading.Lock()
_disabled = False


def workers():
    return max(1, min((os.cpu_count() or 2) - 1, 6))


def workers_for(total_bytes):
    """작업 프로세스마다 원본 파일을 메모리에 읽으므로, 큰 파일이면 프로세스 수를 줄인다"""
    budget = 1.5e9
    by_mem = int(budget // max(total_bytes, 1))
    return max(1, min(workers(), by_mem))


def _init(q, ev):
    engine.set_channel(q, ev)


def _noop():
    return os.getpid()


def _get():
    global _pool, _q, _ev
    with _lock:
        if _pool is None:
            ctx = mp.get_context("spawn")
            _q = ctx.Queue()
            _ev = ctx.Event()
            _pool = ProcessPoolExecutor(max_workers=workers(), mp_context=ctx,
                                        initializer=_init, initargs=(_q, _ev))
        return _pool, _q, _ev


def warm_up():
    """프로그램 시작 직후 백그라운드에서 작업 프로세스를 미리 띄워 첫 작업을 빠르게"""
    global _disabled
    try:
        pool, _, _ = _get()
        for _ in range(workers()):
            pool.submit(_noop)
    except Exception:
        _disabled = True


def shutdown():
    global _pool
    with _lock:
        if _pool is not None:
            try:
                if _ev is not None:
                    _ev.set()
                _pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            _pool = None


def _drain(q, cb):
    try:
        while True:
            n, msg = q.get_nowait()
            cb(n, msg)
    except queue.Empty:
        pass
    except Exception:
        pass


def run(tasks, report, cancelled):
    """tasks: [(함수, 인자 튜플)]  report(누적 완료 수, 메시지)  cancelled() → bool
    모든 결과를 작업 순서대로 리스트로 돌려준다. 취소되면 engine.Cancelled"""
    global _disabled
    state = {"done": 0}

    def on_tick(n, msg):
        state["done"] += n
        report(state["done"], msg)

    if not _disabled:
        try:
            pool, q, ev = _get()
            ev.clear()
            _drain(q, lambda *a: None)
            futs = [pool.submit(fn, *args) for fn, args in tasks]
        except Exception:
            _disabled = True
            shutdown()
        else:
            try:
                pending = set(futs)
                while pending:
                    _drain(q, on_tick)
                    if cancelled():
                        ev.set()
                        for f in futs:
                            f.cancel()
                        wait(futs, timeout=30)
                        _drain(q, lambda *a: None)
                        raise engine.Cancelled()
                    _, pending = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
                _drain(q, on_tick)
                return [f.result() for f in futs]
            except BrokenProcessPool:
                shutdown()
                raise RuntimeError("작업 프로세스가 비정상 종료되었습니다. 메모리가 부족하지 않은지 확인해 주세요.")

    # 대체 경로: 현재 프로세스에서 순서대로 실행
    q = queue.Queue()
    ev = threading.Event()
    old = engine._CHANNEL
    engine.set_channel(q, ev)
    stop = threading.Event()

    def pump():
        while not stop.is_set():
            _drain(q, on_tick)
            if cancelled():
                ev.set()
            stop.wait(0.1)
    t = threading.Thread(target=pump, daemon=True)
    t.start()
    try:
        return [fn(*args) for fn, args in tasks]
    finally:
        stop.set()
        t.join(1)
        _drain(q, on_tick)
        engine._CHANNEL = old

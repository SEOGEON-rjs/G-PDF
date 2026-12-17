r"""
전체 점검: 모든 리본·메뉴 동작과 모든 대화상자 조작을 자동으로 실행해 오류를 모은다.
새 버전을 내기 전에 실행:  py -3.13 tests\smoke_test.py   (끝에 ERRORS: 0 이면 통과)
"""
import sys, os, time, shutil, traceback, tempfile
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["GPDF_NO_USAGE"] = "1"          # 점검 중에는 사용 현황 시트에 기록하지 않음
ERR=[]
def _main():
    sys.excepthook=lambda et,ev,tb: ERR.append("".join(traceback.format_exception(et,ev,tb)))
    from PySide6.QtWidgets import (QApplication, QFileDialog, QMessageBox, QInputDialog, QColorDialog, QDialog,
        QAbstractButton, QComboBox, QRadioButton, QCheckBox, QSpinBox, QDoubleSpinBox, QSlider, QLineEdit)
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtGui import QFont
    from PySide6.QtPrintSupport import QPrintDialog
    app=QApplication(sys.argv); app.setStyle("Fusion")
    from style import build_qss, light_palette; app.setPalette(light_palette()); app.setStyleSheet(build_qss())
    QFileDialog.getOpenFileName=staticmethod(lambda *a,**k: ("",""))
    QFileDialog.getOpenFileNames=staticmethod(lambda *a,**k: ([],""))
    QFileDialog.getSaveFileName=staticmethod(lambda *a,**k: ("",""))
    QFileDialog.getExistingDirectory=staticmethod(lambda *a,**k: "")
    QMessageBox.question=staticmethod(lambda *a,**k: QMessageBox.No)
    QMessageBox.about=staticmethod(lambda *a,**k: None)
    QInputDialog.getMultiLineText=staticmethod(lambda *a,**k: ("", False))
    QInputDialog.getText=staticmethod(lambda *a,**k: ("", False))
    QInputDialog.getInt=staticmethod(lambda *a,**k: (1, False))
    QColorDialog.getColor=staticmethod(lambda *a,**k: __import__('PySide6.QtGui',fromlist=['QColor']).QColor())
    QPrintDialog.exec=lambda self: 0
    import mainwindow, dialogs as D
    from mainwindow import MainWindow
    def pump(t=0.2):
        end=time.time()+t
        while time.time()<end: app.processEvents(); time.sleep(0.005)
    # 모달 창·메뉴가 뜨면 내용 만지고 닫기
    def poke(w):
        for b in w.findChildren(QRadioButton)+w.findChildren(QCheckBox):
            if b.isEnabled(): b.click(); b.click() if isinstance(b,QCheckBox) else None
        for c in w.findChildren(QComboBox):
            for i in range(c.count()): c.setCurrentIndex(i)
        for s in w.findChildren(QSpinBox)+w.findChildren(QDoubleSpinBox): s.setValue(s.maximum()); s.setValue(s.minimum())
        for s in w.findChildren(QSlider): s.setValue(s.maximum())
    def closer():
        m=QApplication.activePopupWidget()
        if m: m.close()
        d=QApplication.activeModalWidget()
        if d is not None and d is not w:
            try: poke(d)
            except Exception: ERR.append(traceback.format_exc())
            d.reject() if isinstance(d,QDialog) else d.close()
    tm=QTimer(); tm.timeout.connect(closer); tm.start(120)
    ws=tempfile.mkdtemp(prefix='gpdf_smoke_'); src=os.path.join(APP,'test_sample.pdf'); dst=os.path.join(ws,'s.pdf'); shutil.copy(src,dst)
    w=MainWindow(); w.resize(1200,800); w.show(); pump()
    # 문서 없을 때 액션
    skip={"끝내기","전체 화면","닫기"}
    acts=[a for a in w.actions() if a.text() not in skip]
    for a in acts:
        if a.isEnabled():
            try: a.trigger()
            except Exception: ERR.append(traceback.format_exc())
            pump(0.05)
    w.open_files([dst]); pump(0.6); t=w.cur
    t.thumbs.item(1).setSelected(True); t.thumbs.item(2).setSelected(True)
    for a in acts:
        if a.isEnabled():
            try: a.trigger()
            except Exception: ERR.append(f"[{a.text()}]\n"+traceback.format_exc())
            pump(0.08)
    # 도장 메뉴에 최근 항목이 있을 때
    stamp=os.path.join(ws,'stamp.png'); w.grab().scaled(200,100).save(stamp)
    w.settings.setValue("recent_stamps",[stamp])
    w.a_stamp.trigger(); pump(0.3)
    # 대화상자 직접 생성·조작
    for make in (lambda: D.PrintOptionsDialog(w), lambda: D.ExtractDialog(w,t.doc,[1,2]), lambda: D.ExtractDialog(w,t.doc,[],"split"),
                 lambda: D.ToImageDialog(w,t.doc,[1]), lambda: D.MergeDialog(w,[dst]), lambda: D.ImagesToPdfDialog(w,[stamp]),
                 lambda: D.HeaderFooterDialog(w,None), lambda: D.HeaderFooterDialog(w,{"items":{"bc":"{page}"}}),
                 lambda: D.WatermarkDialog(w,None), lambda: D.CompressDialog(w,t.doc), lambda: D.ScaleDialog(w,(0.00035,"mm",1,1.0)),
                 lambda: D.ScaleDialog(w,(0.00035,"mm",1,1.0),300.0), lambda: D.OcrDialog(w,t.doc,[1]), lambda: D.CompareDialog(w,t.doc), lambda: D.CompareDialog(w,None)):
        try:
            d=make(); d.show(); pump(0.05); poke(d)
            for attr in ("values","_update","_estimate"):
                if hasattr(d,attr): getattr(d,attr)()
            d.close()
        except Exception: ERR.append(traceback.format_exc())
    # 모든 도구 전환
    for k in list(w.tool_actions): 
        try: w.set_tool(k) if k!="image" else None
        except Exception: ERR.append(traceback.format_exc())
    pump(0.2)
    # 글자 고치기: 첫 조각 고치기 → 다시 열어 원래대로 → 여러 줄 묶음 → 저장본에 반영되는지
    try:
        v=t.view; w.set_tool("textedit"); pump(0.1)
        segs=t.doc.text_segments(0)
        if segs:
            s0=segs[0]; b=s0["bbox"]; cx,cy=(b[0]+b[2])/2,(b[1]+b[3])/2
            ks,e=v._te_find(0,cx,cy,cx,cy); v.te_open(0,ks,e); v._te["editor"].setPlainText(s0["text"]+"X"); v.te_commit()
            assert any(a.get("type")=="textedit" for a in t.doc.annots_for(0)), "글자 고치기 안 됨"
            ks,e=v._te_find(0,cx,cy,cx,cy); v.te_open(0,ks,e); v._te["editor"].setPlainText(s0["text"]); v.te_commit()
            assert not any(a.get("type")=="textedit" for a in t.doc.annots_for(0)), "원래대로 되돌리기 안 됨"
            ks,e=v._te_find(0,b[0]-1,b[1]-1,b[2]+200,b[3]+40)
            if e:
                lines=e["text"].split("\n"); lines[-1]+=" 추가함"
                v.te_open(0,ks,e); v._te["editor"].setPlainText("\n".join(lines)); v.te_commit()
            out=os.path.join(ws,'te.pdf'); t.doc.export_pdf(list(range(t.doc.page_count)), out)
            import pymupdf as _p, textedit as _T
            got=[x["text"] for x in _T.segments(_p.open(out)[0])]
            assert any(x.endswith("추가함") for x in got), "저장본에 고친 글자 없음"
            assert len(got)==len(segs), f"줄 수가 바뀜 {len(segs)}->{len(got)}"
            w.undo(); pump(0.1)
    except Exception: ERR.append(traceback.format_exc())
    w.set_tool("select"); pump(0.1)
    t.doc.saved_state=tuple(t.doc.refs); t.doc.saved_annot_ver=t.doc.annot_ver
    tm.stop(); w.close(); pump(0.2)
    shutil.rmtree(ws, ignore_errors=True)
    print("ERRORS:", len(ERR))
    for e in ERR: print(e[-900:]); print('-'*40)
    return len(ERR)
if __name__=="__main__":
    n=_main()
    try:
        import procpool; procpool.shutdown()
    except Exception: pass
    sys.exit(1 if n else 0)          # 자동 빌드(GitHub Actions)에서 오류가 있으면 멈추도록

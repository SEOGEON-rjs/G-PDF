# G-PDF 아이콘 만들기 — 예전 아이콘(build/icon_src/G-PDF_old.ico)의 G 를 가져와 문서 모양 아이콘을 그림
# 결과: assets/G-PDF.ico (프로그램), assets/G-PDF_doc.ico (PDF 파일, 같은 그림), assets/G-PDF.png (512px)
import os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
from PIL import Image, ImageDraw, ImageFont, ImageFilter
RED=(217,48,37,255); FOLD=(244,178,170,255)
app=Image.open(os.path.join(ROOT,'build','icon_src','G-PDF_old.ico')); app.size=(256,256); app.load(); app=app.convert('RGBA')
gmark=app.crop((60,72,196,200)).copy()
px=gmark.load()
for yy in range(gmark.size[1]):
    for xx in range(gmark.size[0]):
        r,g_,b,a=px[xx,yy]
        if not (r>150 and g_<120 and b<110): px[xx,yy]=(255,255,255,255)  # G(빨강)만 남기고 흰색
FONT='/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
def draw(n, text=True, g=True):
    S=1024; im=Image.new('RGBA',(S,S),(0,0,0,0)); d=ImageDraw.Draw(im)
    L,T,R,B=170,40,854,984; f=200
    page=[(L,T),(R-f,T),(R,T+f),(R,B),(L,B)]
    sh=Image.new('RGBA',(S,S),(0,0,0,0)); ImageDraw.Draw(sh).polygon([(x+10,y+16) for x,y in page],fill=(0,0,0,70))
    im=Image.alpha_composite(im,sh.filter(ImageFilter.GaussianBlur(14))); d=ImageDraw.Draw(im)
    w=max(10,int(1024/n*0.9)) if n<48 else 14
    d.polygon(page,fill=(255,255,255,255),outline=(170,170,170,255),width=w)
    d.polygon([(R-f,T),(R-f,T+f),(R,T+f)],fill=FOLD,outline=(170,170,170,255),width=w)
    bt,bb=(560,860) if text else (520,860)
    d.rectangle([90,bt,934,bb],fill=RED)
    if text:
        fs=230; font=ImageFont.truetype(FONT,fs)
        tw=d.textlength('PDF',font=font); bx=d.textbbox((0,0),'PDF',font=font)
        d.text(((1024-tw)/2,(bt+bb)/2-(bx[1]+bx[3])/2),'PDF',font=font,fill=(255,255,255,255))
    if g:
        gs=360; gm=gmark.resize((gs,int(gs*gmark.size[1]/gmark.size[0])),Image.LANCZOS)
        im.alpha_composite(gm,(int((L+R-f)/2-gs/2+40),130))
    return im.resize((n,n),Image.LANCZOS)
sizes=[16,24,32,48,64,128,256]
imgs=[draw(n, text=n>=24, g=True) for n in sizes]   # 작은 크기에도 G 를 넣음 (16px 은 글자 없이 띠만)
for name in ('G-PDF.ico','G-PDF_doc.ico'):
    imgs[-1].save(os.path.join(ROOT,'assets',name),sizes=[(n,n) for n in sizes],append_images=imgs[:-1])
draw(512).save(os.path.join(ROOT,'assets','G-PDF.png'))
# preview sheet
sheet=Image.new('RGBA',(sum(sizes)+20*len(sizes)+20,276),(240,240,240,255)); x=20
for im in imgs: sheet.alpha_composite(im,(x,(276-im.size[1])//2)); x+=im.size[0]+20
sheet.save(os.path.join(ROOT,'build','doc_icon_preview.png'))

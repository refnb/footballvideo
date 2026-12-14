"""Render short, single-shot football analyses using original decoded frames and timed overlays."""
from pathlib import Path
import sys,json,subprocess as sp,functools
import cv2 as cv
import numpy as np
from PIL import Image,ImageDraw,ImageFont


def main(job,target):
    p=json.loads((job/'plan.json').read_text(encoding='utf-8-sig'))
    info=json.loads((job/'source.json').read_text(encoding='utf8'))
    pts=np.loadtxt(job/'pts.txt')
    segments=p['segments']
    W=int(p['width']);H=W*9//16;fps=int(p['fps'])
    if W%32 or fps<1:raise ValueError('Use width divisible by 32 and positive fps')
    end=0
    for a,b,i,j in segments:
        if a!=end or b<=a or not 0<=i<=j<len(pts):raise ValueError('Invalid edit segment')
        end=b
    n=round(end*fps)
    if target.exists():raise FileExistsError(target)
    fontfile=p.get('font') or next((q for q in ['C:/Windows/Fonts/msyhbd.ttc','/System/Library/Fonts/PingFang.ttc',
                       '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc'] if Path(q).exists()),None)
    if not fontfile:raise ValueError('Set font in plan.json to an installed Chinese font')
    @functools.lru_cache(16)
    def font(size):return ImageFont.truetype(fontfile,round(size*W/1280))
    def s(x):return round(x*W/1280)
    navy=(6,20,36,229);ice=(94,238,249);gold=(255,207,63)
    @functools.lru_cache(160)
    def texttile(text,sz,color,maxwidth):
        while font(sz).getlength(text)>s(maxwidth) and sz>13:sz-=1
        if font(sz).getlength(text)>s(maxwidth):raise ValueError('Split text: '+text)
        w=int(font(sz).getlength(text))+s(32);h=s(sz+26)
        im=Image.new('RGBA',(w,h),navy)
        d=ImageDraw.Draw(im)
        d.rectangle((0,0,s(3),h),ice)
        d.text((w//2,h//2),text,anchor='mm',font=font(sz),fill=color)
        arr=np.asarray(im)
        return arr[:,:,2::-1],arr[:,:,3:]/255.
    def label(x,y,text,size=26,color=ice,limit=580):
        a,al=texttile(text,size,color,limit);h,w=al.shape[:2]
        l=min(W-w,max(0,s(x)-w//2));u=min(H-h,max(0,s(y)-h//2))
        roi=frame[u:u+h,l:l+w]
        roi[:]=a*al+roi*(1-al)
    has_tracks=bool(p.get('ball') or p.get('player'))
    tracks=np.load(job/'tracks.npz') if has_tracks else {}
    paths={k:tracks[k] for k in tracks}
    if 'ball' in paths:
        inv=np.linalg.inv(paths['H'])
    cap=cv.VideoCapture(info['source'])
    current=-1
    command=['ffmpeg','-v','error','-n','-f','rawvideo','-pix_fmt','bgr24','-s',f'{W}x{H}','-r',str(fps),'-i','-',
             '-i',str(job/'mix.wav'),'-vf','scale=out_color_matrix=bt709,format=yuv420p','-colorspace','bt709',
             '-c:v','libx264','-preset','veryfast','-crf','16','-c:a','aac','-b:a','224k','-movflags','+faststart',str(target)]
    process=sp.Popen(command,stdin=sp.PIPE)
    try:
        for k in range(n):
            t=k/fps
            a,b,i,j=next(seg for seg in segments if seg[0]<=t<seg[1])
            sec=pts[i]+(pts[j]-pts[i])*(t-a)/(b-a)
            r=i+int(np.argmin(abs(pts[i:j+1]-sec)))
            if r<current or r-current>32:
                cap.set(cv.CAP_PROP_POS_FRAMES,r);current=r-1
            while current<r:
                ok,image=cap.read()
                if not ok:raise ValueError(f'Cannot read {r}')
                current+=1
            h,w=image.shape[:2];factor=min(W/w,H/h)
            dw,dh=round(w*factor),round(h*factor)
            left,top=(W-dw)//2,(H-dh)//2
            frame=np.zeros((H,W,3),np.uint8)
            frame[top:top+dh,left:left+dw]=cv.resize(image,(dw,dh))
            def pixel(v):return tuple(np.rint(v*factor+[left,top]).astype(int))
            if t>=p.get('card_start',end) and p.get('metrics'):
                frame=(cv.resize(cv.GaussianBlur(cv.resize(frame,(160,90)),(7,7),2),(W,H))*.42).astype('uint8')
                label(640,132,p['title'],39,gold,1080)
                for idx,(name,value,reason) in enumerate(p['metrics'][:6]):
                    label(360+560*(idx%2),260+115*(idx//2),name+'    '+value,31,ice,504)
            else:
                if 'ball' in paths and np.isfinite(paths['ball'][r]).all():
                    xy=[]
                    first=max(0,r-p.get('trail',40),max([0]+[i for i in p.get('trail_reset',[]) if i<=r]))
                    for f in range(first,r+1):
                        pt=paths['ball'][f]
                        if np.isfinite(pt).all():
                            v=paths['H'][r]@inv[f]@[*pt,1]
                            xy.append(pixel(v[:2]/v[2]))
                    if len(xy)>1:
                        glow=np.zeros_like(frame)
                        cv.polylines(glow,[np.int32(xy)],False,gold[::-1],s(6),cv.LINE_AA)
                        small=cv.resize(glow,(W//4,H//4),interpolation=cv.INTER_AREA)
                        cv.addWeighted(frame,1,cv.resize(cv.GaussianBlur(small,(7,7),1.5),(W,H)),1.3,0,frame)
                        cv.polylines(frame,[np.int32(xy)],False,gold[::-1],s(2),cv.LINE_AA)
                    cv.circle(frame,xy[-1],s(10),gold[::-1],s(2),cv.LINE_AA)
                if 'player' in paths and np.isfinite(paths['player'][r]).all():
                    x,y=pixel(paths['player'][r])
                    cv.ellipse(frame,(x,y),(s(36),s(10)),0,0,180,ice[::-1],s(3),cv.LINE_AA)
                    if p.get('player_label') and r<p.get('label_until',len(pts)):
                        label(x*1280/W,y*1280/W-p.get('label_offset',106),p['player_label'],21)
                label(*p.get('title_xy',[174,56]),p['title'],24,ice,292)
                if p.get('timer'):
                    f0,f1=p['timer']
                    if f0<=r<=f1:
                        label(*p.get('timer_xy',[203,561]),p.get('timer_label','计时')+f'   {pts[r]-pts[f0]:.2f} s',31,gold,355)
                for start,stop,text in p.get('hud',[]):
                    if start<=t<stop:label(*p.get('hud_xy',[1056,561]),text,24,ice,374)
            for cue in p['cues']:
                if cue['start']<=t<cue['end']:label(640,646,cue['text'],32,(255,255,255),1060)
            process.stdin.write(frame.tobytes())
    finally:
        cap.release()
        process.stdin.close()
        process.wait()
    if process.returncode:raise RuntimeError('Encoder failed')
    lines=['# '+p['title'],'','帧号从 0 起，按源视频 PTS 计时。','']
    for f,name in p.get('events',[]):lines.append(f'- {name}　F{f}　{pts[f]:.3f} 秒')
    if p.get('timer'):
        a,b=p['timer']
        lines.append(f'- {b-a} 帧间隔，{pts[b]-pts[a]:.3f} 秒')
    lines+=['','## 数据依据','']+[f'- {name}　{value}。{reason}' for name,value,reason in p['metrics']]
    lines+=['',p.get('notes','')]
    target.with_suffix('.md').write_text('\n'.join(lines),encoding='utf8')


if __name__=='__main__':
    main(Path(sys.argv[1]),Path(sys.argv[2]))

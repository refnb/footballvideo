"""Collect presentation timestamps, an overview, audio and a draft edit plan."""
import argparse, json, subprocess as sp
from pathlib import Path
import cv2 as cv
import numpy as np


def probe(src, *args):
    return json.loads(sp.check_output(['ffprobe','-v','error',*args,'-of','json',str(src)]))


def sheet(src, indices, folder, width):
    cap=cv.VideoCapture(str(src))
    if not cap.isOpened():
        raise ValueError('Cannot decode input')
    last=-1
    rows=[]
    for n in indices:
        if n-last>80:
            if not cap.set(cv.CAP_PROP_POS_FRAMES,int(n)):
                raise ValueError('Seek failed')
        else:
            for _ in range(last+1,n):
                cap.grab()
        ok,img=cap.read()
        if not ok:
            raise ValueError(f'Frame {n} unavailable; check PTS/decoder')
        last=n
        h=round(img.shape[0]*width/img.shape[1])
        a=cv.resize(img,(width,h),interpolation=cv.INTER_AREA)
        a=cv.copyMakeBorder(a,26,0,0,0,cv.BORDER_CONSTANT)
        cv.putText(a,f'F {n}',(10,19),0,.58,(255,230,120),1,cv.LINE_AA)
        rows.append(a)
    while len(rows)%3:
        rows.append(np.zeros_like(rows[0]))
    board=np.vstack([np.hstack(rows[i:i+3]) for i in range(0,len(rows),3)])
    (folder/'frames.jpg').write_bytes(cv.imencode('.jpg',board)[1].tobytes())
    cap.release()


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('video',type=Path)
    ap.add_argument('job',type=Path)
    ap.add_argument('--frames',type=int,nargs=2,metavar=('FIRST','LAST'))
    ap.add_argument('--count',type=int,default=15)
    ap.add_argument('--width',type=int,default=480)
    a=ap.parse_args()
    src=a.video.resolve(strict=True)
    folder=a.job
    folder.mkdir(exist_ok=True,parents=True)
    info=probe(src,'-show_streams','-show_format')
    vid=next(v for v in info['streams'] if v['codec_type']=='video')
    raw=probe(src,'-select_streams','v:0','-show_frames','-show_entries','frame=best_effort_timestamp_time')['frames']
    pts=np.array([float(v['best_effort_timestamp_time']) for v in raw])
    if len(pts)<2 or np.min(np.diff(pts))<=0:
        raise ValueError('Need increasing presentation timestamps; inspect discontinuities first')
    audio=any(s['codec_type']=='audio' for s in info['streams'])
    times=pts-pts[0]
    span=float(times[-1]+np.median(np.diff(times)))
    np.savetxt(folder/'pts.txt',times,fmt='%.9f')
    bounds=a.frames or (0,len(pts)-1)
    if not 0<=bounds[0]<=bounds[1]<len(pts) or not 1<=a.count<=48:
        ap.error('Expected valid inclusive frames and count 1..48')
    sheet(src,np.unique(np.linspace(*bounds,a.count).round().astype(int)),folder,a.width)
    result=dict(source=str(src),width=vid['width'],height=vid['height'],frames=len(pts),
                duration=span,first_pts=float(pts[0]),audio=audio,avg_fps=vid['avg_frame_rate'],
                irregular=bool(np.ptp(np.diff(times))>.0002))
    (folder/'source.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    if audio and not a.frames:
        sp.run(['ffmpeg','-v','error','-n','-i',str(src),'-map','0:a:0','-ar','48000','-ac','2',
                str(folder/'original.wav')],check=True)
    if not a.frames:
        draft=dict(title='进攻复盘',fps=60,width=1920,segments=[[0,span,0,len(pts)-1]],
                   events=[],player=[],ball=[],timer=[],cues=[],metrics=[],effects=[])
        with (folder/'plan.json').open('x',encoding='utf8') as fp:
            json.dump(draft,fp,ensure_ascii=False,indent=2)
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':
    main()

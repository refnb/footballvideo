"""Refine manually anchored source tracks and compensate for camera pan within one shot."""
import json,sys
from pathlib import Path
import numpy as np
import cv2 as cv


def refine(img,prev,guess,last,radius):
    pt=np.array(last,np.float32).reshape(1,1,2)
    seed=np.array(guess,np.float32).reshape(1,1,2)
    args=dict(winSize=(17,17),maxLevel=2)
    q,ok,_=cv.calcOpticalFlowPyrLK(prev,img,pt,seed,flags=cv.OPTFLOW_USE_INITIAL_FLOW,**args)
    if ok.item() and np.linalg.norm(q-guess)<radius:
        back,valid,_=cv.calcOpticalFlowPyrLK(img,prev,q,None,**args)
        if valid.item() and np.linalg.norm(back-pt)<1.6:
            return q.reshape(2)
    return guess


def main(job):
    src=json.loads((job/'source.json').read_text(encoding='utf8'))
    plan=json.loads((job/'plan.json').read_text(encoding='utf-8-sig'))
    keys={k:np.array(plan[k],float) for k in ['player','ball'] if plan.get(k)}
    if not keys:
        raise ValueError('Mark at least one track')
    n=src['frames']
    for a in keys.values():
        if not (a.shape[1]==3 and np.all(np.diff(a[:,0])>0) and a[0,0]>=0 and a[-1,0]<n and
                np.all(a[:,0]==np.floor(a[:,0]))):
            raise ValueError('Anchors must be sorted unique [frame,x,y] triplets')
    start=int(min(a[0,0] for a in keys.values()))
    end=int(max(a[-1,0] for a in keys.values()))
    tracks={k:np.full((n,2),np.nan) for k in keys}
    H=np.repeat(np.eye(3)[None],n,axis=0)
    cap=cv.VideoCapture(src['source'])
    cap.set(cv.CAP_PROP_POS_FRAMES,start)
    prev=None
    failures=[]
    for i in range(start,end+1):
        ok,f=cap.read()
        if not ok: raise ValueError(f'Lost frame {i}')
        img=cv.cvtColor(f,cv.COLOR_BGR2GRAY)
        if prev is not None:
            pts=cv.goodFeaturesToTrack(prev,500,.01,14)
            if pts is None or len(pts)<12: raise ValueError(f'Insufficient texture at {i}')
            q,ok,_=cv.calcOpticalFlowPyrLK(prev,img,pts,None,winSize=(17,17),maxLevel=3)
            m=ok.ravel()>0
            if m.sum()<12: raise ValueError(f'Check cut at {i}')
            mat,inliers=cv.findHomography(pts[m],q[m],cv.RANSAC,1.75)
            if mat is None or inliers.sum()<max(12,m.sum()*.35):
                raise ValueError(f'Unstable camera model at {i}. Split shots or use manual overlay.')
            H[i]=mat@H[i-1]
        for k,a in keys.items():
            if not a[0,0]<=i<=a[-1,0]: continue
            guess=np.array([np.interp(i,a[:,0],col) for col in a.T[1:]])
            if i not in a[:,0]:
                xy=refine(img,prev,guess,tracks[k][i-1],5 if k=='ball' else 12)
                if xy is guess: failures.append((k,i))
                guess=xy
            tracks[k][i]=guess
        prev=img
    cap.release()
    np.savez(job/'tracks.npz',H=H,**tracks)
    (job/'interpolated.json').write_text(json.dumps(failures))
    print('Check interpolated points:',len(failures))

if __name__=='__main__':
    main(Path(sys.argv[1]))

"""Place timed voice and effects. Require a deliberate audio choice for each job."""
import argparse,asyncio,json,subprocess as sp
from pathlib import Path
import numpy as np

R=48000


def read(file,fx='anull'):
    cmd=['ffmpeg','-v','error','-i',str(file),'-vn','-af',fx,'-ac','2','-ar',str(R),'-f','f32le','-']
    return np.frombuffer(sp.check_output(cmd),np.float32).reshape(-1,2)


def writeat(buf,t,a):
    start=round(t*R)
    if not 0<=start<len(buf): raise ValueError('Cue outside output')
    count=min(len(a),len(buf)-start)
    buf[start:start+count]+=a[:count]


def tone(kind):
    z=np.arange(round(R*.45))/R
    rng=np.random.default_rng(5)
    if kind=='kick':
        y=.34*np.sin(2*np.pi*(70*z+2*(1-np.exp(-65*z))))*np.exp(-18*z)+.07*rng.normal(size=len(z))*np.exp(-80*z)
    elif kind=='ping':
        y=.052*np.sin(2*np.pi*830*z)*np.exp(-16*z)
    elif kind=='sweep':
        y=np.convolve(rng.normal(size=len(z)),np.ones(15)/15,'same')*.09*np.sin(np.pi*z/.45)**2
    else:raise ValueError(kind)
    return y[:,None]


async def synth(cue,voice,target):
    import edge_tts
    await edge_tts.Communicate(cue.get('speak',cue['text']),voice,rate=cue.get('rate','+5%'),
                               pitch=cue.get('pitch','+0Hz')).save(str(target))


def mix(job,voice):
    p=json.loads((job/'plan.json').read_text(encoding='utf-8-sig'))
    length=p['segments'][-1][1]
    out=np.zeros((round(length*R),2),np.float32)
    env=np.ones(len(out),np.float32)
    music=out.copy()
    if 'bed' in p:
        a=read(job/p['bed'])
        if abs(len(a)/R-length)>.08:raise ValueError('Align bed to full output timeline')
        writeat(music,0,a)
    elif json.loads((job/'source.json').read_text(encoding='utf8'))['audio'] and not p.get('omit_original'):
        raise ValueError('Original audio present. Prepare aligned bed, or document user-requested removal.')
    for i,cue in enumerate(p['cues']):
        t,end=cue['start'],cue['end']
        if not 0<=t<end<=length: raise ValueError(f'Invalid window {i}')
        if cue.get('subtitle_only'):continue
        path=job/cue['audio'] if 'audio' in cue else job/f'voice-{i:03}.mp3'
        if not path.exists():
            if not voice or 'audio' in cue: raise FileNotFoundError(path)
            asyncio.run(synth(cue,voice,path))
        a=read(path)
        nz=np.flatnonzero(np.abs(a).max(1)>.004)
        if not len(nz):raise ValueError(f'Silent voice cue {i}')
        a=a[max(0,nz[0]-1440):nz[-1]+2400]
        dur=len(a)/R
        print(i,round(t,3),round(t+dur,3))
        if t+dur>end+.001:raise ValueError(f'Cue {i} too long by {t+dur-end:.3f}s, adjust edit or voice')
        a=.125*a/max(.001,np.sqrt(np.mean(a*a)))
        writeat(out,t,np.tanh(a))
        l=max(0,int((t-.14)*R));r=min(len(out),int((t+dur+.24)*R))
        env[l:r]=np.minimum(env[l:r],np.interp(np.arange(l,r)/R,[t-.14,t,t+dur,t+dur+.24],[1,.45,.45,1]))
    out+=music*env[:,None]
    for t,kind in p.get('effects',[]):
        writeat(out,t,tone(kind) if kind in ['kick','sweep','ping'] else read(job/kind))
    if not np.any(out): raise ValueError('Empty mix')
    sp.run(['ffmpeg','-v','error','-y','-f','f32le','-ar',str(R),'-ac','2','-i','-',
            '-af','loudnorm=I=-15:TP=-1.6:LRA=8','-ar',str(R),str(job/'mix.wav')],input=out.tobytes(),check=True)


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('job',type=Path)
    ap.add_argument('--online-voice',help='Send narration text for online speech only when authorized')
    args=ap.parse_args()
    mix(args.job,args.online_voice)

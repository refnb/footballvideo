"""Build local workbench deliveries from verified player-clock cuts."""
import json
import shutil
import subprocess as sp
import sys
import textwrap
import wave
from pathlib import Path


ROOT = Path(__file__).resolve().parent
REEL = ROOT / '.agents/skills/football-player-reel/scripts/reel.py'
FF = ['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-xerror', '-n']


def run(directory, args, timeout=21600):
    result = sp.run(args, cwd=directory, stdin=sp.DEVNULL, capture_output=True,
                    creationflags=getattr(sp, 'CREATE_NO_WINDOW', 0), timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr.decode('utf-8', 'replace')[-1200:])
    return result.stdout


def probe(path):
    data = json.loads(run(path.parent, ['ffprobe', '-v', 'error', '-protocol_whitelist', 'file',
                                       '-show_entries', 'stream=codec_type,width,height,duration',
                                       '-of', 'json', path], timeout=60))
    streams = data['streams']
    video = next(x for x in streams if x['codec_type'] == 'video')
    duration = float(video['duration'])
    audio = next((x for x in streams if x['codec_type'] == 'audio'), None)
    if audio and abs(float(audio['duration']) - duration) > .15:
        raise ValueError('音画时长不一致。')
    return video['width'], video['height'], duration, bool(audio)


def clean(text):
    # ASS treats backslashes, braces and newlines as control sequences.
    return ' '.join(str(text or '').split()).translate(str.maketrans('\\{}', '＼｛｝')).replace('\0', '')


def stamp(seconds):
    minutes, ticks = divmod(round(seconds * 100), 6000)
    return f'{minutes // 60}:{minutes % 60:02}:{ticks // 100:02}.{ticks % 100:02}'


def graphics(directory, spec, width, height, starts, scenes, cuts):
    h = max(720, round(720 * height / width))
    w = round(width * h / height)
    doc = [f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Tag,Microsoft YaHei,27,&H00FFFFFF,&H00FFFFFF,&H0019160C,&H0019160C,-1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
Style: Line,Microsoft YaHei,37,&H00FFFFFF,&H00FFFFFF,&H00181008,&H60000000,-1,0,0,0,100,100,0,0,1,2.4,1,2,24,24,46,1
[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text"""]
    name, number = clean(spec['name'])[:12], clean(spec['number'])[:3]
    right = w - 32
    left = right - 88 - max(92, len(name) * 28 + 28)
    for i, (start, stop) in enumerate(zip(starts, starts[1:])):
        span = f'{stamp(start)},{stamp(min(stop, start + 3.8))},Tag,,0,0,0,,'
        doc.extend([
            rf'Dialogue: 0,{span}{{\an7\pos(0,0)\fad(60,120)\p1\1c&H2C1B0A&\alpha&H28&}}m {left} 30 l {right} 30 {right} 80 {left} 80',
            rf'Dialogue: 1,{span}{{\an7\pos(0,0)\fad(60,120)\p1\1c&H45CBFF&}}m {left} 30 l {left+85} 30 {left+73} 80 {left} 80',
            rf'Dialogue: 2,{span}{{\pos({left+38},55)\fad(60,120)\1c&H2C1B0A&}}#{number}',
            rf'Dialogue: 2,{span}{{\pos({(left + 80 + right)//2},55)\fad(60,120)}}{name}',
        ])
        if cuts[i].get('run'):
            sample = f"插上选段 {i+1}/{len(cuts)} · {clean(cuts[i]['run'])}"
            doc.append(rf'Dialogue: 2,{span}{{\an6\pos({right},104)\fs23\bord2\fad(60,120)}}{sample}')
    for scene in scenes:
        start, duration, text = scene['start'], scene['duration'], scene['text']
        if text:
            rows = textwrap.wrap(text, width=min(24, (w-90)//37))
            end = start + min(duration, max(2, scene.get('spoken', 0) + .3, len(text) / 5))
            caption = r'\N'.join(rows)
            doc.append(rf'Dialogue: 3,{stamp(start)},{stamp(end)},Line,,0,0,0,,{{\fad(70,100)}}{caption}')
    (directory / 'graphics.ass').write_text('\n'.join(doc) + '\n', encoding='utf-8')


def duo_lines(cut, start, duration, index):
    """One exchange per play. Without visual review, invite observation only."""
    seconds = round(duration, 4)
    if seconds < 2:
        return []
    question, reply = clean(cut.get('commentary')), clean(cut.get('reply'))
    budget = min(30, seconds * 4)
    if not question or len(question) > budget:
        prompts = [('下一脚怎么选？', '先看谁来补，谁能接。'),
                   ('空当在哪儿？', '看防线往哪边移。'),
                   ('只盯球够吗？', '还得看远端的跑位。')]
        question, reply = prompts[index % len(prompts)]
        if seconds < 5:
            question = '先看站位。'
    if seconds < 5 or not reply or len(question) + len(reply) > budget:
        return [dict(start=start, duration=duration, text=question, speaker=0)]
    # Initial subtitle timing also works when the computer has no speech engine.
    split = min(duration - 2, max(1.7, len(question) / 4 + .3))
    return [dict(start=start, duration=split, text=question, speaker=0),
            dict(start=start + split, duration=duration - split, text=reply, speaker=1)]


def run_lines(cut, start, duration, trio):
    """Keep the setup, explanation and optional reaction inside one verified run."""
    texts = [clean(cut['commentary']), clean(cut['reply'])]
    if trio and clean(cut.get('reaction')):
        texts.append(clean(cut['reaction']))
    while len(texts) > 1 and sum(map(len, texts)) > round(duration, 4) * 4:
        texts.pop()
    weight = sum(map(len, texts))
    lines = []
    for index, text in enumerate(texts):
        span = duration * len(text) / weight
        lines.append(dict(start=start, duration=span, text=text, speaker=index if trio else 0))
        start += span
    return lines


def commentary(directory, scenes, duration, sound, duo=False):
    """Fit each offline voice to its own play without cutting a word."""
    host = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/native/powershell/pwsh.exe'
    if not host.is_file():
        host = shutil.which('pwsh') or 'powershell.exe'
    (directory / 'voice.json').write_text(json.dumps(scenes, ensure_ascii=False), encoding='utf-8')
    run(directory, [host, '-NoProfile', '-NonInteractive', '-File', ROOT / 'speak.ps1'],
        timeout=30 + len(scenes) * 10)
    lengths = []
    for i, scene in enumerate(scenes):
        if not scene['text']:
            lengths.append(0)
            continue
        path = directory / f'voice-{i}.wav'
        with wave.open(str(path), 'rb') as wav:
            lengths.append(wav.getnframes() / wav.getframerate())
    if duo:
        for i, reply in enumerate(scenes):
            if reply['speaker'] != 1 or not lengths[i-1] or not lengths[i]:
                continue
            question = scenes[i-1]
            span = question['duration'] + reply['duration']
            # Reserve the same breathing room as the mixer, then fit both complete takes.
            share = (span - .5) * lengths[i-1] / (lengths[i-1] + lengths[i])
            question['duration'] = min(lengths[i-1] + .4, share + .25)
            reply['start'] = question['start'] + question['duration']
            reply['duration'] = span - question['duration']
    takes = []
    for i, (scene, seconds) in enumerate(zip(scenes, lengths)):
        speed = max(1., seconds / max(.01, scene['duration'] - .25))
        if seconds > 0 and speed <= 1.45:
            scene['spoken'] = seconds / speed
            takes.append((directory / f'voice-{i}.wav', scene['start'], speed))
    if not takes:
        return []

    args, graph, cursor = [], [], 0.
    for i, (path, start, speed) in enumerate(takes, 1):
        args.extend(['-i', path])
        end = takes[i][1] if i < len(takes) else duration
        delay = round((start - cursor + .1) * 1000)
        graph.append(f'[{i}:a]atempo={speed:.4f},adelay={delay}:all=1,apad,atrim=duration={end-cursor:.5f}[t{i}]')
        cursor = end
    labels = ''.join(f'[t{i+1}]' for i in range(len(takes)))
    voices = f'{labels}concat=n={len(takes)}:v=0:a=1,aresample=48000,aformat=channel_layouts=stereo'
    if sound:
        graph.extend([voices + ',asplit[voice][key]',
                      '[0:a][key]sidechaincompress=threshold=0.035:ratio=2.5:attack=10:release=320[bed]',
                      '[bed][voice]amix=inputs=2:normalize=0:duration=longest,alimiter=limit=0.95:latency=1[out]'])
    else:
        graph.append(voices + '[out]')
    (directory / 'mix.txt').write_text(';\n'.join(graph), encoding='ascii')
    return args + ['-/filter_complex', 'mix.txt', '-map', '0:v:0', '-map', '[out]', '-c:a', 'aac', '-b:a', '192k']


def render(source: Path, directory: Path, spec: dict, cuts: list, update) -> tuple[dict, str]:
    source, directory = source.resolve(), directory.resolve()
    if any(directory.iterdir()):
        raise ValueError('制作目录已有文件，请新建任务。')
    update(70, '按回合从原片剪出原速片段，校验原声版')
    manifest = directory / 'plan.json'
    manifest.write_text(json.dumps({'player': spec['name'], 'cuts': cuts}, ensure_ascii=False), encoding='utf-8')
    run(directory, [sys.executable, '-B', REEL, source, 'clips',
                    '--start', str(min(c['start'] for c in cuts)),
                    '--end', str(max(c['end'] for c in cuts)), '--cuts', manifest])
    original = directory / 'clips/reel.mp4'
    files = {'original': original}
    width, height, duration, sound = probe(original)
    note = '' if sound else '原片没有音轨。'
    if spec['style'] == 'natural':
        return files, note + '原速版已通过完整解码校验。'

    report = json.loads((directory / 'clips/cuts.json').read_text(encoding='utf-8'))
    starts = [entry['reel_start'] for entry in report['cuts']] + [duration]
    scenes = []
    used_prompts = False
    for i, cut in enumerate(cuts):
        if spec['style'] in ('trio', 'story') and clean(cut.get('commentary')) and clean(cut.get('reply')):
            scenes.extend(run_lines(cut, starts[i], starts[i+1] - starts[i], spec['style'] == 'trio'))
            continue
        if spec['style'] == 'duo':
            dialogue = duo_lines(cut, starts[i], starts[i+1] - starts[i], i)
            if dialogue and dialogue[0]['text'] != clean(cut.get('commentary')):
                used_prompts = True
            scenes.extend(dialogue)
            continue
        text = clean(cut.get('commentary'))[:60]
        if not text and i == 0:
            text = f"来看{clean(spec['name'])[:12]}。"
        scenes.append(dict(start=starts[i], duration=starts[i+1]-starts[i], text=text,
                           speaker=i % 3 if spec['style'] == 'trio' and 'reply' not in cut else 0))
    if spec['style'] == 'duo':
        if used_prompts:
            note += '已用观察提示引导看球。'
        if len(scenes) < 2 * len(cuts):
            note += '时段短或台词不合适的回合仅留一句或现场声。'
    update(82, '生成本机中文解说，按回合对齐原声')
    try:
        mix = commentary(directory, scenes, duration, sound, spec['style'] == 'duo') if scenes else []
    except (RuntimeError, OSError, sp.TimeoutExpired, wave.Error, EOFError):
        mix = []
    if not scenes:
        note += '仅添加球员名牌。'
    elif not mix:
        note += '语音不可用或时段太短，仅加字幕。'
    elif any(scene['text'] and 'spoken' not in scene for scene in scenes):
        note += '部分回合台词过长，仅显示字幕。'
    else:
        note += '已使用本机中文配音。'

    update(88, '合成姓名、号码和解说字幕')
    graphics(directory, spec, width, height, starts, scenes, cuts)
    final = directory / 'highlight.mp4'
    audio = mix or ['-map', '0:v:0', '-map', '0:a:0?', '-c:a', 'copy']
    run(directory, FF + ['-i', original] + audio +
        ['-vf', 'ass=graphics.ass', '-c:v', 'libx264', '-crf', '16', '-preset', 'veryfast',
         '-fps_mode', 'vfr', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', final])
    update(96, '逐帧解码检查完整成片和声音')
    w, h, seconds, has_audio = probe(final)
    if (w, h) != (width, height) or abs(seconds - duration) > .15 or has_audio != (sound or bool(mix)):
        raise ValueError('成片尺寸、时长或音轨异常。')
    run(directory, FF + ['-i', final, '-f', 'null', '-'])
    files['final'] = final
    return files, note + '成片与原速版均已验片。'

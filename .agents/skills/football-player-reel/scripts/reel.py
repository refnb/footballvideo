"""Review a local match by player time or cut an ordered list of verified plays."""
import argparse
import json
import math
import subprocess as sp
from pathlib import Path

FF = ['ffmpeg', '-nostdin', '-hide_banner', '-v', 'error', '-xerror', '-n']


def probe(src):
    raw = sp.check_output(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file',
                           '-show_entries', 'stream=codec_type,duration:format=duration',
                           '-of', 'json', str(src)])
    info = json.loads(raw)
    video = next(s for s in info['streams'] if s['codec_type'] == 'video')
    duration = float(video.get('duration') or info['format']['duration'])
    return duration, any(s['codec_type'] == 'audio' for s in info['streams'])


def source(src, start, end):
    return ['-ss', str(start), '-t', str(end - start), '-protocol_whitelist', 'file', '-i', str(src)]


def review(src, out, start, end, step):
    if not math.isfinite(step) or step <= 0:
        raise ValueError('Choose a positive sample interval')
    # Keep decoded frame times for the labels, including non-integer seeks.
    font = r"fontfile='C\:/Windows/Fonts/consola.ttf':" if Path('C:/Windows/Fonts/consola.ttf').is_file() else ''
    filters = (f"select='gte(t,selected_n*{step})',scale=540:-2,"
               f"drawtext={font}text='%{{pts\\:hms\\:{start}}}':fontsize=18:fontcolor=white:"
               "box=1:boxcolor=black@0.8:x=6:y=h-th-6,tile=3x4:padding=2")
    out.mkdir(parents=True)
    sp.run(FF + source(src, start, end) + ['-map', '0:v:0', '-an', '-vf', filters,
           '-fps_mode', 'vfr', '-q:v', '3', str(out / 'review-%04d.jpg')], check=True)
    pages = len(list(out.glob('review-*.jpg')))
    if not pages:
        raise ValueError('No frames decoded in this range')
    print(f'{pages} contact sheets, {start:g} to {end:g}s, sampled every {step:g}s')


def export(src, out, start, end, audio, manifest):
    data = json.loads(manifest.read_text(encoding='utf-8-sig'))
    player, cuts = data['player'], data['cuts']
    if not isinstance(player, str) or not player.strip() or not isinstance(cuts, list) or not cuts:
        raise ValueError('Missing player or verified plays')
    seen = []
    for i, cut in enumerate(cuts, 1):
        a, b = cut['start'], cut['end']
        if type(a) not in (int, float) or type(b) not in (int, float) or not start <= a < b <= end:
            raise ValueError(f'Play {i} outside the requested range')
        if any(a < y and b > x for x, y in seen):
            raise ValueError(f'Play {i} overlaps another play')
        if not all(isinstance(cut.get(k), str) and cut[k].strip() for k in ['action', 'evidence']):
            raise ValueError(f'Play {i} needs an observed action and identification evidence')
        seen.append((a, b))

    out.mkdir(parents=True)
    total, entries, filenames = 0., [], []
    for i, (cut, (a, b)) in enumerate(zip(cuts, seen), 1):
        name = f'play-{i:03d}.mp4'
        dest = out / name
        cmd = FF + source(src, a, b) + ['-map', '0:v:0', '-map_metadata', '-1', '-map_chapters', '-1',
              '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-c:v', 'libx264', '-crf', '17',
              '-preset', 'veryfast', '-pix_fmt', 'yuv420p', '-fps_mode', 'vfr']
        if audio:
            cmd += ['-map', '0:a:0', '-af', 'aresample=async=1:first_pts=0', '-c:a', 'aac', '-b:a', '192k']
        sp.run(cmd + [str(dest)], check=True)
        length, sound = probe(dest)
        if abs(length - (b - a)) > .15 or audio != sound:
            raise ValueError(f'Check duration or sound of play {i}')
        entries.append(dict(file=name, start=a, end=b, reel_start=round(total, 4),
                            action=cut['action'], evidence=cut['evidence']))
        filenames.append(f"file '{name}'\nduration {length}\n")
        total += length

    playlist = out / 'plays.ffconcat'
    playlist.write_text(''.join(filenames), encoding='ascii')
    reel = out / 'reel.mp4'
    cmd = FF + ['-copyts', '-f', 'concat', '-safe', '1', '-i', str(playlist), '-c:v', 'copy']
    if audio:
        # AAC priming frames overlap at joins. Align audio to the video timeline.
        cmd += ['-af', f'aresample=async=1:min_hard_comp=0.001:first_pts=0,atrim=duration={total}',
                '-c:a', 'aac', '-b:a', '192k']
    sp.run(cmd + ['-movflags', '+faststart', str(reel)], check=True)
    length, sound = probe(reel)
    if abs(total - length) > .15 or audio != sound:
        raise ValueError('Unexpected reel duration or missing audio')
    sp.run(FF + ['-i', str(reel), '-f', 'null', '-'], check=True)
    report = dict(player=player, source=src.name, range=[start, end], cuts=entries,
                  duration=length, audio=sound)
    (out / 'cuts.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    print(f'{len(entries)} plays, {length:.3f}s, audio={sound}, decoded {reel}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('video', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--start', type=float, required=True)
    parser.add_argument('--end', type=float, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--step', type=float)
    mode.add_argument('--cuts', type=Path)
    args = parser.parse_args()
    src, out = args.video.resolve(), args.out.resolve()
    if not src.is_file() or out.exists():
        parser.error('Choose a local video and a new output directory')
    try:
        duration, audio = probe(src)
        if not 0 <= args.start < args.end <= duration:
            parser.error(f'Time range must be within 0 to {duration:g} seconds')
        if args.cuts:
            export(src, out, args.start, args.end, audio, args.cuts)
        else:
            review(src, out, args.start, args.end, args.step)
    except (ValueError, TypeError, KeyError, StopIteration, OSError, sp.CalledProcessError) as exc:
        parser.error(f'Check video, plan and media tools. {exc}')


if __name__ == '__main__':
    main()

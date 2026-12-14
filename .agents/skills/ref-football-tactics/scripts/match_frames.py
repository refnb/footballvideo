"""Export a time-aligned match frame sequence for review and native-detail crops."""
import argparse
import json
from pathlib import Path
import subprocess


def extract(video, output):
    info = json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
        'stream=width,height,avg_frame_rate,duration,r_frame_rate', '-of', 'json', str(video)
    ]))['streams'][0]
    if output.exists() and any(output.iterdir()):
        raise FileExistsError(f'Use an empty directory to avoid overwriting frames: {output}')
    for folder in ('hd', 'hi'):
        (output / folder).mkdir(parents=True, exist_ok=True)
    subprocess.run([
        'ffmpeg', '-nostdin', '-n', '-v', 'error', '-i', str(video),
        '-vf', 'fps=30,scale=1920:-2:flags=lanczos', '-q:v', '2', '-start_number', '0',
        str(output / 'hd/%04d.jpg'), '-vf', 'fps=30', '-q:v', '2', '-start_number', '0',
        str(output / 'hi/%04d.jpg')
    ], check=True)
    files = sorted(p.name for p in (output / 'hd').glob('*.jpg'))
    if not files or files != sorted(p.name for p in (output / 'hi').glob('*.jpg')):
        raise ValueError('The review and native frame sequences do not match')
    manifest = dict(source_stream=info, review_fps=30, first_frame=0, frame_count=len(files))
    (output / 'frames.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('video', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(extract(args.video, args.output))

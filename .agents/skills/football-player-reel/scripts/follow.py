"""Follow one manually marked patch through a short shot for visual review only."""
import argparse
from pathlib import Path

import cv2 as cv
import numpy as np


def locate(frame, box, first, recent):
    x, y, w, h = box
    dx, dy = max(8, w // 2), max(6, h // 3)
    left, top = max(0, x - dx), max(0, y - dy)
    area = frame[top:y + h + dy, left:x + w + dx]
    scores = cv.matchTemplate(area, recent, cv.TM_CCOEFF_NORMED)
    _, score, _, (u, v) = cv.minMaxLoc(scores)
    patch = area[v:v + h, u:u + w]
    # Check the original patch too, so gradual drift cannot redefine the target.
    if score < .55 or cv.matchTemplate(patch, first, cv.TM_CCOEFF_NORMED).item() < .32:
        return None
    # Shape alone can match an opponent. Compare the shirt area of a full-body box.
    shirt = np.s_[h // 4:5 * h // 8, w // 4:3 * w // 4]
    if np.linalg.norm(first[shirt].mean((0, 1)) - patch[shirt].mean((0, 1))) > 85:
        return None
    return (left + u, top + v, w, h), cv.addWeighted(recent, .65, patch, .35, 0)


def thumbnail(frame, box, seconds, lost):
    x, y, w, h = box
    height, width = frame.shape[:2]
    scale = min(480 / width, 270 / height)
    tile = np.zeros((300, 480, 3), np.uint8)
    a, b = max(1, round(width * scale)), max(1, round(height * scale))
    tile[30:30 + b, :a] = cv.resize(frame, (a, b), interpolation=cv.INTER_AREA)
    color = (0, 0, 255) if lost else (0, 230, 255)
    cv.rectangle(tile, (int(x * scale), 30 + int(y * scale)),
                 (int((x + w) * scale), 30 + int((y + h) * scale)), color, 2)
    note = 'LOST - last position' if lost else 'check player'
    cv.putText(tile, f'+{seconds:.3f}s   {note}', (9, 21), 0, .58, color, 1, cv.LINE_AA)
    return tile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('video', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--box', type=int, nargs=4, required=True, metavar=('X', 'Y', 'W', 'H'))
    args = parser.parse_args()
    if not args.video.is_file():
        parser.error('Provide a local video file.')
    cap = cv.VideoCapture(str(args.video.resolve()), cv.CAP_FFMPEG)
    try:
        ok, frame = cap.read()
        if not ok:
            parser.error('Cannot decode the first frame.')
        height, width = frame.shape[:2]
        x, y, w, h = box = args.box
        if min(x, y) < 0 or min(w, h) < 4 or x + w > width or y + h > height:
            parser.error(f'Box must be at least 4x4 inside the {width}x{height} first frame.')
        first = recent = frame[y:y + h, x:x + w].copy()
        if first.std(axis=(0, 1)).max() < 5:
            parser.error('Too little detail. Include the shirt and shorts in the box.')
        if args.out.exists():
            parser.error('Choose a new output directory.')
        args.out.mkdir(parents=True)
        start = cap.get(cv.CAP_PROP_POS_MSEC)
        last, sample, page = -1, 0, 1
        tiles = []
        while True:
            seconds = (cap.get(cv.CAP_PROP_POS_MSEC) - start) / 1000
            if not np.isfinite(seconds) or seconds <= last:
                parser.error('Missing or non-increasing frame timestamps. Check the source.')
            lost = False
            if last >= 0:
                match = locate(frame, box, first, recent) if frame.shape[:2] == (height, width) else None
                lost = match is None
                if match:
                    box, recent = match
            more, following = cap.read() if not lost else (False, None)
            if seconds >= sample or not more:
                tiles.append(thumbnail(frame, box, seconds, lost))
                sample = (int(seconds * 2) + 1) / 2
            if len(tiles) == 12 or not more:
                while len(tiles) % 3:
                    tiles.append(np.zeros_like(tiles[0]))
                sheet = np.vstack([np.hstack(tiles[i:i + 3]) for i in range(0, len(tiles), 3)])
                (args.out / f'follow-{page:03d}.jpg').write_bytes(cv.imencode('.jpg', sheet)[1].tobytes())
                tiles.clear()
                page += 1
            if lost:
                parser.exit(1, f'Lost at +{seconds:.3f}s. Red shows the last position. Recheck manually.\n')
            if not more:
                print(f'Followed to +{seconds:.3f}s. Verify identity manually, especially at crossings.')
                return
            frame, last = following, seconds
    finally:
        cap.release()


if __name__ == '__main__':
    main()

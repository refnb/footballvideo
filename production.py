"""Persistent, single-worker production queue for the local match desk."""

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from queue import Queue


ROOT = Path(__file__).resolve().parent.parent / '足球'
MEDIA = {'.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.mts', '.ts'}
STYLES = ('', 'natural', 'live', 'defence', 'tactics', 'story', 'trio', 'duo')


class Invalid(ValueError):
    """A safe, actionable message for the person at the desk."""


def seconds(value):
    if type(value) not in (int, float) or not 0 <= value < 1_000_000:
        raise Invalid('请检查时间，使用有效的非负秒数。')
    return value


def validate(body):
    spec = {}
    for key, limit in [('name', 48), ('color', 24), ('number', 3), ('focus', 2000),
                       ('style', 12), ('mode', 8), ('basis', 8), ('requestId', 36)]:
        value = body.get(key)
        if not isinstance(value, str) or len(value) > limit or '\x00' in value:
            raise Invalid('请检查球员、动作和时间设置。重点描述最多 2000 字。')
        spec[key] = value.strip()
    if not spec['name'] or not spec['color'] or not re.fullmatch('[0-9]{1,3}', spec['number']):
        raise Invalid('请填球衣颜色、号码和姓名。')
    if (spec['style'] not in STYLES or spec['basis'] not in ('player', 'field')
            or spec['mode'] not in ('auto', 'direct')
            or not re.fullmatch('[a-f0-9-]{32,36}', spec['requestId'])):
        raise Invalid('请检查本次制作方式。')
    start = seconds(body.get('start'))
    end = None if body.get('end') is None else seconds(body['end'])
    if end is not None and end <= start:
        raise Invalid('请检查开始和结束时间。')
    if spec['basis'] == 'field' and (end is None or end >= 86400 or spec['mode'] != 'auto'):
        raise Invalid('现场时间请使用自动找球，同日填写完整起止时间。')
    src = body.get('source')
    if not isinstance(src, dict) or not isinstance(src.get('name'), str):
        raise Invalid('请重新选择比赛原片。')
    name, size, samples = src['name'], src.get('size'), src.get('samples')
    if (not name or len(name) > 255 or any(c in name for c in '/\\:\x00')
            or Path(name).is_reserved() or Path(name).suffix.lower() not in MEDIA
            or type(size) is not int or size < 1 or not isinstance(samples, list)
            or len(samples) != 3 or any(not isinstance(s, str) or not re.fullmatch('[0-9a-f]{64}', s)
                                       for s in samples)):
        raise Invalid('请选择完整的本地视频，例如 MP4、MOV 或 MKV。')
    return dict(spec, start=start, end=end, source=name, size=size, samples=samples)


def matches(path, spec):
    try:
        if not path.is_file() or path.stat().st_size != spec['size']:
            return False
        last = max(0, spec['size'] - 4096)
        with path.open('rb') as f:
            for offset, digest in zip((0, last // 2, last), spec['samples']):
                f.seek(offset)
                if hashlib.sha256(f.read(4096)).hexdigest() != digest:
                    return False
        return True
    except OSError:
        return False


def probe(path):
    # Reject playlists and indirect network inputs before any editing.
    result = subprocess.run([
        'ffprobe', '-v', 'error', '-protocol_whitelist', 'file',
        '-format_whitelist', 'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts',
        '-select_streams', 'V:0', '-show_entries', 'stream=width,height,duration:format=duration',
        '-of', 'json', str(path)], timeout=60, capture_output=True,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        data = json.loads(result.stdout)
        video = data['streams'][0]
        duration = float(video.get('duration') or data['format']['duration'])
        if video['width'] and video['height'] and math.isfinite(duration) and duration > 0:
            return duration
    except (ValueError, IndexError, KeyError, TypeError):
        pass
    raise Invalid('读不到视频画面或时长。请确认下载完成，或换成可播放的 MP4。')


def check_cuts(cuts, bounds, manual):
    if not isinstance(cuts, list) or not 1 <= len(cuts) <= 300:
        raise Invalid('请提供 1 至 300 段已核对的回合。')
    clean = []
    for cut in cuts:
        if not isinstance(cut, dict):
            raise Invalid('请检查每个回合的起止时间。')
        a, b = seconds(cut.get('start')), seconds(cut.get('end'))
        if not bounds[0] <= a < b <= bounds[1] or b - a < .1:
            raise Invalid('回合需在指定范围内，且每段至少 0.1 秒。')
        if any(a < c['end'] and b > c['start'] for c in clean):
            raise Invalid('片段有重叠，请合并或调整切点。')
        item = dict(start=a, end=b)
        if manual:
            item.update(evidence='用户确认的播放器范围', action='指定片段', commentary='')
        else:
            if 'run' in cut:
                item['run'] = cut['run']
            for key in ('action', 'evidence', 'commentary', 'reply', 'reaction'):
                if key in ('reply', 'reaction') and key not in cut:
                    continue
                value = cut.get(key, '')
                if not isinstance(value, str) or len(value) > 500 or (key in ('action', 'evidence') and not value.strip()):
                    raise Invalid('选片依据不足，请在工作台核对回合。')
                item[key] = value.strip()
        clean.append(item)
    return clean


def public(job):
    return {key: job[key] for key in (
        'id', 'created', 'status', 'progress', 'message', 'name', 'color', 'number', 'focus',
        'style', 'mode', 'basis', 'start', 'end', 'source', 'range', 'duration', 'files', 'cuts')}


class Production:
    def __init__(self, root=ROOT):
        self.folder = root / 'processed' / '工作台任务'
        self.inputs = (root / '原片', Path.home() / 'Downloads', Path('D:/BaiduNetdiskDownload'))
        self.jobs = {}
        self.lock = threading.RLock()
        self.queue = Queue()
        for receipt in self.folder.glob('*/job.json'):
            try:
                job = json.loads(receipt.read_text(encoding='utf-8'))
                if not re.fullmatch('[a-f0-9]{32}', receipt.parent.name) or receipt.parent.name != job['id']:
                    continue
                if job['status'] in ('upload', 'receiving', 'running'):
                    self.save(job, status='failed', message='上次制作中断。可重试，未传完的原片请重新选取。')
                self.jobs[job['id']] = job
                if job['status'] == 'queued':
                    self.queue.put(job['id'])
            except (OSError, ValueError, KeyError, TypeError):
                continue
        threading.Thread(target=self.worker, name='football-production', daemon=True).start()

    def save(self, job, **changes):
        with self.lock:
            folder = self.folder / job['id']
            folder.mkdir(parents=True, exist_ok=True)
            temp = folder / 'job.tmp'
            temp.write_text(json.dumps(dict(job, **changes), ensure_ascii=False), encoding='utf-8')
            os.replace(temp, folder / 'job.json')
            job.update(changes)

    def list(self):
        with self.lock:
            return sorted(map(public, self.jobs.values()), key=lambda j: j['created'], reverse=True)

    def find(self, job):
        for base in self.inputs:
            path = (base / job['source']).resolve()
            if path.parent == base.resolve() and matches(path, job):
                return path
        return None

    def create(self, body):
        spec = validate(body)
        with self.lock:
            for job in self.jobs.values():
                if job['requestId'] == spec['requestId']:
                    return public(job)
            source = self.find(spec)
            job = dict(spec, id=uuid.uuid4().hex, created=datetime.now().astimezone().isoformat(),
                       range=None, duration=None, cuts=[], files=[], progress=0, status='upload',
                       message='等待电脑接收所选视频，请保持本页打开。')
            self.folder.mkdir(parents=True, exist_ok=True)
            if source is None and spec['size'] + 64 * 1024**2 > shutil.disk_usage(self.folder).free:
                raise Invalid('电脑空间不足。可把原片放在「足球/原片」目录后重新选择，避免复制。')
            self.save(job)
            self.jobs[job['id']] = job
            if source:
                self.enqueue(job, source)
            return public(job)

    def enqueue(self, job, source, manual=None):
        self.save(job, path=str(source), status='queued', progress=0, message='已接单，等待本机制作。',
                  manual=manual, cuts=[], files=[])
        self.queue.put(job['id'])

    def upload(self, key, stream, size):
        with self.lock:
            job = self.jobs[key]
            if job['status'] != 'upload' or size != job['size']:
                raise Invalid('原片大小不符或任务已经提交。')
            self.save(job, status='receiving', message='正在接收原片，请保持页面打开。')
        folder = self.folder / key
        path = folder / ('source' + Path(job['source']).suffix.lower())
        staging = folder / 'source.part'
        try:
            with staging.open('xb') as f:
                while size:
                    data = stream.read(min(size, 1024 * 1024))
                    if not data:
                        raise Invalid('原片传输中断，请重新选片。')
                    f.write(data)
                    size -= len(data)
            if not matches(staging, job):
                raise Invalid('所选原片的内容变了，请重新选片。')
            staging.rename(path)
            with self.lock:
                self.enqueue(job, path)
                return public(job)
        except (OSError, Invalid):
            self.save(job, status='failed', message='原片接收不完整，请检查磁盘空间并重新选片。')
            raise

    def resume(self, key, cuts=None):
        with self.lock:
            job = self.jobs[key]
            if job['status'] not in ('failed', 'review'):
                raise Invalid('该任务暂时无需再次提交。')
            if 'path' not in job or not matches(Path(job['path']), job):
                raise Invalid('未找到完整的同一原片，请重新选择后下单。')
            manual = job.get('manual')
            if cuts is not None:
                if not job['duration']:
                    raise Invalid('尚未读到原片时长，请检查视频并重试。')
                manual = check_cuts(cuts, job['range'] or [0, job['duration']], True)
            self.enqueue(job, Path(job['path']), manual)
            return public(job)

    def media(self, key, kind):
        with self.lock:
            job = self.jobs[key]
            if kind == 'source' and job['status'] in ('failed', 'review') and job.get('duration'):
                path = Path(job['path'])
                if matches(path, job):
                    return path
            if job['status'] == 'done' and kind in job['files']:
                folder = (self.folder / key).resolve()
                path = (folder / job['outputs'][kind]).resolve()
                if path.is_relative_to(folder) and path.is_file():
                    return path
            raise KeyError(kind)

    def worker(self):
        while True:
            key = self.queue.get()
            job = self.jobs[key]
            try:
                self.produce(job)
            except Exception as exc:
                traceback.print_exc()
                reason = str(exc) if isinstance(exc, Invalid) else '制作中断。请检查本机 FFmpeg、原片与可用空间后重试。'
                try:
                    self.save(job, status='failed', message=reason)
                except OSError:
                    job.update(status='failed', message='无法保存任务，请检查磁盘空间。')
            finally:
                self.queue.task_done()

    def produce(self, job):
        def update(progress, message, **changes):
            self.save(job, status='running', progress=progress, message=message, **changes)

        source = Path(job['path'])
        update(2, '核对原片、时长和画面。')
        if not matches(source, job):
            raise Invalid('原片已变动或移走，请重新选片。')
        duration = probe(source)
        bounds = None
        if job['basis'] == 'player':
            end = job['end'] or duration
            if job['start'] >= duration or end > math.ceil(duration):
                raise Invalid('时间超出原片，请调整播放器范围后重新下单。')
            bounds = [job['start'], min(end, duration)]
        elif job.get('manual'):
            bounds = job['range']
        update(4, '已读取原片。', range=bounds, duration=duration)
        folder = self.folder / job['id']
        run = folder / uuid.uuid4().hex[:12]
        run.mkdir()
        spec = {k: job[k] for k in ('color','number','name','style','focus','mode','basis','start','end')}
        note = ''
        if job['manual']:
            cuts = check_cuts(job['manual'], bounds or [0, duration], True)
        elif job['mode'] == 'direct':
            cuts = check_cuts([dict(start=bounds[0], end=bounds[1])], bounds, True)
        else:
            from analyze import analyze
            if bounds:
                spec['end'] = bounds[1]
            try:
                cuts, note = analyze(source, run, spec, duration, update)
                if not cuts or not job['range']:
                    self.save(job, status='review', message=note or '请在原片中确认要剪的时间。')
                    return
                low, high = job['range']
                if not 0 <= low < high <= duration or (bounds and bounds != [low, high]):
                    raise Invalid('定位范围不一致，请直接核对原片切点。')
                cuts = check_cuts(cuts, [low, high], False)
            except Exception as exc:
                traceback.print_exc()
                reason = str(exc) if isinstance(exc, Invalid) else '自动找球未完成。请检查 Codex 登录和网络，或在此确认片段。'
                self.save(job, status='review', message=reason)
                return
        update(69, '已确定片段，准备剪辑。', cuts=cuts)
        from render import render
        export = run / 'export'
        export.mkdir()
        outputs, message = render(source, export, spec, cuts, update)
        paths = {k: str(Path(v).resolve().relative_to(folder.resolve())) for k, v in outputs.items()
                 if k in ('original', 'final') and Path(v).is_file()}
        if 'original' not in paths:
            raise Invalid('成片校验失败，未找到完整原声版。')
        self.save(job, status='done', progress=100, files=list(paths), outputs=paths,
                  message=' '.join(filter(None, [message, note])))

"""Select and export short, non-overlapping windows from recorded audience activity."""
import csv
import fcntl
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from bisect import bisect_left, bisect_right
from pathlib import Path

from archive import save_json

STATUS = '剪辑状态.json'
OUTPUT = '高光切片'
LOCK = '.高光剪辑锁'
STEP = 5000
SIGNALS = {'在线人数': ('在线增量', 5, .20), '点赞数': ('新增点赞', 12, .25),
           '累计观看': ('新增观看', 5, .10)}
FFMPEG = Path.home() / 'Library/Application Support/同刻直播录制/编码器/ffmpeg'


def read_status(folder):
    try:
        state = json.loads((folder / STATUS).read_text())
    except (OSError, ValueError):
        return {}
    if state.get('state') == 'working':
        with (folder / LOCK).open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return state
        return dict(state='failed', message='上次剪辑中断，可重新剪辑')
    if state.get('state') == 'ready' and not (folder / OUTPUT / '剪辑说明.json').is_file():
        return dict(state='failed', message='切片文件已移动，可重新剪辑')
    return state


def queue(folder):
    with (folder / LOCK).open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return dict(state='working')
        state = read_status(folder)
        if state.get('state') == 'ready':
            return state
        working = dict(state='working')
        save_json(folder / STATUS, working)
        try:
            subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), str(folder)],
                             pass_fds=(lock.fileno(),), start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            working = dict(state='failed', message='无法启动剪辑任务')
            save_json(folder / STATUS, working)
        return working


def number(value):
    value = re.sub(r'[\s,，+]', '', value or '').lower()
    match = re.fullmatch(r'(\d+(?:\.\d+)?)([万亿wk]?)', value)
    if not match:
        return None
    unit = {'': 1, '万': 10000, '亿': 100000000, 'w': 10000, 'k': 1000}
    return float(match[1]) * unit[match[2]]


def comments(folder, duration):
    path = folder / '弹幕.jsonl'
    if not path.is_file():
        return []
    rows = []
    with path.open(encoding='utf-8-sig') as stream:
        for line in stream:
            try:
                row = json.loads(line)
                ms, author, text = int(row['video_ms']), str(row['author']).strip(), str(row['text']).strip()
            except (ValueError, TypeError, KeyError):
                continue
            if not 0 <= ms <= duration or not text:
                continue
            if re.match(r'^(为主播点赞了|进入直播间|关注了主播|送出|系统消息[：:])', text):
                continue
            rows.append((ms, author, text))
    return sorted(rows)


def samples(folder, duration):
    path = folder / '直播数据.csv'
    if not path.is_file():
        return []
    rows = []
    with path.open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            try:
                ms = int(row['video_ms'])
            except (TypeError, ValueError, KeyError):
                continue
            if 0 <= ms <= duration:
                rows.append((ms, {key: number(row.get(key)) for key in SIGNALS}))
    return sorted(rows, key=lambda row: row[0])


def quantile(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered)-1, int(q * len(ordered)))]


def select(folder, duration):
    if duration < 12000:
        return []
    chat = comments(folder, duration)
    chat_times = [row[0] for row in chat]
    stats = samples(folder, duration)
    stat_times = [row[0] for row in stats]
    windows = []
    for peak in range(0, duration + 1, STEP):
        left, right = max(0, peak - 7500), min(duration, peak + 7500)
        nearby = chat[bisect_left(chat_times, left):bisect_right(chat_times, right)]
        unique = {(author or text, text) for _, author, text in nearby}
        audience = {author or text for author, text in unique}
        window = {'peak_ms': peak, '弹幕': len(unique), '发言者': len(audience)}
        local = stats[bisect_left(stat_times, left - STEP):bisect_right(stat_times, right)]
        for key, (label, _, _) in SIGNALS.items():
            usable = [(ms, data[key]) for ms, data in local if data[key] is not None]
            if len(usable) < 2 or usable[-1][0] - usable[0][0] < STEP:
                window[label] = None
                continue
            # Reject counter resets and gaps. Normalize to a 15-second interval for ranking.
            if any(b[0]-a[0] > 13000 or (key != '在线人数' and b[1] < a[1])
                   for a, b in zip(usable, usable[1:])):
                window[label] = None
                continue
            delta = usable[-1][1] - usable[0][1]
            window[label] = round(max(0, delta) * 15000 / (usable[-1][0]-usable[0][0]), 1)
        windows.append(window)

    labels = {'弹幕': (2, .45), **{label: (floor, weight) for label, floor, weight in SIGNALS.values()}}
    baselines = {}
    for field, (floor, weight) in labels.items():
        values = [row[field] for row in windows if row[field] is not None]
        if values and max(values) >= floor:
            median = quantile(values, .5)
            spread = max(floor, quantile(values, .90) - median)
            baselines[field] = (median, spread, weight)
    for row in windows:
        row['score'] = round(sum(weight * math.log1p(max(0, (row[field] or 0) - median)/spread)
                                 for field, (median, spread, weight) in baselines.items()), 4)

    selected = []
    for row in sorted(windows, key=lambda item: (-item['score'], item['peak_ms'])):
        if row['score'] < .10:
            break
        if row['发言者'] < 2 and not any((row[label] or 0) >= floor for label, floor, _ in SIGNALS.values()):
            continue
        peak = row['peak_ms']
        start = max(0, peak-26000)
        end = min(duration, peak+22000)
        if any(start < clip['end_ms']+10000 and end > clip['start_ms']-10000 for clip in selected):
            continue
        selected.append(dict(row, start_ms=start, end_ms=end))
        if len(selected) == 3:
            break
    return selected


def export(folder, source_for_clip=None, source_note=None):
    meta = json.loads((folder / '场次.json').read_text())
    video = folder / meta['video']
    if meta['status'] != '已保存' or video.parent != folder or not video.is_file():
        raise ValueError('录像尚未完整保存')
    clips = select(folder, int(meta['duration_ms']))
    if not clips:
        return dict(state='empty', message='本场互动信号不足，没有自动导出切片')
    executable = shutil.which(str(FFMPEG)) or shutil.which('ffmpeg')
    if not executable:
        raise ValueError('找不到视频编码器，请重新安装编码器后重试')
    with tempfile.TemporaryDirectory(prefix='.高光导出-', dir=folder) as temp:
        staging = Path(temp) / OUTPUT
        staging.mkdir()
        for index, clip in enumerate(clips, 1):
            clip['file'] = f'高光 {index:02d}.mp4'
            target = staging / clip['file']
            source = source_for_clip(clip) if source_for_clip else video
            cmd = [executable, '-hide_banner', '-loglevel', 'error', '-nostdin', '-xerror',
                   '-ss', f"{clip['start_ms']/1000:.3f}", '-i', str(source),
                   '-t', f"{(clip['end_ms']-clip['start_ms'])/1000:.3f}",
                   '-map', '0:v:0', '-map', '0:a:0?',
                   '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2',
                   '-c:v', 'libx264', '-threads', '4', '-preset', 'veryfast', '-crf', '21',
                   '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k',
                   '-movflags', '+faststart', str(target)]
            result = subprocess.run(cmd, capture_output=True, timeout=300)
            if result.returncode or not target.is_file() or target.stat().st_size < 1024:
                raise ValueError(f'高光 {index:02d} 导出失败，请检查原录像后重试')
        description = {
            '场次': meta['title'], 'source': meta['video'],
            'note': '起止与高光点为原录像毫秒。弹幕统计为高光点前后约 15 秒内去重后的条数，增量统一折算到 15 秒。空值表示该指标无法计算。',
            'clips': clips,
        }
        if source_note:
            description['source_note'] = source_note
        save_json(staging / '剪辑说明.json', description)
        staging.rename(folder / OUTPUT)
    return dict(state='ready', count=len(clips))


if __name__ == '__main__':
    folder = Path(sys.argv[1]).resolve()
    try:
        if (folder / OUTPUT / '剪辑说明.json').is_file():
            existing = json.loads((folder / OUTPUT / '剪辑说明.json').read_text())
            outcome = dict(state='ready', count=len(existing['clips']))
        else:
            outcome = export(folder)
    except subprocess.TimeoutExpired:
        outcome = dict(state='failed', message='切片导出超时，可重新剪辑')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        outcome = dict(state='failed', message=str(exc)[:180])
    save_json(folder / STATUS, outcome)

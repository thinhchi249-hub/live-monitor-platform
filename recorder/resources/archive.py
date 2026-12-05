import csv
import json
import uuid
from datetime import datetime, timezone, timedelta

ZONE = timezone(timedelta(hours=8))
KEYS = ('online', 'likes', 'views')


def timestamp(ms):
    return datetime.fromtimestamp(ms / 1000, ZONE).isoformat(timespec='milliseconds')


def save_json(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


class Archive:
    def __init__(self, root, platform, room_url, title, start, extension):
        self.start = start
        self.id = uuid.uuid4().hex[:10]
        name = datetime.fromtimestamp(start / 1000, ZONE).strftime('%Y-%m-%d_%H-%M-%S')
        self.folder = root / (name + '_' + platform + '_' + self.id[:5])
        self.folder.mkdir(parents=True)
        self.meta = dict(id=self.id, platform=platform, room_url=room_url, title=title,
                         started_at=timestamp(start), video='录像.' + extension, status='录制中',
                         time_basis='video_ms 从开始录像起计，time 为北京时间。指标保留页面显示的原值，空值表示未读到。')
        self.next_index = 0
        self.count = 0
        self.recent = []
        self.last_sample = 0
        self.video = (self.folder / self.meta['video']).open('wb')
        self.chat = (self.folder / '弹幕.jsonl').open('w', encoding='utf-8')
        self.stats_file = (self.folder / '直播数据.csv').open('w', encoding='utf-8-sig', newline='')
        self.stats = csv.writer(self.stats_file)
        self.stats.writerow(['time', 'video_ms', '在线人数', '点赞数', '累计观看'])
        self.stats_file.flush()
        save_json(self.folder / '场次.json', self.meta)

    def append(self, index, data):
        if index < self.next_index:
            return
        if index != self.next_index:
            raise ValueError('录像分段顺序异常，请停止并保存')
        self.video.write(data)
        self.video.flush()
        self.next_index += 1

    def collect(self, rows, metrics, now):
        for item in rows:
            when = item.get('at', 0)
            if when < self.start or when > now + 2000:
                continue
            row = dict(time=timestamp(when), video_ms=round(when - self.start),
                       author=str(item.get('user', ''))[:150], text=str(item.get('text', ''))[:5000])
            self.chat.write(json.dumps(row, ensure_ascii=False) + '\n')
            self.recent.append(row)
            self.count += 1
        self.recent = self.recent[-10:]
        self.chat.flush()
        if now - self.last_sample >= 5000:
            self.stats.writerow([timestamp(now), round(now - self.start), *[metrics.get(k) for k in KEYS]])
            self.stats_file.flush()
            self.last_sample = now

    def save_visible_chat(self, rows):
        with (self.folder / '画面可见弹幕快照.jsonl').open('w', encoding='utf-8') as stream:
            for row in rows:
                entry = dict(time=timestamp(row['at']), video_ms=round(row['at'] - self.start),
                             author=row['author'], text=row['text'], time_basis='开录时屏幕可见，时间为画面采样时刻')
                stream.write(json.dumps(entry, ensure_ascii=False) + '\n')
        self.meta['visible_comments'] = len(rows)

    def finish(self, end, status):
        for f in (self.video, self.chat, self.stats_file):
            f.close()
        self.meta.update(ended_at=timestamp(end), duration_ms=max(0, round(end-self.start)),
                         comments=self.count, status=status, video_bytes=(self.folder / self.meta['video']).stat().st_size)
        save_json(self.folder / '场次.json', self.meta)

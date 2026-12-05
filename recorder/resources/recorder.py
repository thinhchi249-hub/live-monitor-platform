import fcntl
import hmac
import json
import os
import re
import secrets
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from archive import Archive, save_json, timestamp
import highlights
from browser import Browser, CHROME

RES = Path(__file__).resolve().parent
ROOT = Path.home() / 'Movies' / '同刻直播录制'
PROFILE = Path.home() / 'Library' / 'Application Support' / '同刻直播录制'
DOMAINS = {'抖音': ['douyin.com','iesdouyin.com'], '快手': ['kuaishou.com','gifshow.com','chenzhongtech.com']}
now_ms = lambda: round(time.time() * 1000)


def room_link(text):
    match = re.search(r'https?://[^\s<>"【】]+', text)
    if not match:
        raise ValueError('请粘贴带有 https:// 的抖音或快手直播链接')
    url = match.group().rstrip('，。；、）】.,;)')
    parts = urlsplit(url)
    host = parts.hostname or ''
    for platform, domains in DOMAINS.items():
        if any(host == d or host.endswith('.' + d) for d in domains) and not parts.username and not parts.password and parts.port in (None, 80, 443):
            return platform, 'https://' + host + (parts.path or '/') + ('?' + parts.query if parts.query else '')
    raise ValueError('这个地址不属于抖音或快手，请复制直播间的分享链接')


class Studio:
    def __init__(self, root, origin):
        self.root, self.origin = root, origin
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.browser = None
        self.controller = self.target = self.session = None
        self.archive = None
        self.room = {}
        self.metrics = {}
        self.health = ''
        self.live = False
        self.chat_found = False
        self.ready = False
        self.recent = []
        self.prebuffer = []
        self.muted = False
        self.latest_url = ''
        self.dropped = 0
        for file in root.glob('*/场次.json'):
            try:
                meta = json.loads(file.read_text())
                if meta['status'] == '录制中':
                    meta['status'] = '意外中断'
                    save_json(file, meta)
            except (OSError, ValueError, KeyError):
                pass

    def connect(self, value, demo):
        if self.archive:
            raise ValueError('请先结束当前录制')
        platform, url = ('试录', self.origin + '/demo') if demo else room_link(value)
        handle = secrets.token_hex(12)
        config = dict(origin=self.origin, handle=handle, demo=demo, domains=DOMAINS.get(platform, []))
        source = (RES / 'collector.js').read_text().replace('__CONFIG__', json.dumps(config))
        target = self.browser.call('Target.createTarget', {'url':'about:blank','newWindow':True})['targetId']
        try:
            session = self.browser.call('Target.attachToTarget', {'targetId':target, 'flatten':True})['sessionId']
            self.browser.call('Page.enable', {}, session)
            self.browser.call('Page.addScriptToEvaluateOnNewDocument', {'source':source}, session)
            self.browser.call('Page.navigate', {'url':url}, session)
        except Exception:
            self.browser.call('Target.closeTarget', {'targetId':target})
            raise
        if self.target:
            try:
                self.browser.call('Target.closeTarget', {'targetId':self.target})
            except ValueError:
                pass
        self.target, self.session = target, session
        self.room = dict(platform=platform, url=url, handle=handle, title='')
        self.metrics, self.recent, self.health = {}, [], ''
        self.ready = self.live = self.chat_found = False
        self.dropped = 0
        self.prebuffer = []
        self.latest_url = url
        return self.state()

    def collect(self, end=None):
        if not self.session:
            return
        data = self.browser.evaluate(self.session, 'window.__tongke?.drain()')
        self.ready = bool(data)
        if not data:
            self.metrics, self.chat_found, self.live = {}, False, False
            self.health = '等待直播页面就绪，请在直播窗口完成加载或登录'
            if self.archive:
                self.archive.collect([], {}, end or now_ms())
            return
        self.room['title'] = str(data.get('title', ''))[:300]
        self.latest_url = data.get('url', '')
        self.metrics = {k: str(v)[:40] for k,v in data.get('metrics', {}).items() if k in ('online','likes','views') and v is not None}
        self.live = bool(data.get('playing'))
        self.muted = bool(data.get('muted'))
        self.chat_found = bool(data.get('chatFound'))
        self.dropped = data.get('dropped', 0)
        self.health = '弹幕量过大，部分消息未保存' if self.dropped else ''
        if data.get('issue'):
            self.ready = False
            self.health = '直播页面提示“' + data['issue'] + '”，请在直播窗口处理后再录制'
        rows = data.get('rows', [])
        if self.archive:
            now = end or now_ms()
            self.archive.collect([r for r in rows if isinstance(r, dict) and r.get('at', 0) <= now], self.metrics, now)
        else:
            cutoff = now_ms() - 20000
            self.prebuffer = [r for r in self.prebuffer + rows if isinstance(r, dict) and r.get('at', 0) >= cutoff][-20000:]
            self.recent = (self.recent + [dict(author=r.get('user',''), text=r.get('text',''), time=timestamp(r['at'])) for r in rows if isinstance(r,dict)])[-10:]

    def state(self):
        a = self.archive
        return dict(room=self.room, ready=self.ready, playing=self.live, muted=self.muted, chatFound=self.chat_found,
                    metrics=self.metrics, health=self.health, recent=a.recent if a else self.recent,
                    count=a.count if a else 0, started=a.start if a else None, id=a.id if a else None,
                    directory=str(self.root))

    def start(self, data):
        if self.archive:
            raise ValueError('已有一场录制正在进行')
        self.collect()
        if not self.ready or self.room['handle'] != data.get('handle'):
            raise ValueError('直播页面还未就绪，请重新连接')
        start = int(data['start'])
        if abs(now_ms() - start) > 20000:
            raise ValueError('录像启动超时，请重试')
        ext = data.get('ext')
        if ext not in ('webm','mp4'):
            raise ValueError('录像格式无效')
        visible_rows = []
        if self.room['platform'] == '快手':
            try:
                visible_rows = self.browser.evaluate(self.session, (RES / 'visible-chat.js').read_text()) or []
            except ValueError:
                pass
        self.archive = Archive(self.root, self.room['platform'], self.latest_url, self.room['title'], start, ext)
        if visible_rows:
            self.archive.save_visible_chat(visible_rows)
        self.archive.collect(self.prebuffer, self.metrics, now_ms())
        self.prebuffer = []
        return dict(id=self.archive.id)

    def finish(self, data):
        a = self.require_session(data.get('id'))
        end = min(now_ms(), max(a.start, int(data['end'])))
        try:
            self.collect(end)
        except (OSError, ValueError):
            pass
        status = '已保存' if data.get('complete') and a.next_index == data.get('chunks') and a.next_index else '部分保存'
        a.finish(end, status)
        self.archive = None
        self.recent = list(a.recent)
        clips = {}
        if status == '已保存':
            try:
                clips = highlights.queue(a.folder)
            except OSError:
                clips = dict(state='failed', message='录像已保存，无法启动自动剪辑')
        return dict(folder=a.folder.name, status=status, clips=clips)

    def require_session(self, session_id):
        if not self.archive or session_id != self.archive.id:
            raise ValueError('录制场次已结束')
        return self.archive

    def history(self):
        results = []
        for folder in sorted(self.root.iterdir(), reverse=True):
            try:
                file = folder / '场次.json'
                if folder.is_symlink() or not file.is_file():
                    continue
                record = json.loads(file.read_text())
                results.append({**record, 'folder':folder.name, 'clips':highlights.read_status(folder)})
            except (OSError, ValueError):
                continue
        return results


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_body(self, status, data, content_type):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json_reply(self, code, value):
        self.send_body(code, json.dumps(value, ensure_ascii=False).encode(), 'application/json; charset=utf-8')

    def do_GET(self):
        if self.headers.get('Host') != self.server.address:
            return self.json_reply(403, {})
        assets = {'/':('studio.html','text/html'), '/studio.js':('studio.js','text/javascript'),
                  '/studio.css':('studio.css','text/css'), '/demo':('demo.html','text/html'),
                  '/sample.mp4':('sample.mp4','video/mp4')}
        item = assets.get(urlsplit(self.path).path)
        if not item:
            return self.json_reply(404, {})
        self.send_body(200, (RES / item[0]).read_bytes(), item[1])

    def do_POST(self):
        s = self.server.studio
        if (self.headers.get('Host') != self.server.address or self.headers.get('Origin') != s.origin
                or not hmac.compare_digest(self.headers.get('X-Studio-Key',''), self.server.key)):
            return self.json_reply(403, {})
        try:
            length = int(self.headers.get('Content-Length', 0))
            if not 0 <= length <= (48*1024*1024 if self.path == '/chunk' else 20000):
                raise ValueError('数据分段过大')
            raw = self.rfile.read(length)
            with s.lock:
                if self.path == '/chunk':
                    a = s.require_session(self.headers.get('X-Session'))
                    a.append(int(self.headers['X-Index']), raw)
                    result = {}
                else:
                    data = json.loads(raw or b'{}')
                    result = self.action(s, data)
            self.json_reply(200, result)
        except (ValueError, KeyError, TypeError, OSError) as e:
            self.json_reply(400, {'error':str(e)})

    def action(self, s, data):
        if self.path == '/state': return s.state()
        if self.path == '/history': return s.history()
        if self.path == '/connect': return s.connect(str(data.get('url','')), data.get('demo') is True)
        if self.path == '/start': return s.start(data)
        if self.path == '/finish': return s.finish(data)
        if self.path == '/focus' or self.path == '/pick':
            if not s.target:
                raise ValueError('请先连接直播间')
            if self.path == '/pick':
                key = data.get('key')
                if key not in ('online','likes','views','chat') or not s.ready:
                    raise ValueError('请等直播页面就绪后再标记')
                s.browser.evaluate(s.session, 'window.__tongke.pick(' + json.dumps(key) + ')')
            s.browser.call('Target.activateTarget', {'targetId':s.target})
            return {}
        if self.path in ('/folder', '/clips', '/clip-status'):
            name = str(data.get('folder', ''))
            if self.path == '/folder' and not name:
                subprocess.Popen(['/usr/bin/open', str(s.root)])
                return {}
            folder = s.root / name
            if not name or folder.parent != s.root or folder.is_symlink():
                raise ValueError('找不到录制文件夹')
            try:
                record = json.loads((folder / '场次.json').read_text())
            except (OSError, ValueError):
                raise ValueError('找不到录制文件夹')
            if self.path == '/clips':
                if record.get('status') != '已保存':
                    raise ValueError('请先完整保存录像')
                return highlights.queue(folder)
            if self.path == '/clip-status':
                return highlights.read_status(folder)
            if data.get('clips') is True:
                folder /= highlights.OUTPUT
                if not folder.is_dir():
                    raise ValueError('还没有可打开的切片')
            subprocess.Popen(['/usr/bin/open', str(folder)])
            return {}
        raise ValueError('操作不存在')


def run(root=ROOT, profile=PROFILE, extra=(), on_ready=None):
    profile.mkdir(parents=True, exist_ok=True)
    single = (profile / 'studio.lock').open('a+')
    try:
        fcntl.flock(single, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        (profile/'reopen').touch()
        return
    server = ThreadingHTTPServer(('127.0.0.1',0), Handler)
    server.address = '%s:%d' % server.server_address
    origin = 'http://' + server.address
    server.key = secrets.token_urlsafe(32)
    studio = server.studio = Studio(root, origin)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if not Path(CHROME).is_file():
        raise ValueError('请先将 Google Chrome 安装到“应用程序”文件夹')
    browser = studio.browser = Browser(profile/'浏览器', origin + '/#' + server.key, extra)
    started = time.monotonic()
    try:
        while not browser.closed.wait(.7):
            targets = browser.call('Target.getTargets')['targetInfos']
            ids = {t['targetId'] for t in targets}
            if not studio.controller:
                studio.controller = next((t['targetId'] for t in targets if t['url'].startswith(origin+'/#') or t['url']==origin+'/'), None)
                if not studio.controller and time.monotonic()-started > 40:
                    raise ValueError('录制台打开超时，请重新打开应用')
                if studio.controller and on_ready:
                    threading.Thread(target=on_ready,args=(studio,server),daemon=True).start()
            elif studio.controller not in ids:
                break
            with studio.lock:
                if (profile/'reopen').exists() and studio.controller:
                    (profile/'reopen').unlink(missing_ok=True)
                    browser.call('Target.activateTarget', {'targetId':studio.controller})
                if studio.target and studio.target not in ids:
                    studio.session = studio.target = None
                    studio.ready = studio.live = studio.chat_found = False
                    studio.metrics = {}
                    studio.health = '直播窗口已关闭，请重新连接'
                if studio.session:
                    try:
                        studio.collect()
                    except (ValueError, OSError):
                        studio.ready = False
                        studio.health = '暂时无法读取直播页，请检查直播窗口'
    finally:
        with studio.lock:
            if studio.archive:
                studio.archive.finish(now_ms(), '意外中断')
                studio.archive = None
        if not browser.closed.is_set():
            try:
                browser.call('Browser.close')
            except ValueError:
                pass
        server.shutdown()
        single.close()


if __name__ == '__main__':
    try:
        run()
    except Exception as e:
        subprocess.run(['/usr/bin/osascript','-e','on run argv','-e',
                        'display alert "同刻直播录制" message (item 1 of argv)','-e','end run',str(e)])

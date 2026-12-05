"""A private control pipe to the recorder's dedicated Chrome instance."""
import itertools
import json
import os
import queue
import threading

CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'


class Browser:
    def __init__(self, profile, url, extra=()):
        read_commands, self.write_commands = os.pipe()
        self.read_events, write_events = os.pipe()
        # Duplicate high descriptors first. Server sockets or pipe ends can occupy 3/4.
        import fcntl
        source = fcntl.fcntl(read_commands, fcntl.F_DUPFD_CLOEXEC, 10)
        sink = fcntl.fcntl(write_events, fcntl.F_DUPFD_CLOEXEC, 10)
        actions = [(os.POSIX_SPAWN_DUP2, source, 3), (os.POSIX_SPAWN_DUP2, sink, 4)]
        args = [CHROME, '--user-data-dir=' + str(profile), '--remote-debugging-pipe',
                '--no-first-run', '--no-default-browser-check', '--disable-background-timer-throttling',
                '--disable-renderer-backgrounding', '--disable-backgrounding-occluded-windows',
                '--window-size=1220,860', *extra, '--app=' + url]
        try:
            self.pid = os.posix_spawn(CHROME, args, os.environ, file_actions=actions)
        finally:
            for fd in (source, sink, read_commands, write_events):
                os.close(fd)
        self.lock = threading.Lock()
        self.pending = {}
        self.ids = itertools.count(1)
        self.closed = threading.Event()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        data = bytearray()
        try:
            while True:
                part = os.read(self.read_events, 65536)
                if not part:
                    break
                data.extend(part)
                while 0 in data:
                    split = data.index(0)
                    msg = json.loads(data[:split])
                    del data[:split + 1]
                    target = self.pending.get(msg.get('id'))
                    if target:
                        target.put(msg)
        finally:
            self.closed.set()
            for target in list(self.pending.values()):
                target.put({'error': {'message': '浏览器已关闭'}})

    def call(self, method, params=None, session=None):
        number = next(self.ids)
        answer = queue.Queue()
        self.pending[number] = answer
        request = dict(id=number, method=method, params=params or {})
        if session:
            request['sessionId'] = session
        try:
            data = memoryview(json.dumps(request).encode() + b'\0')
            with self.lock:
                while data:
                    data = data[os.write(self.write_commands, data):]
            result = answer.get(timeout=10)
            if 'error' in result:
                raise ValueError(result['error']['message'])
            return result['result']
        except (queue.Empty, BrokenPipeError):
            raise ValueError('直播窗口未响应，请重新连接直播间')
        finally:
            self.pending.pop(number, None)

    def evaluate(self, session, expression):
        reply = self.call('Runtime.evaluate', dict(expression=expression, returnByValue=True), session)
        if 'exceptionDetails' in reply:
            raise ValueError('直播页面正在切换，请稍后重试')
        return reply['result'].get('value')

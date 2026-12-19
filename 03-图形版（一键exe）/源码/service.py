"""本地翻译服务：给 XUnity.AutoTranslator 兜底的“直通 + 后台补译”中转站。

解决的是什么问题
----------------
很多 Unity 游戏（尤其带打字机控件 Febucci Text Animator、DOTween 逐字显示的）靠“这句话显示完了”
这个事件推进剧情或弹出交互选项。插件遇到**没翻过**的句子时，会先塞英文让游戏开始打字，等接口返回
（几百毫秒后）再把中文顶上去 —— 打字机按英文字符数已经在播了，中途字符串被换掉，“播完”永远不成立，
于是卡住：NPC 转头看你、没有后续选项、画面能动但剧情不走、日志里一行异常都没有。

而且会表现为“每次重启能往前推一点”：上次卡住时译文其实已写进缓存，这次命中就过去了，再卡在下一句新的。

本服务怎么解决
--------------
插件不再直接连百度，而是连本机：
  * 命中缓存   → 立刻返回中文（零延迟，插件同一帧替换，游戏状态不会错位）
  * 没收录     → 立刻原样返回英文（插件发现译文等于原文就不替换 → 不可能卡）
  * 同时       → 后台线程翻好、写进 本地补齐.txt，并进内存，同一句再出现就是中文

用法
----
    # 最省事：直接指游戏根目录（自动找 BepInEx/Translation/zh-CN/Text）
    py -3 本地翻译服务.py --game "D:\\Games\\SomeGame"

    # 或直接指译文目录 / 改端口
    py -3 本地翻译服务.py --dir "D:\\Game\\BepInEx\\Translation\\zh-CN\\Text" --port 8765

配置：同目录 config.json（或 --config 指定），也可以走环境变量
    {"appid": "你的百度APPID", "key": "你的密钥", "qps": 1.0}
    BAIDU_APPID / BAIDU_KEY

插件侧要改两处（BepInEx/config/AutoTranslatorConfig.ini）：
    [Service]
    Endpoint=CustomTranslate
    [Custom]
    Url=http://127.0.0.1:8765/
    DisableSpamChecks=True

没有配凭据也能跑：新句子会一直是英文，但**不会卡**。
"""
import argparse
import json
import os
import re
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from baidu_api import BaiduTranslator  # noqa: E402

HERE = Path(__file__).resolve().parent
FILL_NAME = '本地补齐.txt'
LOCK = threading.Lock()
MEM = {}
QUEUE = deque()
QUEUED = set()
STATS = {'hit': 0, 'miss': 0, 'translated': 0, 'failed': 0}
STATE = {'text_dir': None, 'stamp': None, 'translator': None, 'warned': False}


def _ini_value(path, section, key):
    """从 ini 里取某个节某个键的值（不依赖 configparser 的宽容度）。"""
    try:
        cur = None
        for line in path.read_text(encoding='utf-8-sig', errors='replace').splitlines():
            s = line.strip()
            if not s or s[0] in ';#':
                continue
            if s.startswith('[') and s.endswith(']'):
                cur = s[1:-1].strip().lower()
                continue
            if cur == section.lower() and '=' in s:
                k, v = s.split('=', 1)
                if k.strip().lower() == key.lower():
                    return v.strip()
    except OSError:
        pass
    return None


def resolve_text_dir(args) -> Path:
    if args.dir:
        return Path(args.dir)
    roots = []
    if args.game:
        roots.append(Path(args.game))
    roots.append(HERE)

    for root in roots:
        lang = 'zh-CN'
        sub = 'Translation'
        ini = root / 'BepInEx' / 'config' / 'AutoTranslatorConfig.ini'
        if ini.exists():
            lang = _ini_value(ini, 'General', 'Language') or lang
            d = _ini_value(ini, 'Files', 'Directory') or 'Translation/{Lang}/Text'
            d = d.replace('{Lang}', lang).replace('\\', '/')
            if d.startswith('Translation') and not d.startswith('BepInEx'):
                pass
            cand = root / 'BepInEx' / d
            if cand.exists():
                return cand
        for cand in (root / 'BepInEx' / sub / lang / 'Text',
                     root / 'BepInEx' / sub / 'zh-CN' / 'Text',
                     root / sub / lang / 'Text'):
            if cand.exists():
                return cand

    base = roots[0] if args.game else HERE
    return base / 'BepInEx' / 'Translation' / 'zh-CN' / 'Text'


def load_config(args) -> dict:
    cfg = {'appid': os.environ.get('BAIDU_APPID', ''),
           'key': os.environ.get('BAIDU_KEY', ''),
           'qps': 1.0}
    path = Path(args.config) if args.config else HERE / 'config.json'
    if path.exists():
        try:
            cfg.update(json.loads(path.read_text(encoding='utf-8')))
        except Exception as e:  # noqa: BLE001
            print('[配置] 读取 %s 失败：%s' % (path, e), flush=True)
    return cfg


def load_all(force: bool = False) -> None:
    text_dir = STATE['text_dir']
    stamps = []
    mapping = {}
    for p in sorted(text_dir.glob('*.txt')):
        try:
            st = p.stat()
        except OSError:
            continue
        stamps.append((p.name, st.st_mtime, st.st_size))
        try:
            text = p.read_text(encoding='utf-8-sig', errors='replace')
        except OSError:
            continue
        for line in text.splitlines():
            if not line or line.startswith('//') or '=' not in line:
                continue
            k, v = line.split('=', 1)
            if k and v:
                mapping[k] = v
    stamp = tuple(stamps)
    if force or stamp != STATE['stamp']:
        STATE['stamp'] = stamp
        with LOCK:
            MEM.clear()
            MEM.update(mapping)
        print('[载入] %d 条译文（%d 个文件）' % (len(mapping), len(stamps)), flush=True)


def unescape(v: str) -> str:
    return v.replace('\\n', '\n').replace('\\r', '')


def lookup(text: str):
    with LOCK:
        v = MEM.get(text)
    return unescape(v) if v else None


def enqueue(text: str) -> None:
    with LOCK:
        if text in MEM or text in QUEUED:
            return
        QUEUED.add(text)
        QUEUE.append(text)


def worker() -> None:
    tr = STATE['translator']
    fill = STATE['text_dir'] / FILL_NAME
    while True:
        batch = []
        with LOCK:
            while QUEUE and len(batch) < 20:
                batch.append(QUEUE.popleft())
        if not batch:
            time.sleep(0.2)
            continue
        if not tr.ready:
            if not STATE['warned']:
                STATE['warned'] = True
                print('[后台] 未配置百度 appid/key，只做直通（不会卡，但新句子保持英文）', flush=True)
            with LOCK:
                for b in batch:
                    QUEUED.discard(b)
            time.sleep(1)
            continue
        try:
            results = tr.translate_many(batch)
        except Exception as e:  # noqa: BLE001
            print('[后台] 翻译异常 %s: %s' % (type(e).__name__, e), flush=True)
            with LOCK:
                for b in batch:
                    QUEUED.discard(b)
            time.sleep(2)
            continue
        lines = []
        for src, dst in zip(batch, results):
            if not dst:
                STATS['failed'] += 1
                with LOCK:
                    QUEUED.discard(src)
                continue
            dst = ' '.join(dst.split('\n'))
            lines.append(src + '=' + dst)
            with LOCK:
                MEM[src] = dst
                QUEUED.discard(src)
        if lines:
            if not lines[0].endswith('\n') and fill.exists() and fill.stat().st_size:
                pass
            with LOCK:
                with fill.open('a', encoding='utf-8') as f:
                    f.write('\n'.join(lines) + '\n')
                STATS['translated'] += len(lines)
            print('[后台] 补译 %d 条，累计 %d 条' % (len(lines), STATS['translated']), flush=True)


def extract_texts(payload: bytes, query: dict):
    """XUnity 的自定义端点用 GET ?from=&to=&text=；别的集成可能是 POST JSON，两种都兜。"""
    body = payload.decode('utf-8', errors='replace') if payload else ''
    candidates = []
    if body:
        try:
            data = json.loads(body)
            if isinstance(data, dict):
                for key in ('text', 'q', 'content', 'query', 'source'):
                    v = data.get(key)
                    if isinstance(v, str):
                        candidates.append(v)
            elif isinstance(data, str):
                candidates.append(data)
        except ValueError:
            for key in ('text', 'q', 'content'):
                m = re.search(r'"%s"\s*:\s*"((?:[^"\\]|\\.)*)"' % key, body)
                if m:
                    try:
                        candidates.append(json.loads('"%s"' % m.group(1)))
                    except ValueError:
                        pass
            if not candidates and body.strip():
                candidates.append(body)
    for key in ('text', 'q', 'content', 'query'):
        if key in query:
            candidates.append(query[key][0])
    if not candidates:
        return []
    return max(candidates, key=len).split('\n')


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        return

    def _send(self, text: str, plain: bool) -> None:
        if plain:
            payload = text.encode('utf-8')
            ctype = 'text/plain; charset=utf-8'
        else:
            payload = json.dumps({
                'result': text, 'translation': text, 'translatedText': text,
                'translated_text': text, 'text': text, 'dst': text,
                'translations': [{'text': text, 'detectedSourceLanguage': 'en'}],
            }, ensure_ascii=False).encode('utf-8')
            ctype = 'application/json; charset=utf-8'
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _handle(self, payload: bytes, query: dict, plain: bool) -> None:
        load_all()
        lines = extract_texts(payload, query)
        if not lines:
            self._send('', plain)
            return
        out = []
        for line in lines:
            src = line.strip()
            if not src:
                out.append('')
                continue
            zh = lookup(src)
            if zh is not None:
                STATS['hit'] += 1
                out.append(zh)
                continue
            STATS['miss'] += 1
            enqueue(src)
            out.append(src)          # ← 关键：原样返回，插件不替换，游戏不会错位
        self._send('\n'.join(out), plain)

    def do_GET(self):
        try:
            query = parse_qs(urlparse(self.path).query)
            if "ping" in query:                 # 启动脚本用它确认服务真的通了
                self._send("pong", True)
                return
            self._handle(b'', query, plain=True)
        except Exception as e:  # noqa: BLE001
            print('[错误] %s: %s' % (type(e).__name__, e), flush=True)

    def do_POST(self):
        try:
            n = int(self.headers.get('Content-Length') or 0)
            payload = self.rfile.read(n) if n else b''
            self._handle(payload, parse_qs(urlparse(self.path).query), plain=False)
        except Exception as e:  # noqa: BLE001
            print('[错误] %s: %s' % (type(e).__name__, e), flush=True)


def stats_loop() -> None:
    while True:
        time.sleep(30)
        with LOCK:
            h, m, t, f = STATS['hit'], STATS['miss'], STATS['translated'], STATS['failed']
        total = h + m
        rate = (h / total * 100) if total else 0.0
        print('[统计] 命中 %d / 未收录 %d（命中率 %.1f%%），后台补译 %d 条（失败 %d），词库 %d 条'
              % (h, m, rate, t, f, len(MEM)), flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description='本地翻译服务（XUnity 自定义端点兜底）')
    ap.add_argument('--game', help='游戏根目录，自动定位 BepInEx/Translation/zh-CN/Text')
    ap.add_argument('--dir', help='直接指定译文目录')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--config', help='配置文件路径，默认同目录 config.json')
    args = ap.parse_args()

    text_dir = resolve_text_dir(args)
    if not text_dir.exists():
        try:
            text_dir.mkdir(parents=True, exist_ok=True)
            print('译文目录不存在，已自动创建：%s' % text_dir)
        except OSError as e:
            print('找不到译文目录：%s' % text_dir)
            print('创建也失败了：%s' % e)
            print('请用 --game 指游戏根目录，或 --dir 指 BepInEx\\Translation\\zh-CN\\Text')
            return 2
    STATE['text_dir'] = text_dir

    cfg = load_config(args)
    STATE['translator'] = BaiduTranslator(appid=cfg.get('appid', ''), key=cfg.get('key', ''),
                                         source_lang='en', target_lang='zh',
                                         qps=cfg.get('qps', 1.0))
    load_all(force=True)
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=stats_loop, daemon=True).start()

    srv = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    print('本地翻译服务已启动：http://127.0.0.1:%d/' % args.port)
    print('译文目录：%s' % text_dir)
    print('已装词库 %d 条；未收录句子原样返回（避免游戏卡住），后台补译写入 %s'
          % (len(MEM), FILL_NAME))
    if not STATE['translator'].ready:
        print('提示：没读到百度 appid/key，只做直通。在 config.json 里填上即可自动补译。')
    print('关闭此窗口即停止服务。', flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

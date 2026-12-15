"""百度通用文本翻译的最小封装（纯标准库，无第三方依赖）。

单独用：
    from baidu_api import BaiduTranslator
    tr = BaiduTranslator(appid, key, qps=1.0)
    print(tr.translate_many(['Hello there.', 'Good morning.']))

说明：
  * 百度要求签名 md5(appid + q + salt + key)，q 是待翻译文本；
  * 一次请求的 q 有长度上限（约 6000 字节），这里按 5600 字节分批，多条用换行拼一起；
  * 标准版接口 1 次/秒，qps 参数就是限速；
  * 返回行数和请求行数对不上时自动退回逐条翻译，避免错行。
"""
import hashlib
import json
import os
import time
import urllib.parse
import urllib.request

API = 'https://fanyi-api.baidu.com/api/trans/vip/translate'
MAX_BYTES = 5600
MAX_LINES = 40


class BaiduError(RuntimeError):
    pass


class BaiduTranslator:
    def __init__(self, appid=None, key=None, source_lang='en', target_lang='zh', qps=1.0, timeout=10):
        self.appid = (appid or os.environ.get('BAIDU_APPID', '') or '').strip()
        self.key = (key or os.environ.get('BAIDU_KEY', '') or '').strip()
        self.source_lang = source_lang
        self.target_lang = target_lang
        self.qps = max(float(qps or 1.0), 0.0)
        self.timeout = timeout
        self._last = 0.0

    @property
    def ready(self) -> bool:
        return bool(self.appid and self.key)

    # ---------- 底层 ----------
    def _throttle(self):
        if self.qps <= 0:
            return
        gap = 1.0 / self.qps
        wait = gap - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()

    def _request(self, text: str) -> str:
        if not self.ready:
            raise BaiduError('未配置 appid / key')
        salt = str(int(time.time() * 1000))
        sign = hashlib.md5((self.appid + text + salt + self.key).encode('utf-8')).hexdigest()
        data = urllib.parse.urlencode({
            'q': text,
            'from': self.source_lang,
            'to': self.target_lang,
            'appid': self.appid,
            'salt': salt,
            'sign': sign,
        }).encode('utf-8')
        self._throttle()
        req = urllib.request.Request(API, data=data,
                                     headers={'Content-Type': 'application/x-www-form-urlencoded'})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                payload = json.loads(r.read().decode('utf-8'))
        except Exception as e:  # noqa: BLE001
            raise BaiduError('%s: %s' % (type(e).__name__, e)) from e
        if 'error_code' in payload:
            raise BaiduError('百度返回错误 %s: %s' % (payload.get('error_code'), payload.get('error_msg')))
        results = payload.get('trans_result') or []
        return '\n'.join((item.get('dst') or '') for item in results)

    # ---------- 对外 ----------
    def translate(self, text: str):
        """翻单条；失败返回 None（调用方自己决定怎么兜）。"""
        if not text or not text.strip():
            return None
        try:
            return self._request(text)
        except BaiduError:
            return None

    def translate_many(self, texts) -> list:
        """翻一批，返回和输入等长的列表；失败的位置是 None。"""
        texts = list(texts)
        out = [None] * len(texts)
        i = 0
        while i < len(texts):
            chunk, size = [], 0
            while i + len(chunk) < len(texts) and len(chunk) < MAX_LINES:
                nxt = texts[i + len(chunk)]
                cost = len(nxt.encode('utf-8')) + 1
                if chunk and size + cost > MAX_BYTES:
                    break
                chunk.append(nxt)
                size += cost
            i += len(chunk)
            joined = '\n'.join(chunk)
            try:
                raw = self._request(joined)
                lines = raw.split('\n')
                if len(lines) == len(chunk):
                    out[i - len(chunk):i] = lines
                else:
                    for k, one in enumerate(chunk):
                        out[i - len(chunk) + k] = self.translate(one)
            except BaiduError:
                if len(chunk) == 1:
                    continue
                for k, one in enumerate(chunk):
                    out[i - len(chunk) + k] = self.translate(one)
        return out

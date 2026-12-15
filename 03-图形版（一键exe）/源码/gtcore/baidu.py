"""百度翻译通用文本翻译 API 客户端（纯标准库，无需 requests）。

接口文档：https://fanyi-api.baidu.com/doc/21
签名规则：sign = md5(appid + q + salt + 密钥)
额度限制：标准版 1 次/秒 + 每月字符数上限，高级版 10 次/秒。
"""
from __future__ import annotations

import hashlib
import json
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API_URL = "https://fanyi-api.baidu.com/api/trans/vip/translate"
MAX_QUERY_BYTES = 5800  # 官方限制 6000 字节，留点余量

FATAL_CODES = {
    "52003": "APPID 无效或未授权，请检查 config 里的 appid",
    "54001": "签名错误，请检查密钥是否填对（注意前后空格）",
    "54004": "账户余额不足，请到百度翻译控制台充值",
    "58002": "服务已关闭，请在百度翻译控制台开启通用文本翻译",
    "90107": "认证未通过或未生效，请确认已开通通用文本翻译服务",
    "58001": "语言方向不支持，请换一个源语言试试",
}
RETRY_CODES = {
    "52001": "请求超时",
    "52002": "系统错误",
    "54003": "访问频率受限",
    "54005": "长 query 请求频繁",
}


class TranslationError(RuntimeError):
    def __init__(self, code: str, msg: str, fatal: bool = False):
        super().__init__("[%s] %s" % (code, msg))
        self.code = code
        self.msg = msg
        self.fatal = fatal


class Translator:
    """翻译器接口，方便替换成别的引擎或离线假翻译做测试。"""

    def translate_many(self, texts: list[str]) -> list[str | None]:
        raise NotImplementedError

    def close(self) -> None:
        pass


class BaiduTranslator(Translator):
    def __init__(
        self,
        appid: str,
        key: str,
        source_lang: str = "auto",
        target_lang: str = "zh",
        qps: float = 1.0,
        timeout: float = 25.0,
        retries: int = 4,
    ):
        self.appid = (appid or "").strip()
        self.key = (key or "").strip()
        self.source_lang = source_lang or "auto"
        self.target_lang = target_lang or "zh"
        self.qps = max(0.1, float(qps or 1.0))
        self.timeout = timeout
        self.retries = retries
        self._lock = threading.Lock()
        self._last_call = 0.0
        self.request_count = 0
        self.char_count = 0
        self.cache_hits = 0

    # ---------- 底层 HTTP ----------
    def _throttle(self) -> None:
        interval = 1.0 / self.qps
        with self._lock:
            wait = self._last_call + interval - time.time()
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.time()

    def _post(self, q: str) -> list[dict]:
        salt = str(random.randint(32768, 65536))
        sign = hashlib.md5(
            (self.appid + q + salt + self.key).encode("utf-8")
        ).hexdigest()
        body = urllib.parse.urlencode(
            {
                "q": q,
                "from": self.source_lang,
                "to": self.target_lang,
                "appid": self.appid,
                "salt": salt,
                "sign": sign,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            API_URL,
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": "GameTextTranslator/1.0",
            },
            method="POST",
        )
        self._throttle()
        self.request_count += 1
        self.char_count += len(q)
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise TranslationError("badjson", "接口返回无法解析：%s" % raw[:200], fatal=False)
        if "error_code" in data:
            code = str(data.get("error_code"))
            msg = data.get("error_msg", "")
            if code in FATAL_CODES:
                raise TranslationError(code, FATAL_CODES[code], fatal=True)
            raise TranslationError(code, "%s %s" % (msg, RETRY_CODES.get(code, "")), fatal=False)
        return data.get("trans_result") or []

    def _request(self, q: str) -> list[str]:
        last_err: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                result = self._post(q)
                return [item.get("dst", "") for item in result]
            except TranslationError as e:
                if e.fatal:
                    raise
                last_err = e
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as e:
                last_err = e
            if attempt < self.retries:
                time.sleep(min(8.0, 1.5 ** attempt) + random.random())
        raise TranslationError("network", "多次重试仍失败：%s" % last_err, fatal=False)

    # ---------- 对外 ----------
    def translate_one(self, text: str) -> str | None:
        lines = text.split("\n")
        if len(lines) == 1:
            dst = self._request(text)
            return "".join(dst) if dst else None
        # 含换行的文本单独发，返回结果按行拼回
        dst = self._request(text)
        if not dst:
            return None
        if len(dst) == 1:
            return dst[0]
        return "\n".join(dst)

    def translate_many(self, texts: list[str]) -> list[str | None]:
        """批量翻译。用 \\n 把多行拼成一个请求（百度会按行返回），
        行数对不上就自动退回逐条翻译，保证不错位。"""
        out: list[str | None] = [None] * len(texts)
        pending: list[int] = []
        for i, t in enumerate(texts):
            if "\n" in t:
                out[i] = self.translate_one(t)
            else:
                pending.append(i)

        batch: list[int] = []
        budget = 0
        for idx in pending:
            size = len(texts[idx].encode("utf-8")) + 1
            if batch and (budget + size > MAX_QUERY_BYTES or len(batch) >= 40):
                self._flush_batch([texts[i] for i in batch], batch, out)
                batch, budget = [], 0
            batch.append(idx)
            budget += size
        if batch:
            self._flush_batch([texts[i] for i in batch], batch, out)
        return out

    def _flush_batch(self, src_list, index_list, out) -> None:
        q = "\n".join(src_list)
        try:
            dst = self._request(q)
        except TranslationError:
            dst = []
        if len(dst) == len(src_list):
            for i, d in zip(index_list, dst):
                out[i] = d
            return
        # 行数不一致（百度有时会合并短行），逐条重来
        for i, src in zip(index_list, src_list):
            if out[i] is None:
                try:
                    dst_one = self._request(src)
                    out[i] = "".join(dst_one) if dst_one else None
                except TranslationError as e:
                    if e.fatal:
                        raise
                    out[i] = None


class DummyTranslator(Translator):
    """离线自测用：不连网，直接给译文加前缀，用来验证整条流水线。"""

    def __init__(self, prefix: str = "【译】"):
        self.prefix = prefix
        self.request_count = 0

    def translate_many(self, texts):
        self.request_count += 1
        return [self.prefix + t for t in texts]

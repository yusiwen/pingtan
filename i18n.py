"""Server-side message localization for the web UI.

The CLI and its own output stay Chinese — that is the tool's native voice, and `STAGE_RULES` matches
Chinese log lines. The web UI, however, can be switched between Chinese and English, so browsers send
`X-Lang: en` and every user-facing message produced by the handlers is passed through `to_en()`.

Unknown messages fall through unchanged on purpose: an untranslated string is a smell, not a crash.
"""

from __future__ import annotations

LANG_HEADER = "X-Lang"
LANGS = ("zh", "en")

# Whole-message matches (no variables inside).
EXACT: dict[str, str] = {
    "not found": "not found",
    "任务不存在": "job not found",
    "未知资源": "unknown resource",
    "文件不存在": "file not found",
    "文件为空": "file is empty",
    "文件超过 2GB": "file exceeds 2GB",
    "voices/ref.txt 不存在": "voices/ref.txt is missing",
    "还没有录音": "no recording yet",
    "非法文件名": "invalid file name",
    "非法片段名": "invalid clip name",
    "片段不存在": "clip not found",
    "音频太小（浏览器没录到东西？）": "audio too small (did the browser capture anything?)",
    "缺少 url": "missing url",
    "只支持 http/https 链接": "only http/https links are supported",
    "请求体不是合法 JSON": "request body is not valid JSON",
    "缺少配置（请求体是空的）—— 别让服务拿默认值瞎跑":
        "missing config (the request body is empty) — refusing to run with server defaults",
    "配置不是合法 JSON": "config is not valid JSON",
    "配置必须是 JSON 对象": "config must be a JSON object",
    "这个任务正在跑，先中止或等它结束": "this job is already running; stop it or wait for it to finish",
    "克隆引擎必须选一段已切好的参考音频": "the clone engine needs a reference clip that has already been cut",
    "克隆引擎缺参考文本": "the clone engine needs the reference text",
}

# Substring replacements, applied in order; they cover messages with embedded values
# (URLs, paths, engine names, byte counts) that cannot be matched whole.
REPLACE: list[tuple[str, str]] = [
    ("只支持 http/https，这是 ", "only http/https is supported, got "),
    ("URL 里没有主机名：", "no host name in the URL: "),
    ("域名解析失败：", "DNS lookup failed: "),
    ("拒绝访问内网地址：", "refusing to fetch an internal address: "),
    ("。若这是你自己的内网站点，把域名加进环境变量 SLIDECAST_URL_ALLOW",
     ". If this is your own internal site, add the domain to SLIDECAST_URL_ALLOW"),
    ("服务器用 br 压缩，当前未安装 brotli；换一个 URL 或装 brotli",
     "the server used br compression and brotli is not installed; try another URL or install brotli"),
    ("不支持的 Content-Encoding: ", "unsupported Content-Encoding: "),
    (" 上限，已中止：", " limit exceeded, aborted: "),
    ("服务器返回空内容：", "the server returned an empty body: "),
    ("认不出内容类型（Content-Type: ", "unrecognised content type (Content-Type: "),
    ("）—— 可能是二进制或需要登录的页面", ") — binary data, or a page behind a login"),
    ("：", " at "),                      # generic "label：value" split inside fetch errors
    ("连不上：", "could not connect: "),
    ("跳转超过 ", "more than "),
    (" 次，放弃：", " redirects, giving up: "),
    ("不支持的格式 ", "unsupported format "),
    ("上传中断（", "upload interrupted ("),
    (" 字节）", " bytes)"),
    ("未知引擎 ", "unknown engine "),
    ("HTTP ", "HTTP "),
]

# Stage keys map to short labels the frontend renders; keep them in sync with web/i18n.js.
STAGE_LABELS: dict[str, dict[str, str]] = {
    "pending":     {"zh": "待配置", "en": "awaiting config"},
    "launching":   {"zh": "启动流水线", "en": "launching pipeline"},
    "no_output":   {"zh": "没有生成 out.mp4", "en": "no out.mp4 produced"},
    "queued":      {"zh": "排队等待资源", "en": "queued"},
    "download":    {"zh": "下载语料", "en": "downloading corpus"},
    "video":       {"zh": "处理视频", "en": "processing video"},
    "corpus":      {"zh": "语料就绪", "en": "corpus ready"},
    "ingest":      {"zh": "解析材料", "en": "parsing material"},
    "author":      {"zh": "生成讲稿", "en": "writing script"},
    "deck":        {"zh": "排版 PPT", "en": "laying out slides"},
    "voice":       {"zh": "配音", "en": "synthesizing voice"},
    "voice_done":  {"zh": "配音完成", "en": "voice done"},
    "render":      {"zh": "渲染画面", "en": "rendering frames"},
    "mux":         {"zh": "封装视频", "en": "muxing video"},
    "done":        {"zh": "完成", "en": "done"},
    "failed":      {"zh": "失败", "en": "failed"},
    "canceled":    {"zh": "已取消", "en": "canceled"},
    "interrupted": {"zh": "上次中断", "en": "interrupted last time"},
}


def normalize_lang(*candidates: str | None) -> str:
    """First candidate that names a supported language wins ('en-US' -> 'en')."""
    for c in candidates:
        if not c:
            continue
        low = c.strip().lower().replace("_", "-")
        for lang in LANGS:
            if low == lang or low.startswith(lang + "-"):
                return lang
    return "zh"


def to_en(msg: str) -> str:
    """Best-effort English rendering of a handler message; unknown text passes through."""
    if not msg:
        return msg
    if msg in EXACT:
        return EXACT[msg]
    out = msg
    for zh, en in REPLACE:
        out = out.replace(zh, en)
    return out


def stage_label(key: str, lang: str = "zh", fallback: str = "") -> str:
    entry = STAGE_LABELS.get(key or "")
    if not entry:
        return fallback or key
    return entry.get(lang) or entry["zh"]


def stage_key_for(text: str, default: str = "") -> str:
    """Reverse lookup so legacy meta.json files (Chinese stage text, no key) still localize."""
    for key, labels in STAGE_LABELS.items():
        if text == labels["zh"]:
            return key
    return default

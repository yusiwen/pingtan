#!/usr/bin/env python3
"""URL 语料抓取：安全闸门 + 流式下载 + 类型嗅探 + 正文抽取。

    python fetch_url.py https://arxiv.org/pdf/1706.03762v7 -o /tmp/x.pdf
    python fetch_url.py https://www.ruanyifeng.com/blog/... -o /tmp/x.md

设计见 docs/url-and-arxiv.md。本模块只负责"把 URL 变成磁盘上的文件 / 一段正文"，
文档类（pdf/docx/pptx）的解析交给 ingest.py 按后缀复用现有函数，避免两套逻辑。

安全约定（可用环境变量覆盖，均默认关闭放行）：
- 只允许 http/https
- 解析 DNS 后拒绝回环/内网/链路本地/保留地址（防 SSRF）
- 每次 3xx 跳转后重新校验，最多 5 跳
- 单文件上限 2GB，总超时 120s
- `SLIDECAST_URL_ALLOW=example.com,*.corp.local` 白名单放行指定主机（内网 Wiki 等）
"""
from __future__ import annotations

import gzip
import hashlib
import ipaddress
import os
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
MAX_BYTES = int(os.environ.get("SLIDECAST_URL_MAX_MB", "2048")) * 1024 * 1024
TIMEOUT = float(os.environ.get("SLIDECAST_URL_TIMEOUT", "120"))
MAX_HOPS = 5

CTYPE_EXT = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "text/html": ".html",
    "application/xhtml+xml": ".html",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
    "application/json": ".json",
    "video/mp4": ".mp4",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
}

# 需要 yt-dlp 而不是直连下载的站点（阶段 2 使用，这里只做判定）
VIDEO_SITES = (
    "youtube.com", "youtu.be", "bilibili.com", "b23.tv", "v.qq.com",
    "youku.com", "iqiyi.com", "douyin.com", "vimeo.com", "ted.com",
)


class FetchError(RuntimeError):
    """抓取失败。message 直接给用户看，要可读。"""


# --------------------------------------------------------------- 安全闸门
def _allow_patterns() -> list[str]:
    raw = os.environ.get("SLIDECAST_URL_ALLOW", "")
    return [p.strip().lower() for p in raw.split(",") if p.strip()]


def _allowed_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    for pat in _allow_patterns():
        if pat in ("*", "all"):
            return True
        if pat.startswith("*.") and (host == pat[2:] or host.endswith(pat[1:])):
            return True
        if host == pat:
            return True
    return False


# 显式黑名单而不是 ipaddress.is_private：
# 代理 TUN 会把**所有**公网域名解析到 fake-ip 段 198.18.0.0/15，用 is_private 判断会误杀
# 一切外网（本机 arxiv.org → 198.18.6.74）。198.18/15 在本机不可路由、连出去仍要经代理，
# 放行它不会多出一条内网入口。
_BAD_NETS = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8",          # 本网络
    "127.0.0.0/8",        # 回环
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",   # 内网
    "169.254.0.0/16",     # 链路本地，含云元数据 169.254.169.254
    "100.64.0.0/10",      # 运营商级 NAT
    "192.0.0.0/24", "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24",  # 保留/文档段
    "224.0.0.0/4", "240.0.0.0/4",   # 组播 / 保留
    "::/128", "::1/128", "fc00::/7", "fe80::/10",      # IPv6 对应段
)]


def _bad_ip(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return True
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return any(a in net for net in _BAD_NETS)


def check_url(url: str) -> str:
    """校验 schema、主机与解析出的地址。返回规范化后的 URL。"""
    u = urllib.parse.urlparse(url.strip())
    if u.scheme not in ("http", "https"):
        raise FetchError(f"只支持 http/https，这是 {u.scheme or '无协议'}：{url[:80]}")
    host = u.hostname or ""
    if not host:
        raise FetchError(f"URL 里没有主机名：{url[:80]}")
    if _allowed_host(host):
        return url.strip()
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise FetchError(f"域名解析失败：{host}（{e}）") from e
    ips = {str(i[4][0]) for i in infos}
    bad = [ip for ip in ips if _bad_ip(ip)]
    if bad:
        raise FetchError(
            f"拒绝访问内网地址：{host} → {', '.join(sorted(bad)[:3])}。"
            f"若这是你自己的内网站点，把域名加进环境变量 SLIDECAST_URL_ALLOW")
    return url.strip()


# --------------------------------------------------------------- 类型判定
def _sniff_kind(head: bytes) -> str:
    """按 magic bytes 判定真实类型，不信扩展名。"""
    if head.startswith(b"%PDF"):
        return ".pdf"
    if head[:4] == b"PK\x03\x04":          # zip 容器：docx/pptx/xlsx，具体看内部目录
        return ".zip"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return ".wav"
    if head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3"):
        return ".mp3"
    if head.startswith(b"fLaC"):
        return ".flac"
    if head.startswith(b"OggS"):
        return ".ogg"
    if head[4:8] == b"ftyp":
        return ".mp4"
    if head.startswith(b"\x1f\x8b"):
        return ".gz"
    low = head.lstrip()[:400].lower()
    if low.startswith((b"<!doctype html", b"<html")) or b"<html" in low[:200]:
        return ".html"
    return ""


def _zip_kind(path: Path) -> str:
    """docx/pptx/xlsx 都是 zip；靠内部目录名判，不信 Content-Type。"""
    import zipfile

    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
    except Exception:  # noqa: BLE001
        return ""
    if any(n.startswith("ppt/") for n in names):
        return ".pptx"
    if any(n.startswith("word/") for n in names):
        return ".docx"
    if any(n.startswith("xl/") for n in names):
        return ".xlsx"
    return ""


def _ext_from_ctype(ctype: str) -> str:
    base = (ctype or "").split(";")[0].strip().lower()
    return CTYPE_EXT.get(base, "")


def _ext_from_url(url: str) -> str:
    path = urllib.parse.urlparse(url).path
    suf = Path(path).suffix.lower()
    return suf if re.fullmatch(r"\.[a-z0-9]{1,5}", suf or "") else ""


def is_video_site(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return any(host == s or host.endswith("." + s) for s in VIDEO_SITES)


def _decode_body(raw: bytes, encoding: str) -> bytes:
    enc = (encoding or "").lower().strip()
    if not enc or enc == "identity":
        return raw
    if enc == "gzip":
        return gzip.decompress(raw)
    if enc == "deflate":
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return zlib.decompress(raw, -zlib.MAX_WBITS)
    if enc == "br":
        raise FetchError("服务器用 br 压缩，当前未安装 brotli；换一个 URL 或装 brotli")
    raise FetchError(f"不支持的 Content-Encoding: {enc}")


# --------------------------------------------------------------- 下载
class _StopRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随跳转。

    默认的 urlopen 会自己跟 302 —— 那样"每跳重新校验"就是一句空话：
    一个 302 指向 169.254.169.254 会直接被连上去（云元数据泄露）。
    返回 None 让 urlopen 抛 HTTPError(3xx)，由 fetch_to_file 的循环接管并逐跳校验。
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


_OPENER = urllib.request.build_opener(_StopRedirect)


def _open_once(url: str):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/pdf;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    })
    return _OPENER.open(req, timeout=TIMEOUT)


def fetch_to_file(url: str, workdir: Path) -> Path:
    """下载到 workdir/url/<sha1>/raw.<ext>，带缓存。返回落盘路径。"""
    url = check_url(url)
    key = hashlib.sha1(url.encode()).hexdigest()[:16]
    dest_dir = workdir / "url" / key
    if dest_dir.is_dir():
        for f in dest_dir.iterdir():          # 只认完成的 raw.<ext>，别把 raw.part 当缓存
            if f.name.startswith("raw.") and f.suffix != ".part" and f.stat().st_size > 0:
                print(f"  [URL] 命中缓存 {f.name}", file=sys.stderr)
                return f
    dest_dir.mkdir(parents=True, exist_ok=True)

    cur = url
    for hop in range(MAX_HOPS + 1):
        try:
            with _open_once(cur) as r:
                ctype = r.headers.get("Content-Type", "")
                enc = r.headers.get("Content-Encoding", "")
                final = r.geturl()

                ext = _ext_from_url(final) or _ext_from_ctype(ctype)
                # 流式落盘，边写边判类型；先写 .part 再改名，避免半截文件进缓存
                part = dest_dir / "raw.part"
                total = 0
                head = b""
                with part.open("wb") as fh:
                    while True:
                        chunk = r.read(256 * 1024)
                        if not chunk:
                            break
                        if not head:
                            head = chunk[:512]
                        total += len(chunk)
                        if total > MAX_BYTES:
                            fh.close()
                            part.unlink(missing_ok=True)
                            raise FetchError(
                                f"文件超过 {MAX_BYTES // 1024 // 1024}MB 上限，已中止：{final[:100]}")
                        fh.write(chunk)
                if total == 0:
                    part.unlink(missing_ok=True)
                    raise FetchError(f"服务器返回空内容：{final[:100]}")

                # 压缩体（有些站即使没请求也发 gzip）解压后重新落盘
                if enc and enc.lower() not in ("identity",):
                    raw = _decode_body(part.read_bytes(), enc)
                    part.write_bytes(raw)
                    head = raw[:512]
                    total = len(raw)

                sniffed = _sniff_kind(head)
                if sniffed == ".gz":       # 内容本身是 gzip 文件（罕见）
                    part.write_bytes(gzip.decompress(part.read_bytes()))
                    head = part.read_bytes()[:512]
                    sniffed = _sniff_kind(head)
                if sniffed == ".zip":      # docx/pptx/xlsx 都是 zip 容器，看内部目录
                    sniffed = _zip_kind(part) or _ext_from_ctype(ctype) or ext or ".zip"

                use = sniffed or ext
                if not use:
                    part.unlink(missing_ok=True)
                    raise FetchError(
                        f"认不出内容类型（Content-Type: {ctype or '空'}）—— "
                        f"可能是二进制或需要登录的页面：{final[:100]}")

                dest = dest_dir / f"raw{use}"
                part.replace(dest)
                (dest_dir / "meta.json").write_text(
                    f'{{"url": {_j(url)!r}, "final": {_j(final)!r}, '
                    f'"ctype": {_j(ctype)!r}, "bytes": {total}}}',
                    encoding="utf-8")
                size = f"{total / 1024:.0f} KB" if total >= 1024 else f"{total} B"
                print(f"  [URL] {size} → raw{use}  ({final[:90]})", file=sys.stderr)
                return dest
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                nxt = e.headers.get("Location") or ""
                cur = urllib.parse.urljoin(cur, nxt)
                check_url(cur)                      # 每跳都重新校验
                continue
            raise FetchError(f"HTTP {e.code} {e.reason}：{cur[:100]}") from e
        except urllib.error.URLError as e:
            raise FetchError(f"连不上：{e.reason}（{cur[:100]}）") from e
    raise FetchError(f"跳转超过 {MAX_HOPS} 次，放弃：{url[:100]}")


def _j(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


# --------------------------------------------------------------- 正文抽取
def html_to_text(raw: str) -> str:
    """trafilatura 抽正文；抽不出来（<200 字）才退回正则去标签。"""
    try:
        import trafilatura

        got = trafilatura.extract(raw, include_comments=False, include_tables=True,
                                  include_formatting=False, favor_recall=True)
    except Exception:  # noqa: BLE001  库有问题不该让整个流程挂掉
        got = None
    if got and len(got.strip()) >= 200:
        return got
    from ingest import from_html     # 延迟导入：ingest 反过来依赖本模块

    return from_html(raw)


def read_text_file(p: Path) -> str:
    """按 BOM / meta charset / utf-8 顺序解码。"""
    raw = p.read_bytes()
    m = re.search(rb'charset=["\']?\s*([\w-]{2,20})', raw[:4096], re.I)
    for enc in ([m.group(1).decode()] if m else []) + ["utf-8-sig", "gb18030"]:
        try:
            text = raw.decode(enc)
            if text.count("\ufffd") <= len(text) // 200:
                return text
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="抓 URL：下载文件或抽正文")
    ap.add_argument("url")
    ap.add_argument("-o", "--out", help="输出路径（html 时输出纯文本）")
    ap.add_argument("-d", "--workdir", default=".", help="缓存目录")
    args = ap.parse_args()

    try:
        p = fetch_to_file(args.url, Path(args.workdir))
    except FetchError as e:
        print(f"!! {e}", file=sys.stderr)
        return 2
    if p.suffix in (".html", ".htm"):
        text = html_to_text(read_text_file(p))
        out = Path(args.out or "url.md")
        out.write_text(text, encoding="utf-8")
        print(f"→ {out}: {len(text)} 字（正文抽取）")
    else:
        out = Path(args.out or p.name)
        if out != p:
            out.write_bytes(p.read_bytes())
        print(f"→ {out}: {p.stat().st_size} 字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

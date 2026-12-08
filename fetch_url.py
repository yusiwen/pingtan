#!/usr/bin/env python3
"""URL corpus fetching: safety gate + streaming download + type sniffing + text extraction.

    python fetch_url.py https://arxiv.org/pdf/1706.03762v7 -o /tmp/x.pdf
    python fetch_url.py https://www.ruanyifeng.com/blog/... -o /tmp/x.md

Design notes: docs/url-and-arxiv.md. This module only turns a URL into a file on disk or a piece
of text; parsing of documents (pdf/docx/pptx) is delegated to ingest.py by suffix so there is only one implementation.

Safety rules (overridable by env vars; nothing is allowlisted by default):
- http/https only
- resolve DNS, then reject loopback / private / link-local / reserved addresses (SSRF protection)
- re-validate after every 3xx hop, at most 5 hops
- 2GB per file, 120s overall timeout
- `PINGTAN_URL_ALLOW=example.com,*.corp.local` allowlists specific hosts (internal wiki etc.)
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
MAX_BYTES = int(os.environ.get("PINGTAN_URL_MAX_MB", "2048")) * 1024 * 1024
TIMEOUT = float(os.environ.get("PINGTAN_URL_TIMEOUT", "120"))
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

# Sites that need yt-dlp instead of a plain download (detection only; see fetch_video.py)
VIDEO_SITES = (
    "youtube.com", "youtu.be", "bilibili.com", "b23.tv", "v.qq.com",
    "youku.com", "iqiyi.com", "douyin.com", "vimeo.com", "ted.com",
)


class FetchError(RuntimeError):
    """Fetch failed. The message is shown to users, so keep it readable."""


# --------------------------------------------------------------- safety gate
def _allow_patterns() -> list[str]:
    raw = os.environ.get("PINGTAN_URL_ALLOW", "")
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


# Explicit denylist instead of ipaddress.is_private:
# a proxy TUN resolves **every** public hostname into the fake-ip range 198.18.0.0/15, so
# is_private would reject all of them (arxiv.org -> 198.18.6.74 on this host). 198.18/15 is not
# routable here and still leaves through the proxy, so allowing it opens no internal path.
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
    """Validate scheme, host and resolved addresses. Returns the normalized URL."""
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
            f"若这是你自己的内网站点，把域名加进环境变量 PINGTAN_URL_ALLOW")
    return url.strip()


# --------------------------------------------------------------- type detection
def _sniff_kind(head: bytes) -> str:
    """Detect the real type from magic bytes; never trust the extension."""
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
    """docx/pptx/xlsx are all zip containers; look at the internal directory, not Content-Type."""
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


# --------------------------------------------------------------- arXiv
ARXIV_HOSTS = ("arxiv.org", "export.arxiv.org", "ar5iv.labs.arxiv.org", "ar5iv.org")
NEW_ID = re.compile(r"\b(\d{4}\.\d{4,5})(v\d+)?\b")
OLD_ID = re.compile(r"\b((?:[a-z-]+(?:\.[A-Z]{2})?)/\d{7})(v\d+)?\b")


def arxiv_id(url_or_id: str) -> tuple[str, str] | None:
    """`(id, version)` for an arXiv URL or a bare id, otherwise None.

    Accepts `arxiv.org/abs|pdf/<id>`, `export.arxiv.org/...`, ar5iv links and bare ids
    (`1706.03762`, `hep-th/9901001`). A URL on another host is never treated as a paper.
    """
    s = (url_or_id or "").strip()
    if not s:
        return None
    for rx in (OLD_ID, NEW_ID):
        m = rx.fullmatch(s)
        if m:
            return m.group(1), m.group(2) or ""
    u = urllib.parse.urlparse(s if "://" in s else "https://" + s)
    host = (u.hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in ARXIV_HOSTS):
        return None
    hay = u.path + ("?" + u.query if u.query else "")   # export API keeps the id in the query string
    for rx in (OLD_ID, NEW_ID):
        m = rx.search(hay)
        if m:
            return m.group(1), m.group(2) or ""
    return None


def arxiv_meta(aid: str) -> dict:
    """Title / authors / abstract from the export API (Atom, keyless, one small request)."""
    url = f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(aid)}"
    check_url(url)
    with _open_once(url) as r:
        xml = r.read().decode("utf-8", errors="replace")
    import xml.etree.ElementTree as ET

    ns = {"a": "http://www.w3.org/2005/Atom"}
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise FetchError(f"arXiv 元数据不是合法 XML：{e}") from e
    entry = root.find("a:entry", ns)
    if entry is None:
        raise FetchError(f"arXiv 上找不到这个条目：{aid}")

    def txt(tag: str) -> str:
        node = entry.find(f"a:{tag}", ns)
        return re.sub(r"\s+", " ", (node.text or "")).strip() if node is not None else ""

    authors = [re.sub(r"\s+", " ", (a.find("a:name", ns).text or "")).strip()
               for a in entry.findall("a:author", ns) if a.find("a:name", ns) is not None]
    return {"id": aid, "title": txt("title"), "authors": authors, "abstract": txt("summary")}


def arxiv_pdf_url(aid: str, version: str = "") -> str:
    return f"https://arxiv.org/pdf/{aid}{version}"


def arxiv_html_url(aid: str) -> str:
    """ar5iv renders formulas as MathML, which reads far better than two-column PDF text."""
    return f"https://ar5iv.labs.arxiv.org/html/{aid}"


# --------------------------------------------------------------- download
class _StopRedirect(urllib.request.HTTPRedirectHandler):
    """Do not follow redirects.

    urlopen follows 302 on its own, which would make "re-validate every hop" a lie:
    a 302 pointing at 169.254.169.254 would simply be connected to (cloud metadata leak).
    Returning None makes urlopen raise HTTPError(3xx); the loop in fetch_to_file takes over and checks each hop.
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
    """Download to workdir/url/<sha1>/raw.<ext>, with caching. Returns the path on disk."""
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
                # stream to disk, sniffing while writing; write .part first and rename, so no half file lands in the cache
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

                # some sites send gzip even when not asked; decompress and rewrite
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


# --------------------------------------------------------------- text extraction
def html_to_text(raw: str) -> str:
    """Extract the body with trafilatura; fall back to a tag-stripping regex when it yields <200 chars."""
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
    """Decode trying BOM, then the meta charset, then utf-8."""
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

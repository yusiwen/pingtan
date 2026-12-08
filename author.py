#!/usr/bin/env python3
"""source.md -> deck.json

Three modes:
  --mode script   rule-based: one page per section, the original wording is the narration
                  (no network, no LLM, always works)
  --mode llm      have an LLM rewrite it in a lecturer's voice (OpenAI-compatible API or ollama)

LLM backends (probed in order):
  OPENAI_API_KEY + OPENAI_BASE_URL    (DeepSeek / Moonshot / local vLLM all go here)
  OLLAMA_HOST + PINGTAN_OLLAMA_MODEL (defaults: http://localhost:11434 + qwen3:8b)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

CHARS_PER_SEC = 4.6        # Chinese TTS at --rate=-4%, measured
EN_CHARS_PER_SEC = 12.8    # English: 13,063 characters of narration rendered ≈ 17 minutes
CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def detect_lang(text: str) -> str:
    """`zh` when CJK characters are at least 20% of the non-space text, else `en`."""
    body = re.sub(r"\s+", "", text)
    if not body:
        return "zh"
    return "zh" if len(CJK.findall(body)) / len(body) >= 0.2 else "en"


def chars_per_sec(lang: str) -> float:
    return CHARS_PER_SEC if lang == "zh" else EN_CHARS_PER_SEC

SPEC = """你是企业内训讲师。把下面的材料写成一份 {minutes} 分钟的中文课堂汇报讲稿，输出严格 JSON。

硬性要求：
1. 页数 {pages}，第 1 页 type=cover（title + subtitle，副标题两行：主题一句话 + "汇报人：____"）；
   1 页 type=section 做分段；至少 1 页 type=statement 放全篇最有冲击力的一句结论；
   最后 1 页 type=bullets：材料里确有可执行的小节时写"今天的三个作业"（3 条就是小节名原文），
   没有就写"小结"做总结。不许编造材料里没有的作业。其余为 type=bullets。
2. 每页 notes 是口播稿（不是摘要）：口语化、可出现"我们/大家/说白了"，禁止"综上所述"；
   每页 {per_slide_lo}–{per_slide_hi} 字，全篇合计 {total_lo}–{total_hi} 字；页与页之间要有承接句。
3. bullets 每页 3–5 条，每条 ≤22 个汉字，是提示词不是句子；细节用 {{"text":"...","level":1}}，每页最多 2 条。
4. 只使用材料里的信息：数字、条款、术语照抄原文，不许编造数据或案例。
5. footer 写培训主题与日期。

JSON 结构：
{{"title":"...","subtitle":"...","footer":"...","slides":[
 {{"type":"cover","subtitle":"...\\n汇报人：___"}},
 {{"type":"section","kicker":"PART 01","title":"一、...","notes":"..."}},
 {{"type":"bullets","kicker":"PART 01","title":"...","bullets":["...",{{"text":"...","level":1}}],"notes":"..."}},
 {{"type":"statement","big":"「...」","sub":"...","notes":"..."}}]}}
只输出 JSON，不要代码块围栏，不要解释。

===== 材料开始 =====
{source}
===== 材料结束 ====="""


# ---------------------------------------------------------------- LLM backends
def backend() -> tuple[str, dict] | None:
    key = os.getenv("OPENAI_API_KEY") or os.getenv("PINGTAN_API_KEY")
    if key:
        return "openai", {
            "key": key,
            "base": (os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/"),
            "model": os.getenv("PINGTAN_MODEL") or os.getenv("OPENAI_MODEL") or "gpt-4o-mini",
        }
    host = os.getenv("OLLAMA_HOST") or "http://localhost:11434"
    model = os.getenv("PINGTAN_OLLAMA_MODEL")
    if model:
        return "ollama", {"base": host.rstrip("/"), "model": model}
    try:  # 本地 ollama 有没有能对话的模型
        with urllib.request.urlopen(f"{host.rstrip('/')}/api/tags", timeout=3) as r:
            names = [m["name"] for m in json.load(r)["models"]]
        chat = [n for n in names if not re.search(r"bge|embed|nomic|minilm|rerank", n)]
        if chat:
            return "ollama", {"base": host.rstrip("/"), "model": chat[0]}
    except Exception:  # noqa: BLE001
        pass
    return None


def call_llm(be: tuple[str, dict], prompt: str) -> str:
    kind, cfg = be
    if kind == "openai":
        body = {"model": cfg["model"], "temperature": 0.4,
                "messages": [{"role": "user", "content": prompt}]}
        url = f"{cfg['base']}/chat/completions"
        headers = {"Authorization": f"Bearer {cfg['key']}", "Content-Type": "application/json"}
    else:
        body = {"model": cfg["model"], "stream": False, "format": "json",
                "options": {"temperature": 0.4},
                "messages": [{"role": "user", "content": prompt}]}
        url = f"{cfg['base']}/api/chat"
        headers = {"Content-Type": "application/json"}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{kind} HTTP {e.code}: {e.read().decode(errors='replace')[:400]}") from e
    if kind == "openai":
        return data["choices"][0]["message"]["content"]
    return data["message"]["content"]


def parse_json(text: str) -> dict:
    text = re.sub(r"^\s*```(?:json)?|```\s*$", "", text.strip(), flags=re.M).strip()
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j < 0:
        raise ValueError("回复里没有 JSON")
    return json.loads(text[i : j + 1])


# ---------------------------------------------------------------- rule-based mode
CLEAN = re.compile(r"^\[(?:\d+:\d+|p\.\d+|slide \d+)\]$")


def clean_source(raw: str) -> str:
    lines = []
    for ln in raw.splitlines():
        s = ln.strip()
        if CLEAN.match(s):
            continue
        s = re.sub(r"^\[\d{1,2}:\d{2}(?::\d{2})?\]\s*", "", s)  # ASR 时间戳
        s = re.sub(r"^\[(?:p\.\d+|slide \d+)\]\s*", "", s)
        if s:
            lines.append(s)
    return "\n".join(lines)


HEADING = re.compile(r"^(?:#{1,6}\s+|【.+?】|第[一二三四五六七八九十百]+[章节部分讲]\s*|"
                     r"[一二三四五六七八九十]+[、.]\s*|\d+[、.．](?!\s*\d)\s*|[（(]\d+[)）]\s*)(.+)$")
# "1 Introduction" / "3.1 Encoder and Decoder Stacks": English papers number sections with an ASCII
# period, which HEADING deliberately does not accept. Used for `en` material only, so Chinese numbered
# lists keep their current meaning.
EN_HEADING = re.compile(r"^(\d{1,2}(?:\.\d{1,2})*\.?\s+[A-Z][^.!?]{1,58})$")


HEAD_NUM = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,2})$")
HEAD_NAME = re.compile(r"^[A-Z][A-Za-z][A-Za-z'\u2019\- ]{2,58}$")


def split_sections(text: str, lang: str = "zh") -> list[tuple[str, str]]:
    secs: list[tuple[str, str]] = []
    title, buf, pending = "", [], ""
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("## 来源:"):
            continue
        if lang == "en" and HEAD_NUM.fullmatch(s):
            pending = s                # section numbers sit on their own line in two-column PDFs
            continue
        if lang == "en" and pending:
            pending = ""
            if HEAD_NAME.match(s) and not s.endswith("."):
                if buf:
                    secs.append((title, " ".join(buf)))
                title, buf = s, []     # the name line alone is the title; the number adds nothing spoken
                continue
        m = HEADING.match(s) or (EN_HEADING.match(s) if lang == "en" else None)
        if m:
            if buf:
                secs.append((title, " ".join(buf)))
            title, buf = m.group(1).strip()[:48], []
        else:
            buf.append(s)
    if buf:
        secs.append((title, " ".join(buf)))
    return [s for s in secs if s[1].strip()]


SENT = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")

# Periods that end an abbreviation rather than a sentence (English only)
ABBREV = ("e.g.", "i.e.", "et al.", "Fig.", "Figs.", "Eq.", "Eqs.", "Sec.", "Secs.", "vs.",
          "cf.", "Dr.", "Mr.", "Ms.", "Mrs.", "No.", "approx.", "resp.", "Inc.", "Ltd.", "St.")
DOT = "\ue000"        # private-use sentinel; never appears in real text


def sentences_of(text: str, lang: str = "zh") -> list[str]:
    """Split into sentences. Chinese splits on its own marks; English needs `.` plus abbreviation guards."""
    if lang != "en":
        return [s.strip() for s in SENT.findall(text) if s.strip()]
    t = text
    for a in ABBREV:
        t = t.replace(a, a.replace(".", DOT))
    t = re.sub(r"(?<=\d)\.(?=\d)", DOT, t)                # 3.5
    t = re.sub(r"(?<=\b[A-Z])\.(?=[A-Z])", DOT, t)          # initials: V. G.
    parts = re.split(r'(?<=[.!?])["\')\]]?(?:\s+|$)', t)
    return [p.replace(DOT, ".").strip() for p in parts if p.replace(DOT, ".").strip()]


# Phrases that only open or close a sentence are meaningless fragments as bullets
BAD_HEAD = re.compile(r"^(还|或者|或|而是|而|但|但是|也|就|所以|因此|如果|因为|"
                      r"比如|比如说|另外|其次|最后|第一|第二|第三|首先|同时|这样)")
BAD_TAIL = re.compile(r"[的了也呢啊吧是]|[的地得]$")
EN_TAIL = ("and", "or", "the", "of", "to", "with", "for", "in", "a", "an", "by", "as", "that")


def clip_words(text: str, n: int) -> str:
    """Clip English at a word boundary, never mid-word."""
    text = text.strip()
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0]
    return (cut or text[:n]).rstrip(" ,;:.-—")


def chunk(text: str, lo: int, hi: int, lang: str = "zh") -> list[str]:
    sents = sentences_of(text, lang)
    out, cur = [], ""
    for s in sents:
        if cur and len(cur) + len(s) > hi:
            out.append(cur)
            cur = s
        else:
            cur += (" " if (lang == "en" and cur) else "") + s
        if len(cur) >= lo and len(s) > (18 if lang == "zh" else 60):
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    # merge fragments that are too short into the previous one, avoid 7-second pages
    floor = 70 if lang == "zh" else 200
    merged: list[str] = []
    for c in out:
        if merged and len(c) < floor:
            merged[-1] += (" " if lang == "en" else "") + c
        else:
            merged.append(c)
    return merged


def bullets_from(text: str, n: int = 4, lang: str = "zh") -> list[str]:
    """Pick a few fragments that can stand on their own as bullets."""
    if lang == "en":
        cand: list[str] = []
        for s in re.split(r"(?<=[.!?])\s+|;|:\s", text):
            s = s.strip(" \t")
            words = s.split()
            if not (2 <= len(words) <= 9) or not s[:1].isupper() or words[-1].lower() in EN_TAIL:
                continue
            if s.lower().startswith(("table ", "figure ", "fig. ", "algorithm ")):
                continue
            if s not in cand:
                cand.append(s)
            if len(cand) >= n:
                break
        if len(cand) >= 2:
            return cand
        first = sentences_of(text, "en")
        head = clip_words(first[0], 56) if first else ""
        return ([head] if head else []) + [c for c in cand if c != head][:2]
    cand = []
    for s in re.split(r"[。！？!?；;，,、：:]", text):
        s = s.strip("　 \t")
        if not (6 <= len(s) <= 22):
            continue
        if BAD_HEAD.match(s) or BAD_TAIL.search(s):
            continue
        if s not in cand:
            cand.append(s)
        if len(cand) >= n:
            break
    if len(cand) >= 2:
        return cand
    # fallback: take the first sentence up to its punctuation (never cut mid-sentence)
    first = sentences_of(text)[0] if sentences_of(text) else text.strip()
    cut = max((first.rfind(x) for x in "，、,"), default=-1)
    head = first[: cut if cut >= 6 else min(len(first), 22)]
    return [head.strip("，、, ")] + [c for c in cand if c not in head][:2]


def pick_key(sents: list[str], lang: str) -> str:
    """The sentence worth stopping on: the longest one that still reads like prose."""
    if not sents:
        return ""
    if lang == "zh":
        return max(sents, key=len)

    def prose(s: str) -> bool:
        words = s.split()
        if len(words) < 6:
            return False
        caps = sum(1 for w in words if w[:1].isupper())
        return caps / len(words) < 0.4          # table headers are Title Case everywhere

    return max([s for s in sents if prose(s)] or [""], key=len) or max(sents, key=len)


def _real_heading(title: str, lang: str) -> bool:
    """A section name that can be handed to a listener as a task; page numbers and version tags cannot."""
    t = re.sub(r"^[\s一二三四五六七八九十\d]+[、.．)）]\s*", "", title or "").strip()
    if len(t) < 6:
        return False
    if re.fullmatch(r"[\dvV.\s/\-()]+", t):        # "5", "v7)]", "12 Jun 2017 17"
        return False
    if lang == "en" and len(t.split()) < 2:
        return False
    return True


TPL = {
    "zh": {
        "cover": "大家好，今天这节的内容是{footer}。我会用大约{n}分钟，把材料里的关键部分过一遍，"
                 "重点放在大家实际会用到的地方。",
        "pause_sub": "这一条最容易在实操里走偏",
        "pause": "这里我想停一下。{key}。这一条是材料里最容易被忽略、但最容易出问题的部分，"
                 "大家在实操前先把它记住。",
        "hw_title": "今天的三个作业",
        "hw_lead": "最后留三个作业，今天下班前都能做完。",
        "hw_item": "第{i}，{p}",
        "recap_title": "小结",
        "recap": "今天的内容就到这里。{footer}这一节，我们从「{first}」讲到「{last}」，"
                 "重点是刚才几页里反复出现的那些动作。有问题随时找我，下次见。",
    },
    "en": {
        "cover": "Today we're going through {footer}. I'll take about {n} minutes to walk through "
                 "the parts you'll actually use.",
        "pause_sub": "This is where it usually goes wrong",
        "pause": "Let's pause here. {key}. This is the part that is easiest to skip and most likely "
                 "to bite in practice, so hold on to it.",
        "hw_title": "Three things to try",
        "hw_lead": "Three things worth trying before the next session.",
        "hw_item": "{i}. {p}",
        "recap_title": "Recap",
        "recap": "That's {footer}. We went from {first} to {last}; everything else is in the "
                 "material. Ask me anything.",
    },
}


def target_pages(total_chars: int, lang: str) -> int:
    """Page-count estimate from the narration budget (zh: one page per 150 characters, en: 900)."""
    return round(total_chars / (150 if lang == "zh" else 900))


def script_mode(source: str, minutes: float, footer: str, lang: str = "zh") -> dict:
    tpl = TPL[lang]
    target = int(minutes * 60 * chars_per_sec(lang))
    if lang == "zh":
        lo, hi, per_page = 110, 190, 150
        want = max(5, min(14, round(target / per_page)))
    else:                                   # ~110-190 English words per page
        lo, hi, per_page = 605, 1045, 900
        want = max(4, min(14, round(target / per_page) + 2))
    secs = split_sections(source, lang) or [("", source)]
    pool: list[tuple[str, str]] = []
    for title, body in secs:
        if lang == "en" and len(body) < lo * 0.5:
            continue                 # the credit block under the title, or a stray caption fragment
        for c in chunk(body, lo, hi, lang):
            pool.append((title, c))
    # page count: Chinese keeps its historical formula; English follows the measured narration budget
    body_pages = want - 2
    if lang == "en" and pool:
        mean = sum(len(c) for _, c in pool) / len(pool)
        body_pages = max(2, min(len(pool), round(target / max(mean, 1.0))))
    # sample evenly, keep the original order
    if len(pool) > body_pages:
        step = len(pool) / body_pages
        pool = [pool[int(i * step)] for i in range(body_pages)]
    elif len(pool) < body_pages:  # 太短就把句子摊开
        flat = [c for _, c in pool] or [source[:400]]
        merged = chunk(" ".join(flat), lo * 0.6, hi * 0.7, lang)
        pool = [(secs[0][0] if secs else "", c) for c in merged][:body_pages]

    slides: list[dict] = [{"type": "cover",
               "subtitle": f"{footer}\n汇报人：____" if lang == "zh" else footer,
               "notes": tpl["cover"].format(footer=footer, n=int(minutes))}]
    total_secs = len(pool)
    used_titles: dict[str, int] = {}
    for idx, (sec_title, body) in enumerate(pool):
        kicker = f"PART {idx+1:02d}" if sec_title else None
        if sec_title:
            ttl = sec_title
        else:
            first = sentences_of(body, lang)
            ttl = clip(first[0], 20) if lang == "zh" else clip_words(first[0] if first else body, 60)
        if sec_title:
            used_titles[ttl] = used_titles.get(ttl, 0) + 1
            if used_titles[ttl] > 1:  # 同一小节拆成多页，别重复标题
                ttl = f"{sec_title}（续）" if lang == "zh" else f"{sec_title} (cont.)"
        s = {"type": "bullets", "title": ttl, "bullets": bullets_from(body, lang=lang),
             "notes": body}
        if kicker:
            s["kicker"] = kicker
        slides.append(s)
        # insert an emphasis page in the middle
        if total_secs >= 4 and idx == total_secs // 2:
            key = pick_key(sentences_of(body, lang), lang) or ttl
            key = clip(key, 32) if lang == "zh" else clip_words(key, 90)
            if lang == "zh":
                big = f"「{key.rstrip('。')}」"
            else:
                big = f"\u201c{key.rstrip('.')}\u201d"
            slides.append({"type": "statement", "big": big,
                           "sub": tpl["pause_sub"],
                           "notes": tpl["pause"].format(key=key.rstrip("。."), )})
    # Closing page. Only a script with real, task-shaped section names earns a homework page, and its
    # three items are those names verbatim -- never padded with an invented instruction (#3).
    heads = [re.sub(r"^[\s一二三四五六七八九十\d]+[、.．)）]\s*", "", t) for t, _ in secs if t]
    real = [h for h in heads if _real_heading(h, lang)]
    if lang == "zh" and len(real) >= 3:
        points = [clip(h, 20) for h in real[:3]]
        slides.append({"type": "bullets", "title": tpl["hw_title"], "bullets": points,
                       "notes": tpl["hw_lead"]
                                + "；".join(tpl["hw_item"].format(i=i + 1, p=p)
                                           for i, p in enumerate(points))
                                + "。今天就到这里，谢谢大家。"})
        print("  [收尾页] 作业页（3 条 = 小节标题原文）", file=sys.stderr)
    else:
        recap = [clip(t, 20) if lang == "zh" else clip_words(t, 44)
                 for t in [x.get("title") for x in slides[1:] if x.get("type") == "bullets"]
                 if t and t not in (tpl["recap_title"],)][:4]
        bodies = [s for s in slides[1:] if s.get("type") in ("bullets", "statement")]
        first = bodies[0].get("title") or footer if bodies else footer
        last = bodies[-1].get("title") or footer if bodies else footer
        slides.append({"type": "bullets", "title": tpl["recap_title"],
                       "bullets": recap or [footer[:30]],
                       "notes": tpl["recap"].format(footer=footer, first=first, last=last)})
        print("  [收尾页] 小结（材料没有可作任务的真实小节，未编造作业）"
              if lang == "zh" else "  [closing] recap page (no task-shaped sections; no invented homework)",
              file=sys.stderr)
    return {"title": footer, "subtitle": footer, "footer": footer, "slides": slides}


def sentences(t: str, lang: str = "zh") -> list[str]:
    return sentences_of(t, lang)


def clip(text: str, n: int) -> str:
    """Cut at punctuation, never mid-character."""
    text = text.strip()
    if len(text) <= n:
        return text
    for mark in ("。", "；", "！", "？", "，", "、"):
        cut = text.rfind(mark, 0, n)
        if cut >= n * 0.4:
            return text[:cut]
    return text[:n]


# ---------------------------------------------------------------- main flow
def validate(spec: dict) -> None:
    if not isinstance(spec.get("slides"), list) or not spec["slides"]:
        raise ValueError("缺 slides[]")
    ok = {"cover", "section", "bullets", "statement"}
    for i, s in enumerate(spec["slides"], 1):
        if s.get("type", "bullets") not in ok:
            raise ValueError(f"第 {i} 页 type 非法: {s.get('type')}")
        if not s.get("notes"):
            print(f"  ! 第 {i} 页没有口播稿（这页会静音）", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source", help="source.md（ingest.py 的产出，也可以是任意 txt/md）")
    ap.add_argument("-o", "--out", default="deck.json")
    ap.add_argument("--mode", default="auto", choices=["auto", "script", "llm"])
    ap.add_argument("--minutes", type=float, default=5.0)
    ap.add_argument("--title", default="", help="培训主题（写进封面/页脚）")
    ap.add_argument("--dry-run", action="store_true", help="只写提示词，不调模型")
    args = ap.parse_args()

    raw = Path(args.source).read_text(encoding="utf-8")
    source = clean_source(raw)
    if not source.strip():
        print("材料是空的", file=sys.stderr)
        return 2
    minutes = args.minutes
    lang = detect_lang(source)
    total = int(minutes * 60 * chars_per_sec(lang))
    pages = max(5, min(14, round(target_pages(total, lang))))
    footer = args.title or Path(args.source).stem
    if not args.title:
        first = next((ln.strip("# ").strip() for ln in raw.splitlines()
                      if ln.strip() and not ln.startswith("## 来源")), footer)
        footer = first[:40] or footer

    prompt = SPEC.format(minutes=int(minutes) if minutes.is_integer() else minutes,
                         pages=pages, per_slide_lo=110, per_slide_hi=190,
                         total_lo=int(total * 0.9), total_hi=int(total * 1.1),
                         source=source[:60000])

    be = backend() if args.mode in ("auto", "llm") else None
    if args.mode == "llm" and be is None:
        print("没找到 LLM 后端：设 OPENAI_API_KEY/OPENAI_BASE_URL，"
              "或 export PINGTAN_OLLAMA_MODEL=qwen3:8b", file=sys.stderr)
        Path(args.out + ".prompt.md").write_text(prompt, encoding="utf-8")
        print(f"已写出提示词 {args.out}.prompt.md（可直接喂给 Hermes）", file=sys.stderr)
        return 2

    if args.dry_run or (args.mode == "auto" and be is None):
        Path(args.out + ".prompt.md").write_text(prompt, encoding="utf-8")
        print(f"→ {args.out}.prompt.md ({len(prompt)} 字提示词)")
        if args.dry_run:
            return 0

    if args.mode == "script" or be is None:
        if len(source) < total * 0.7:
            print(f"  ! 材料只有 {len(source)} 字，撑不满 {minutes:g} 分钟"
                  f"（需要约 {total} 字）——成片会短于目标", file=sys.stderr)
        spec = script_mode(source, minutes, footer, lang)
        how = "script(规则)"
    else:
        print(f"调 LLM: {be[0]} / {be[1]['model']}", file=sys.stderr)
        try:
            spec = parse_json(call_llm(be, prompt))
            spec.setdefault("footer", footer)
            how = f"llm({be[1]['model']})"
            if args.mode == "auto":
                chars = sum(len(s.get("notes") or "") for s in spec["slides"])
                if chars < total * 0.5:  # 明显偷懒就退回规则模式
                    print(f"  LLM 只写了 {chars} 字，少于目标 {total} 的一半，退回规则模式",
                          file=sys.stderr)
                    spec = script_mode(source, minutes, footer, lang)
                    how = "script(LLM 太短兜底)"
        except Exception as e:  # noqa: BLE001  网络/额度/JSON 坏掉都不该崩
            print(f"  ! LLM 调用失败: {type(e).__name__}: {str(e)[:300]}", file=sys.stderr)
            Path(args.out + ".prompt.md").write_text(prompt, encoding="utf-8")
            if args.mode == "llm":
                print(f"提示词已写到 {args.out}.prompt.md，可以手动喂给模型", file=sys.stderr)
                return 2
            print("  退回规则模式（--mode auto）", file=sys.stderr)
            spec = script_mode(source, minutes, footer, lang)
            how = "script(LLM 失败兜底)"

    validate(spec)
    Path(args.out).write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    chars = sum(len(s.get("notes") or "") for s in spec["slides"])
    unit = "字" if lang == "zh" else "chars"
    print(f"→ {args.out}: {len(spec['slides'])} 页 / 口播 {chars} {unit} ≈ "
          f"{chars / chars_per_sec(lang) / 60:.1f} 分钟  [{how}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

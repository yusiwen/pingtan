#!/usr/bin/env python3
"""source.md -> deck.json

Three modes:
  --mode script   rule-based: one page per section, the original wording is the narration
                  (no network, no LLM, always works)
  --mode llm      have an LLM rewrite it in a lecturer's voice (OpenAI-compatible API or ollama)

LLM backends (probed in order):
  OPENAI_API_KEY + OPENAI_BASE_URL    (DeepSeek / Moonshot / local vLLM all go here)
  OLLAMA_HOST + SLIDECAST_OLLAMA_MODEL (defaults: http://localhost:11434 + qwen3:8b)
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

CHARS_PER_SEC = 4.6  # 中文 TTS 在 --rate=-4% 下的经验值

SPEC = """你是企业内训讲师。把下面的材料写成一份 {minutes} 分钟的中文课堂汇报讲稿，输出严格 JSON。

硬性要求：
1. 页数 {pages}，第 1 页 type=cover（title + subtitle，副标题两行：主题一句话 + "汇报人：____"）；
   1 页 type=section 做分段；至少 1 页 type=statement 放全篇最有冲击力的一句结论；
   最后 1 页 type=bullets，标题"今天的三个作业"，3 条可执行小任务。其余为 type=bullets。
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
    key = os.getenv("OPENAI_API_KEY") or os.getenv("SLIDECAST_API_KEY")
    if key:
        return "openai", {
            "key": key,
            "base": (os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/"),
            "model": os.getenv("SLIDECAST_MODEL") or os.getenv("OPENAI_MODEL") or "gpt-4o-mini",
        }
    host = os.getenv("OLLAMA_HOST") or "http://localhost:11434"
    model = os.getenv("SLIDECAST_OLLAMA_MODEL")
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
                     r"[一二三四五六七八九十]+[、.]\s*|\d+[、.．]\s*|[（(]\d+[)）]\s*)(.+)$")


def split_sections(text: str) -> list[tuple[str, str]]:
    secs: list[tuple[str, str]] = []
    title, buf = "", []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("## 来源:"):
            continue
        m = HEADING.match(s)
        if m:
            if buf:
                secs.append((title, " ".join(buf)))
            title, buf = m.group(1).strip()[:24], []
        else:
            buf.append(s)
    if buf:
        secs.append((title, " ".join(buf)))
    return [s for s in secs if s[1].strip()]


SENT = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")

# Phrases that only open or close a sentence are meaningless fragments as bullets
BAD_HEAD = re.compile(r"^(还|或者|或|而是|而|但|但是|也|就|所以|因此|如果|因为|"
                      r"比如|比如说|另外|其次|最后|第一|第二|第三|首先|同时|这样)")
BAD_TAIL = re.compile(r"[的了也呢啊吧是]|[的地得]$")


def chunk(text: str, lo: int, hi: int) -> list[str]:
    sents = [s.strip() for s in SENT.findall(text) if s.strip()]
    out, cur = [], ""
    for s in sents:
        if cur and len(cur) + len(s) > hi:
            out.append(cur)
            cur = s
        else:
            cur += s
        if len(cur) >= lo and len(s) > 18:
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    # merge fragments that are too short into the previous one, avoid 7-second pages
    merged: list[str] = []
    for c in out:
        if merged and len(c) < 70:
            merged[-1] += c
        else:
            merged.append(c)
    return merged


def bullets_from(text: str, n: int = 4) -> list[str]:
    """Pick a few sentences that can stand on their own as bullets."""
    cand: list[str] = []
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
    first = re.split(r"[。！？!?；;]", text.strip())[0]
    cut = max((first.rfind(x) for x in "，、,"), default=-1)
    head = first[: cut if cut >= 6 else min(len(first), 22)]
    return [head.strip("，、, ")] + [c for c in cand if c not in head][:2]


def script_mode(source: str, minutes: float, footer: str) -> dict:
    target = int(minutes * 60 * CHARS_PER_SEC)
    lo, hi = 110, 190
    secs = split_sections(source) or [("", source)]
    # page count follows the target length, at least 5 (cover + closing included)
    want = max(5, min(14, round(target / 150)))
    pool: list[tuple[str, str]] = []
    for title, body in secs:
        for c in chunk(body, lo, hi):
            pool.append((title, c))
    # sample evenly, keep the original order
    if len(pool) > want - 2:
        step = len(pool) / (want - 2)
        pool = [pool[int(i * step)] for i in range(want - 2)]
    elif len(pool) < want - 2:  # 太短就把句子摊开
        flat = [c for _, c in pool] or [source[:400]]
        merged = chunk(" ".join(flat), 60, 120)
        pool = [(secs[0][0] if secs else "", c) for c in merged][: want - 2]

    slides: list[dict] = [{"type": "cover",
               "subtitle": f"{footer}\n汇报人：____",
               "notes": f"大家好，今天这节的内容是{footer}。"
                        f"我会用大约{int(minutes)}分钟，把材料里的关键部分过一遍，"
                        f"重点放在大家实际会用到的地方。"}]
    total_secs = len(pool)
    used_titles: dict[str, int] = {}
    for idx, (sec_title, body) in enumerate(pool):
        kicker = f"PART {idx+1:02d}" if sec_title else None
        ttl = sec_title or (re.split(r"[。！？，,]", body)[0][:20])
        if sec_title:
            used_titles[ttl] = used_titles.get(ttl, 0) + 1
            if used_titles[ttl] > 1:  # 同一小节拆成多页，别重复标题
                ttl = f"{sec_title}（续）"
        s = {"type": "bullets", "title": ttl, "bullets": bullets_from(body),
             "notes": body}
        if kicker:
            s["kicker"] = kicker
        slides.append(s)
        # insert an emphasis page in the middle
        if total_secs >= 4 and idx == total_secs // 2:
            key = clip(max(sentences(body), key=len), 32) if sentences(body) else ttl
            slides.append({"type": "statement", "big": f"「{key.rstrip('。')}」",
                           "sub": "这一条最容易在实操里走偏",
                           "notes": f"这里我想停一下。{key.rstrip('。')}。"
                                    f"这一条是材料里最容易被忽略、但最容易出问题的部分，"
                                    f"大家在实操前先把它记住。"})
    # homework page: prefer section titles, more meaningful than repeating bullets
    heads = [re.sub(r"^[\s一二三四五六七八九十\d]+[、.．)）]\s*", "", t)
             for t, _ in secs if t][:3]
    points: list[str] = [clip(h, 20) for h in heads]
    if len(points) < 3:
        for s in slides[1:]:
            if s.get("type") == "bullets":
                points += [b for b in (s.get("bullets") or [])
                           if isinstance(b, str) and b not in points]
            if len(points) >= 3:
                break
    points = points[:3]
    while len(points) < 3:
        points.append("把今天讲的关键动作写进自己的检查清单")
    slides.append({"type": "bullets", "title": "今天的三个作业", "bullets": points,
                   "notes": "最后留三个作业，今天下班前都能做完。"
                            + "；".join(f"第{i+1}，{p}" for i, p in enumerate(points))
                            + "。今天就到这里，谢谢大家。"})
    return {"title": footer, "subtitle": footer, "footer": footer, "slides": slides}


def sentences(t: str) -> list[str]:
    return [s.strip() for s in SENT.findall(t) if s.strip()]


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
    total = int(minutes * 60 * CHARS_PER_SEC)
    pages = max(5, min(14, round(total / 150)))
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
              "或 export SLIDECAST_OLLAMA_MODEL=qwen3:8b", file=sys.stderr)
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
        spec = script_mode(source, minutes, footer)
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
                    spec = script_mode(source, minutes, footer)
                    how = "script(LLM 太短兜底)"
        except Exception as e:  # noqa: BLE001  网络/额度/JSON 坏掉都不该崩
            print(f"  ! LLM 调用失败: {type(e).__name__}: {str(e)[:300]}", file=sys.stderr)
            Path(args.out + ".prompt.md").write_text(prompt, encoding="utf-8")
            if args.mode == "llm":
                print(f"提示词已写到 {args.out}.prompt.md，可以手动喂给模型", file=sys.stderr)
                return 2
            print("  退回规则模式（--mode auto）", file=sys.stderr)
            spec = script_mode(source, minutes, footer)
            how = "script(LLM 失败兜底)"

    validate(spec)
    Path(args.out).write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    chars = sum(len(s.get("notes") or "") for s in spec["slides"])
    print(f"→ {args.out}: {len(spec['slides'])} 页 / 口播 {chars} 字 ≈ {chars/CHARS_PER_SEC/60:.1f} 分钟  [{how}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

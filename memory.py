#!/usr/bin/env python3
"""记忆层设计:Markdown真源+派生索引可重建。
五件:claim-once handoff四段式 / 写入密钥脱敏 / 索引可重建 /
零LLM briefing / kind+tier分层+supersede不硬删。零模型请求。
用法:
  memory.py note <slug> <kind> <tier> <正文...> [--supersedes <旧slug>]
      kind: fact|decision|lesson|todo|handoff-note; tier: 0常驻 1常用 2归档
  memory.py search <词>            # 查派生索引(无索引自动重建)
  memory.py reindex                # 删索引从Markdown重建
  memory.py handoff <id> <from> <to> --done X --failed X --pending X --next X
  memory.py accept <id> <who>      # claim-once,第二次 none_pending
  memory.py briefing               # 零LLM结构化简报
环境变量 MEMORY_DIR 可覆盖目录(测试用)。
"""
import fcntl, json, os, re, sys, time
from pathlib import Path

BASE = Path(os.environ.get("MEMORY_DIR", Path(__file__).resolve().parent))
NOTES = BASE / "memory-notes"
INDEX = BASE / "memory-index.json"
HANDOFFS = BASE / "handoffs.jsonl"
KINDS = ("fact", "decision", "lesson", "todo", "handoff-note")

SECRET_PATTERNS = [
    (r"sk-[A-Za-z0-9_\-]{16,}", "[REDACTED:sk]"),
    (r"ghp_[A-Za-z0-9]{20,}", "[REDACTED:ghp]"),
    (r"github_pat_[A-Za-z0-9_]{20,}", "[REDACTED:ghpat]"),
    (r"AKIA[A-Z0-9]{16}", "[REDACTED:aws]"),
    (r"xox[baprs]-[A-Za-z0-9\-]{10,}", "[REDACTED:slack]"),
    (r"(?i)(bearer\s+)[A-Za-z0-9._\-]{16,}", r"\1[REDACTED]"),
    (r"(?i)((?:api[_-]?key|access[_-]?token|secret|password|passwd|token)\s*[:=]\s*)[^\s\"',}]{8,}", r"\1[REDACTED]"),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----", "[REDACTED:private-key]"),
]

def redact(text):
    n = 0
    for pat, rep in SECRET_PATTERNS:
        text, c = re.subn(pat, rep, text)
        n += c
    return text, n

def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")

def _parse_note(p):
    txt = p.read_text(encoding="utf-8")
    meta = {"slug": p.stem, "kind": "fact", "tier": 1, "status": "active", "supersedes": ""}
    body = txt
    if txt.startswith("---\n"):
        head, _, body = txt[4:].partition("\n---\n")
        for line in head.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        meta["tier"] = int(meta.get("tier", 1))
    meta["body"] = body.strip()
    return meta

def _write_note(meta):
    NOTES.mkdir(parents=True, exist_ok=True)
    head = "\n".join(f"{k}: {meta[k]}" for k in ("slug", "kind", "tier", "status", "supersedes", "updated"))
    (NOTES / f"{meta['slug']}.md").write_text(f"---\n{head}\n---\n{meta['body']}\n", encoding="utf-8")

def reindex():
    NOTES.mkdir(parents=True, exist_ok=True)
    notes = [_parse_note(p) for p in sorted(NOTES.glob("*.md"))]
    INDEX.write_text(json.dumps({"built_at": _now(), "notes": notes}, ensure_ascii=False, indent=1), encoding="utf-8")
    return notes

def _notes():
    if not INDEX.exists():
        return reindex()
    try:
        return json.loads(INDEX.read_text(encoding="utf-8"))["notes"]
    except Exception:
        return reindex()

def _handoffs():
    out = {}
    if HANDOFFS.exists():
        for line in HANDOFFS.read_text(encoding="utf-8").splitlines():
            if line.strip():
                e = json.loads(line)
                out.setdefault(e["id"], {}).update(e)
    return out

def main(argv):
    if not argv:
        print(__doc__); return 2
    cmd, args = argv[0], argv[1:]
    if cmd == "note":
        slug, kind, tier = args[0], args[1], int(args[2])
        if kind not in KINDS or tier not in (0, 1, 2):
            raise SystemExit(f"kind须{KINDS} tier须0|1|2")
        supersedes = ""
        if "--supersedes" in args:
            i = args.index("--supersedes"); supersedes = args[i + 1]; args = args[:i]
        body, n = redact(" ".join(args[3:]))
        _write_note({"slug": slug, "kind": kind, "tier": tier, "status": "active",
                     "supersedes": supersedes, "updated": _now(), "body": body})
        if supersedes:  # 不硬删:旧条目标 superseded 保留可查
            old_p = NOTES / f"{supersedes}.md"
            if not old_p.exists():
                raise SystemExit(f"被取代条目不存在: {supersedes}")
            old = _parse_note(old_p); old["status"] = "superseded"; old["updated"] = _now()
            _write_note(old)
        reindex()
        print(json.dumps({"slug": slug, "kind": kind, "tier": tier, "redacted": n,
                          "supersedes": supersedes}, ensure_ascii=False))
    elif cmd == "search":
        q = args[0].lower()
        hits = [n for n in _notes() if q in (n["slug"] + n["body"]).lower()]
        for n in hits:
            print(json.dumps({k: n[k] for k in ("slug", "kind", "tier", "status")}, ensure_ascii=False),
                  n["body"][:120])
        print(f"命中 {len(hits)} 条")
    elif cmd == "reindex":
        notes = reindex()
        print(json.dumps({"rebuilt": len(notes), "index": str(INDEX)}, ensure_ascii=False))
    elif cmd == "handoff":
        hid, frm, to = args[0], args[1], args[2]
        opts = dict(zip(args[3::2], args[4::2]))
        for k in ("--done", "--failed", "--pending", "--next"):
            if k not in opts:
                raise SystemExit(f"handoff四段式缺 {k} (done/failed/pending/next)")
        if hid in _handoffs():
            raise SystemExit(f"handoff已存在: {hid}")
        e = {"id": hid, "event": "create", "from": frm, "to": to, "status": "pending",
             "done": redact(opts["--done"])[0], "failed": redact(opts["--failed"])[0],
             "pending": redact(opts["--pending"])[0], "next": redact(opts["--next"])[0], "ts": _now()}
        HANDOFFS.parent.mkdir(parents=True, exist_ok=True)
        with HANDOFFS.open("a", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX); f.write(json.dumps(e, ensure_ascii=False) + "\n")
        print(json.dumps(e, ensure_ascii=False))
    elif cmd == "accept":
        hid, who = args[0], args[1]
        HANDOFFS.parent.mkdir(parents=True, exist_ok=True)
        with HANDOFFS.open("a+", encoding="utf-8") as f:  # 锁内重读,claim-once
            fcntl.flock(f, fcntl.LOCK_EX)
            h = _handoffs().get(hid)
            if not h:
                raise SystemExit(f"handoff不存在: {hid}")
            if h["status"] != "pending":
                print(json.dumps({"id": hid, "result": "none_pending",
                                  "claimed_by": h.get("claimed_by")}, ensure_ascii=False)); return 0
            e = {"id": hid, "event": "accept", "status": "claimed", "claimed_by": who, "ts": _now()}
            f.write(json.dumps(e, ensure_ascii=False) + "\n"); f.flush()
            print(json.dumps({**h, **e}, ensure_ascii=False))
    elif cmd == "briefing":  # 零LLM:只拼结构化数据
        notes = _notes(); hs = _handoffs()
        by = {}
        for n in notes:
            by.setdefault(f"{n['kind']}/tier{n['tier']}/{n['status']}", []).append(n["slug"])
        print(json.dumps({
            "notes_total": len(notes), "by_kind_tier_status": by,
            "active_tier0": [n["slug"] for n in notes if n["tier"] == 0 and n["status"] == "active"],
            "handoff_pending": [i for i, h in hs.items() if h["status"] == "pending"],
            "handoff_claimed": [i for i, h in hs.items() if h["status"] == "claimed"],
        }, ensure_ascii=False, indent=1))
    else:
        print(__doc__); return 2
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

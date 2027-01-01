#!/usr/bin/env python3
"""Markdown真源+派生索引可重建。
五件:claim-once handoff四段式 / 写入密钥脱敏 / 索引可重建 /
零LLM briefing / kind+tier分层+supersede不硬删。零模型请求。
分层借鉴三件套(不整装):
 证据与生命周期: note带source证据 / 自动提取进pending候选approve才active /
   retire生命周期 / handoff补ack+outcome闭环
 预算组装: context硬预算组装,tier0钉住,每项带slug@updated引用
 全文检索: FTS5(trigram)扩围notes+ledger+RETRACTIONS,BM25+文件:行号出处
用法:
  memory.py note <slug> <kind> <tier> <正文...> [--supersedes <旧slug>]
      [--source <证据出处>] [--pending]   # pending=候选,approve后才active
      kind: fact|decision|lesson|todo|handoff-note; tier: 0常驻 1常用 2归档
  memory.py approve <slug>          # pending -> active
  memory.py retire <slug>           # active/pending -> retired(不硬删)
  memory.py search <词> [--all]     # 默认只查active,--all含superseded/pending/retired
  memory.py reindex                # 删索引从Markdown重建
  memory.py fts-index              # FTS5派生库重建(notes+ledger+RETRACTIONS)
  memory.py fts-search <词> [--all] # BM25召回带文件:行号,默认排除superseded笔记
  memory.py context <任务...> --budget N  # 硬预算组装引用包(JSON)
  memory.py handoff <id> <from> <to> --done X --failed X --pending X --next X
  memory.py accept <id> <who>      # claim-once,第二次 none_pending
  memory.py ack <id> <who>         # claimed -> acked
  memory.py outcome <id> <who> --result X  # acked/claimed -> done
  memory.py briefing               # 零LLM结构化简报
环境变量 MEMORY_DIR 可覆盖目录(测试用)。
"""
import fcntl, json, math, os, re, sqlite3, sys, time
from pathlib import Path

BASE = Path(os.environ.get("MEMORY_DIR", Path(__file__).resolve().parent))
NOTES = BASE / "memory-notes"
INDEX = BASE / "memory-index.json"
HANDOFFS = BASE / "handoffs.jsonl"
FTS_DB = BASE / "memory-fts.db"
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

def est_tokens(text):
    """保守估算:CJK每字1 token,其余每3字符1 token。预算留余量用。"""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return cjk + math.ceil((len(text) - cjk) / 3)

def _parse_note(p):
    txt = p.read_text(encoding="utf-8")
    meta = {"slug": p.stem, "kind": "fact", "tier": 1, "status": "active",
            "supersedes": "", "source": "", "updated": ""}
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
    head = "\n".join(f"{k}: {meta.get(k, '')}" for k in
                     ("slug", "kind", "tier", "status", "supersedes", "source", "updated"))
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

def _handoff_event(hid, event, expect, **fields):
    HANDOFFS.parent.mkdir(parents=True, exist_ok=True)
    with HANDOFFS.open("a+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        h = _handoffs().get(hid)
        if not h:
            raise SystemExit(f"handoff不存在: {hid}")
        if h["status"] not in expect:
            if event == "accept":  # 兼容旧claim-once回执
                print(json.dumps({"id": hid, "result": "none_pending",
                                  "claimed_by": h.get("claimed_by")}, ensure_ascii=False))
            else:
                print(json.dumps({"id": hid, "result": "bad_status", "status": h["status"],
                                  "expect": list(expect)}, ensure_ascii=False))
            return 0
        e = {"id": hid, "event": event, "ts": _now(), **fields}
        f.write(json.dumps(e, ensure_ascii=False) + "\n"); f.flush()
        print(json.dumps({**h, **e}, ensure_ascii=False))
    return 0

def fts_index():
    """派生库可删重建;真源仍是Markdown/jsonl。"""
    if FTS_DB.exists():
        FTS_DB.unlink()
    c = sqlite3.connect(FTS_DB)
    c.execute("CREATE VIRTUAL TABLE docs USING fts5(file UNINDEXED, line UNINDEXED,"
              " ref UNINDEXED, body, tokenize='trigram')")
    rows = []
    if NOTES.exists():
        for p in sorted(NOTES.glob("*.md")):
            m = _parse_note(p)
            rows.append((f"memory-notes/{p.name}", 1,
                         f"{m['slug']}@{m.get('updated','')} status={m['status']}",
                         f"{m['slug']} {m['body']}"))
    for name in ("ledger.jsonl", "RETRACTIONS.md"):
        p = BASE / name
        if p.exists():
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if line.strip():
                    rows.append((name, i, f"{name}:{i}", redact(line)[0]))
    c.executemany("INSERT INTO docs VALUES(?,?,?,?)", rows)
    c.commit(); c.close()
    try:
        os.chmod(FTS_DB, 0o660)
    except OSError:
        pass
    return len(rows)

def fts_search(q, show_all=False, limit=10):
    if not FTS_DB.exists():
        fts_index()
    c = sqlite3.connect(FTS_DB)
    rows = []
    if len(q) >= 3:  # trigram最短3字
        try:
            rows = c.execute(
                "SELECT file,line,ref,snippet(docs,3,'>>','<<','...',24),bm25(docs) "
                "FROM docs WHERE docs MATCH ? ORDER BY bm25(docs) LIMIT ?",
                ('"' + q.replace('"', "") + '"', limit * 3)).fetchall()
        except sqlite3.OperationalError:
            rows = []
    if not rows:  # 短词/无命中:LIKE兜底
        like = "%" + q.replace("%", "").replace("_", "") + "%"
        rows = [(f, l, r, b[:160], 0.0) for f, l, r, b in c.execute(
            "SELECT file,line,ref,body FROM docs WHERE body LIKE ? LIMIT ?",
            (like, limit * 3)).fetchall()]
    c.close()
    out = []
    for f, l, r, snip, score in rows:
        if not show_all and "status=superseded" in r:
            continue
        out.append({"file": f, "line": l, "ref": r, "score": round(score, 3),
                    "snippet": snip.replace("\n", " ")})
        if len(out) >= limit:
            break
    return out

def build_context(task, budget):
    """预算组装:硬预算组装。tier0钉住优先,其余按相关度/tier/新近选材。"""
    notes = [n for n in _notes() if n["status"] == "active"]
    terms = [t for t in re.split(r"[\s,，。;；/]+", task.lower()) if len(t) >= 2]
    for run in re.findall(r"[\u4e00-\u9fff]{3,}", task):  # 中文连写补二元词
        terms += [run[i:i + 2] for i in range(len(run) - 1)]
    def score(n):
        hay = (n["slug"] + " " + n["body"]).lower()
        return sum(hay.count(t) for t in terms)
    pinned = sorted([n for n in notes if n["tier"] == 0],
                    key=lambda n: n.get("updated", ""), reverse=True)
    rest = sorted([n for n in notes if n["tier"] > 0],
                  key=lambda n: (-score(n), n["tier"], n.get("updated", "")))
    # 新近优先需倒序,上面updated升序仅作同分次序的稳定项
    items, unused, used, truncated = [], [], 0, False
    for n in pinned + rest:
        citation = f"{n['slug']}@{n.get('updated','')}"
        overhead = est_tokens(citation + n.get("source", "")) + 8
        cost = overhead + est_tokens(n["body"])
        if used + cost <= budget:
            items.append({"citation": citation, "slug": n["slug"], "kind": n["kind"],
                          "tier": n["tier"], "source": n.get("source", ""),
                          "score": score(n), "body": n["body"]})
            used += cost
        elif n["tier"] == 0 and budget - used > overhead + 20:
            # 钉住项超预算:截断塞入,硬预算不破
            room = budget - used - overhead
            body = n["body"]
            while body and est_tokens(body) > room:
                body = body[: int(len(body) * 0.9)]
            items.append({"citation": citation, "slug": n["slug"], "kind": n["kind"],
                          "tier": 0, "source": n.get("source", ""), "score": score(n),
                          "body": body + "…[截断]", "truncated": True})
            used += overhead + est_tokens(body)
            truncated = True
        else:
            unused.append(n["slug"])
    return {"task": task, "budget": budget, "tokens_used": used,
            "within_budget": used <= budget, "pinned_truncated": truncated,
            "items": items, "unused": unused}

def main(argv):
    if not argv:
        print(__doc__); return 2
    cmd, args = argv[0], argv[1:]
    if cmd == "note":
        slug, kind, tier = args[0], args[1], int(args[2])
        if kind not in KINDS or tier not in (0, 1, 2):
            raise SystemExit(f"kind须{KINDS} tier须0|1|2")
        opts, rest = {}, []
        i = 3
        while i < len(args):
            if args[i] in ("--supersedes", "--source"):
                opts[args[i]] = args[i + 1]; i += 2
            elif args[i] == "--pending":
                opts["--pending"] = True; i += 1
            else:
                rest.append(args[i]); i += 1
        supersedes = opts.get("--supersedes", "")
        source = redact(opts.get("--source", ""))[0]
        status = "pending" if opts.get("--pending") else "active"
        body, n = redact(" ".join(rest))
        _write_note({"slug": slug, "kind": kind, "tier": tier, "status": status,
                     "supersedes": supersedes, "source": source,
                     "updated": _now(), "body": body})
        if supersedes:  # 不硬删:旧条目标 superseded 保留可查
            old_p = NOTES / f"{supersedes}.md"
            if not old_p.exists():
                raise SystemExit(f"被取代条目不存在: {supersedes}")
            old = _parse_note(old_p); old["status"] = "superseded"; old["updated"] = _now()
            _write_note(old)
        reindex()
        print(json.dumps({"slug": slug, "kind": kind, "tier": tier, "status": status,
                          "source": source, "redacted": n,
                          "supersedes": supersedes}, ensure_ascii=False))
    elif cmd in ("approve", "retire"):
        slug = args[0]
        p = NOTES / f"{slug}.md"
        if not p.exists():
            raise SystemExit(f"条目不存在: {slug}")
        m = _parse_note(p)
        want = "pending" if cmd == "approve" else None
        if want and m["status"] != want:
            print(json.dumps({"slug": slug, "result": "bad_status",
                              "status": m["status"]}, ensure_ascii=False)); return 0
        m["status"] = "active" if cmd == "approve" else "retired"
        m["updated"] = _now()
        _write_note(m); reindex()
        print(json.dumps({"slug": slug, "status": m["status"]}, ensure_ascii=False))
    elif cmd == "search":
        show_all = "--all" in args
        q = [a for a in args if a != "--all"][0].lower()
        hits = [n for n in _notes()
                if (show_all or n["status"] == "active")
                and q in (n["slug"] + n["body"]).lower()]
        for n in hits:
            print(json.dumps({k: n[k] for k in ("slug", "kind", "tier", "status")}, ensure_ascii=False),
                  n["body"][:120])
        print(f"命中 {len(hits)} 条")
    elif cmd == "reindex":
        notes = reindex()
        print(json.dumps({"rebuilt": len(notes), "index": str(INDEX)}, ensure_ascii=False))
    elif cmd == "fts-index":
        print(json.dumps({"indexed": fts_index(), "db": str(FTS_DB)}, ensure_ascii=False))
    elif cmd == "fts-search":
        show_all = "--all" in args
        q = " ".join(a for a in args if a != "--all")
        hits = fts_search(q, show_all)
        for h in hits:
            print(json.dumps(h, ensure_ascii=False))
        print(f"命中 {len(hits)} 条")
    elif cmd == "context":
        if "--budget" not in args:
            raise SystemExit("context须 --budget N")
        i = args.index("--budget")
        budget = int(args[i + 1])
        if budget < 50:
            raise SystemExit("budget至少50")
        task = " ".join(args[:i])
        print(json.dumps(build_context(task, budget), ensure_ascii=False, indent=1))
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
        return _handoff_event(args[0], "accept", ("pending",),
                              status="claimed", claimed_by=args[1])
    elif cmd == "ack":
        return _handoff_event(args[0], "ack", ("claimed",),
                              status="acked", acked_by=args[1])
    elif cmd == "outcome":
        if "--result" not in args:
            raise SystemExit("outcome须 --result X")
        i = args.index("--result")
        return _handoff_event(args[0], "outcome", ("acked", "claimed"),
                              status="done", outcome_by=args[1],
                              result=redact(" ".join(args[i + 1:]))[0])
    elif cmd == "briefing":  # 零LLM:只拼结构化数据
        notes = _notes(); hs = _handoffs()
        by = {}
        for n in notes:
            by.setdefault(f"{n['kind']}/tier{n['tier']}/{n['status']}", []).append(n["slug"])
        print(json.dumps({
            "notes_total": len(notes), "by_kind_tier_status": by,
            "active_tier0": [n["slug"] for n in notes if n["tier"] == 0 and n["status"] == "active"],
            "pending_notes": [n["slug"] for n in notes if n["status"] == "pending"],
            "handoff_pending": [i for i, h in hs.items() if h["status"] == "pending"],
            "handoff_claimed": [i for i, h in hs.items() if h["status"] == "claimed"],
            "handoff_acked": [i for i, h in hs.items() if h["status"] == "acked"],
            "handoff_done": [i for i, h in hs.items() if h["status"] == "done"],
        }, ensure_ascii=False, indent=1))
    else:
        print(__doc__); return 2
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

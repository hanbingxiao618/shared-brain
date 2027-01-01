#!/usr/bin/env python3
"""确定性护栏检查:零 token、只读、不发网络请求。

原则:能用工具卡死的不靠提示词自觉;每条 FAIL 带修法;退出码全过=0,有 FAIL=1。
检查项:pool 示例可解析且无密钥字段 / 记忆笔记无密钥残留 /
工单账本逐行可解析 / 核心文件齐全。
用法: python3 lint.py [--observe]   # observe 只记录不拦截,退出码恒 0
"""
import json, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OBSERVE = "--observe" in sys.argv
results = []
SECRET_RE = re.compile(r"sk-[A-Za-z0-9_\-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----")

def report(status, name, evidence, fix=""):
    results.append(status)
    print(f"{'FAIL(观察,不拦截)' if status == 'FAIL' and OBSERVE else status} {name}: {evidence}")
    if status == "FAIL" and fix:
        print(f"  修: {fix}")

for f in ("memory.py", "tickets.py", "router.py", "token_board.py", "dead_todo_check.py", "pool.example.json", "README.md", "README.en.md", "LICENSE"):
    report("PASS" if (HERE / f).exists() else "FAIL", f"file-{f}",
           "存在" if (HERE / f).exists() else "缺失", fix=f"补齐 {f} 后重跑 lint.py")

try:
    pool = json.loads((HERE / "pool.example.json").read_text(encoding="utf-8"))
    assert isinstance(pool, list) and pool
    bad = [e.get("model") for e in pool if any(k in e for k in ("api_key", "key", "token", "secret"))]
    report("PASS" if not bad else "FAIL", "pool-no-secrets",
           f"登记={len(pool)} 含密钥字段={bad}", fix="pool 配置只登记 provider/model/tier/priority,Key 走环境变量")
    tiers = sorted({e.get("tier") for e in pool if e.get("enabled", True)})
    report("PASS" if tiers == [0, 1, 2] else "FAIL", "pool-tiers",
           f"启用档位={tiers}", fix="fast/balanced/max 三档各至少登记一个启用源")
except Exception as e:
    report("FAIL", "pool-parse", str(e), fix="检查 pool.example.json 是否合法 JSON 数组")

notes_dir = HERE / "memory-notes"
notes = list(notes_dir.glob("*.md")) if notes_dir.exists() else []
leak = [p.name for p in notes if SECRET_RE.search(p.read_text(encoding="utf-8"))]
report("PASS" if not leak else "FAIL", "notes-no-secrets",
       f"笔记={len(notes)}条 疑似密钥残留={leak}", fix="用 memory.py note 重写该笔记(写入自动脱敏)")

tk = HERE / "tickets.jsonl"
try:
    n = sum(1 for l in tk.read_text(encoding="utf-8").splitlines() if l.strip() and json.loads(l)) if tk.exists() else 0
    report("PASS", "tickets-parse", f"工单事件={n}行")
except Exception as e:
    report("FAIL", "tickets-parse", str(e), fix="tickets.jsonl 有坏行,定位删除后重跑 lint.py")

fails = results.count("FAIL")
print(f"汇总: {results.count('PASS')} PASS / {fails} FAIL" + (" (observe模式,不拦截)" if OBSERVE else ""))
sys.exit(0 if OBSERVE else (1 if fails else 0))

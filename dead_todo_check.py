#!/usr/bin/env python3
"""死待办检查：文件层扫描 cron 定义（Markdown frontmatter）。

死待办 = 启用但无调度 kind / at 无法解析。
runonce 唤醒时刻已过仍启用记为过期残留（多为已完成一次性任务的残留定义，
须与调度层对账，调度层不存在不算死待办）。
注意：下次唤醒的权威值以调度层读回为准，本脚本是零 token 文件层预检。
用法: python3 dead_todo_check.py [目录或glob ...]   # 默认扫描 ./crons/**/*.md
退出码: 有死待办=1, 否则 0。
"""
import glob, os, re, sys
from datetime import datetime

now = datetime.now().astimezone()
patterns = sys.argv[1:] or ["crons/**/*.md"]
files = []
for pat in patterns:
    if os.path.isdir(pat):
        files += glob.glob(os.path.join(pat, "**", "*.md"), recursive=True)
    else:
        files += glob.glob(pat, recursive=True)
files = [f for f in files if "_archive" not in f]

seen, dead, disabled, ok, stale = {}, [], [], [], []
for f in sorted(set(files)):
    t = open(f, encoding="utf-8", errors="ignore").read()
    m = re.search(r"^id:\s*(\S+)", t, re.M)
    if not m or m.group(1) in seen:
        continue
    seen[m.group(1)] = f
    enabled = bool(re.search(r"^enabled:\s*true", t, re.M))
    kind = re.search(r"kind:\s*(\w+)", t)
    at = re.search(r"^\s+at:\s*(\S+)", t, re.M)
    if not enabled:
        disabled.append(m.group(1)); continue
    if not kind:
        dead.append((m.group(1), "启用但无调度kind")); continue
    if kind.group(1) == "runonce" and at:
        try:
            when = datetime.fromisoformat(at.group(1)).astimezone()
            if when < now:
                stale.append((m.group(1), f"runonce唤醒{at.group(1)}已过")); continue
        except ValueError:
            dead.append((m.group(1), f"at无法解析:{at.group(1)}")); continue
    ok.append(m.group(1))

print(f"死待办检查 {now:%Y-%m-%d %H:%M %z} 文件层: 定义{len(seen)}个 启用正常{len(ok)} 禁用{len(disabled)} 死待办{len(dead)} 过期残留{len(stale)}")
for i, why in dead:
    print(f"  DEAD {i}: {why}")
for i, why in stale:
    print(f"  STALE {i}: {why}（须与调度层对账，调度层不存在不算死待办）")
sys.exit(1 if dead else 0)

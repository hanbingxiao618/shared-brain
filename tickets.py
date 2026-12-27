#!/usr/bin/env python3
"""工单+预算硬停+审批审计。
事件驱动无心跳:状态由tickets.jsonl事件流推导,每次变更追加一行可审计。
流转:todo待办->doing进行->review待验收->done完成;budget_stop预算硬停;failed失败。
单指派:claim原子加文件锁,已被他人领取拒绝。独立验收:验收人!=执行人。
预算:每工单budget_tokens/budget_cost上限,spend累计;>=80%降档建议,>=100%硬停。
审批:危险动作须项目负责人批准(approve --by owner),未批不得执行(由派活方遵守,本工具只记账不加门禁钩子)。
失败降权:fail计数,同一执行人累计>=3建议降档/换人(stats查看)。
用法:
  tickets.py create <id> <标题> [--assignee X] [--budget-tokens N] [--budget-cost F] [--tier 0|1|2]
  tickets.py claim <id> <执行人>          # todo->doing,单指派防抢
  tickets.py submit <id> <执行人> [证据]  # doing->review
  tickets.py verify <id> <验收人>         # review->done,验收人须!=执行人
  tickets.py reject <id> <验收人> [原因]  # review->doing,记一次失败
  tickets.py fail <id> <执行人> [原因]    # doing->failed,记失败计数
  tickets.py spend <id> <tokens> [cost]   # 累计消耗,超预算自动budget_stop
  tickets.py budget-check <id>            # 输出 allow/downgrade/stop
  tickets.py approve-request <id> <动作>  # 危险动作申请审批
  tickets.py approve <id> <动作> --by owner
  tickets.py list [状态] / show <id> / stats
环境变量 TICKETS_FILE 可覆盖账本路径(测试用)。
"""
import fcntl, json, os, sys, time
from pathlib import Path

BASE = Path(__file__).resolve().parent
FILE = Path(os.environ.get("TICKETS_FILE", BASE / "tickets.jsonl"))
DANGER = ("付费", "充值", "绑卡", "删除", "发布", "投标", "对外发送", "改配置", "重启服务", "下单")

def _load():
    tickets, approvals = {}, {}
    if FILE.exists():
        for line in FILE.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            if e["event"] == "approval":
                approvals[(e["id"], e["action"])] = e
                continue
            t = tickets.setdefault(e["id"], {"id": e["id"], "status": "todo", "assignee": None,
                "budget_tokens": None, "budget_cost": None, "spent_tokens": 0, "spent_cost": 0.0,
                "tier": 1, "fails": 0, "title": ""})
            t.update({k: v for k, v in e.items() if k not in ("event", "ts", "tokens", "cost")})
            if e["event"] == "spend":
                t["spent_tokens"] += e.get("tokens", 0)
                t["spent_cost"] = round(t["spent_cost"] + e.get("cost", 0.0), 6)
            if e["event"] in ("reject", "fail"):
                t["fails"] += 1
    return tickets, approvals

def _append(e):
    e["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    FILE.parent.mkdir(parents=True, exist_ok=True)
    with FILE.open("a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps(e, ensure_ascii=False) + "\n")
    print(json.dumps(e, ensure_ascii=False))
    return e

def _get(tickets, tid):
    if tid not in tickets:
        raise SystemExit(f"工单不存在: {tid}")
    return tickets[tid]

def _budget_state(t):
    ratios = []
    if t["budget_tokens"]:
        ratios.append(t["spent_tokens"] / t["budget_tokens"])
    if t["budget_cost"]:
        ratios.append(t["spent_cost"] / t["budget_cost"])
    r = max(ratios) if ratios else 0
    return ("stop" if r >= 1 else "downgrade" if r >= 0.8 else "allow"), round(r, 3)

def main(argv):
    if not argv:
        print(__doc__); return 2
    cmd, args = argv[0], argv[1:]
    tickets, approvals = _load()
    if cmd == "create":
        tid, title = args[0], args[1]
        if tid in tickets:
            raise SystemExit(f"工单已存在: {tid}")
        opts = dict(zip(args[2::2], args[3::2]))
        _append({"id": tid, "event": "create", "title": title, "status": "todo",
                 "assignee": opts.get("--assignee"),
                 "budget_tokens": int(opts["--budget-tokens"]) if "--budget-tokens" in opts else None,
                 "budget_cost": float(opts["--budget-cost"]) if "--budget-cost" in opts else None,
                 "tier": int(opts.get("--tier", 1))})
    elif cmd == "claim":
        tid, who = args[0], args[1]
        # 锁内重读防抢:同一时刻只有一个claim能过
        FILE.parent.mkdir(parents=True, exist_ok=True)
        with FILE.open("a+", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            tickets, _ = _load()
            t = _get(tickets, tid)
            if t["status"] != "todo":
                raise SystemExit(f"不能领取: 状态={t['status']} 执行人={t['assignee']}")
            if t["assignee"] and t["assignee"] != who:
                raise SystemExit(f"已指派给 {t['assignee']},单指派防抢,拒绝 {who}")
            e = {"id": tid, "event": "claim", "status": "doing", "assignee": who,
                 "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
            f.write(json.dumps(e, ensure_ascii=False) + "\n"); f.flush()
            print(json.dumps(e, ensure_ascii=False))
    elif cmd == "submit":
        t = _get(tickets, args[0])
        if t["status"] != "doing" or t["assignee"] != args[1]:
            raise SystemExit(f"不能提交: 状态={t['status']} 执行人={t['assignee']}")
        _append({"id": args[0], "event": "submit", "status": "review",
                 "evidence": args[2] if len(args) > 2 else ""})
    elif cmd == "verify":
        t = _get(tickets, args[0])
        if t["status"] != "review":
            raise SystemExit(f"不能验收: 状态={t['status']}")
        if args[1] == t["assignee"]:
            raise SystemExit("独立验收:验收人不能是执行人本人")
        _append({"id": args[0], "event": "verify", "status": "done", "verifier": args[1]})
    elif cmd == "reject":
        t = _get(tickets, args[0])
        if t["status"] != "review" or args[1] == t["assignee"]:
            raise SystemExit("不能打回:须待验收状态且验收人!=执行人")
        _append({"id": args[0], "event": "reject", "status": "doing", "verifier": args[1],
                 "reason": args[2] if len(args) > 2 else ""})
    elif cmd == "fail":
        t = _get(tickets, args[0])
        if t["status"] not in ("doing", "review"):
            raise SystemExit(f"不能标记失败: 状态={t['status']}")
        _append({"id": args[0], "event": "fail", "status": "failed",
                 "reason": args[2] if len(args) > 2 else ""})
    elif cmd == "spend":
        t = _get(tickets, args[0])
        tokens = int(args[1]); cost = float(args[2]) if len(args) > 2 else 0.0
        _append({"id": args[0], "event": "spend", "tokens": tokens, "cost": cost})
        t["spent_tokens"] += tokens; t["spent_cost"] += cost
        state, ratio = _budget_state(t)
        print(json.dumps({"budget": state, "used_ratio": ratio,
                          "spent_tokens": t["spent_tokens"], "spent_cost": round(t["spent_cost"], 6)},
                         ensure_ascii=False))
        if state == "stop" and t["status"] in ("todo", "doing", "review"):
            _append({"id": args[0], "event": "budget_stop", "status": "budget_stop",
                     "reason": f"预算硬停 used_ratio={ratio}"})
    elif cmd == "budget-check":
        t = _get(tickets, args[0])
        state, ratio = _budget_state(t)
        print(json.dumps({"id": args[0], "budget": state, "used_ratio": ratio,
                          "suggest_tier": max(0, t["tier"] - 1) if state == "downgrade" else t["tier"]},
                         ensure_ascii=False))
    elif cmd == "approve-request":
        action = args[1]
        danger = any(k in action for k in DANGER)
        _append({"id": args[0], "event": "approval", "action": action,
                 "approval_status": "pending" if danger else "not_required", "danger": danger})
    elif cmd == "approve":
        by = args[args.index("--by") + 1] if "--by" in args else ""
        if by != "owner":
            raise SystemExit("危险动作审批须负责人批准: approve <id> <动作> --by owner")
        _append({"id": args[0], "event": "approval", "action": args[1],
                 "approval_status": "approved", "approved_by": by})
    elif cmd == "list":
        for t in tickets.values():
            if not args or t["status"] == args[0]:
                print(json.dumps(t, ensure_ascii=False))
    elif cmd == "show":
        t = _get(tickets, args[0])
        print(json.dumps({**t, "budget_state": _budget_state(t)[0],
                          "approvals": [v for (i, _), v in approvals.items() if i == args[0]]},
                         ensure_ascii=False))
    elif cmd == "stats":
        by_status, fails_by = {}, {}
        for t in tickets.values():
            by_status[t["status"]] = by_status.get(t["status"], 0) + 1
            if t["assignee"] and t["fails"]:
                fails_by[t["assignee"]] = fails_by.get(t["assignee"], 0) + t["fails"]
        print(json.dumps({"工单数": len(tickets), "按状态": by_status, "失败计数": fails_by,
                          "降权建议": [w for w, n in fails_by.items() if n >= 3]},
                         ensure_ascii=False))
    else:
        print(__doc__); return 2
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

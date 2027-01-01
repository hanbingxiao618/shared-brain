#!/usr/bin/env python3
"""Token 看板聚合（零依赖）。

口径：
- 主会话 / 子智能体 / 未知 分开列（depth>=1 或有 parent_id 判子智能体）。
- 日 / 周（自然周一至周日）/ 月（自然月）三档，Asia/Shanghai 分桶。
- 缓存命中是 prompt 的子集，不与 prompt 相加；另列非缓存输入 = prompt - cached。
- 跨零点分账：行带 start_ts/end_ts 且跨本地零点时，按时长比例把 token 拆到两天。
- 去重：同 request_id/id 只计一次。
只读聚合 usage.log(JSONL)，零模型调用。
"""
import argparse, json, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
FIELDS = ("prompt", "cached", "uncached", "completion", "total", "requests")


def parse_ts(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, timezone.utc).astimezone(TZ)
    s = str(v).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        try:
            dt = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def role_of(r):
    if r.get("is_subagent") or r.get("parent_id") or r.get("parentId"):
        return "subagent"
    d = r.get("depth")
    if isinstance(d, (int, float)) and d >= 1:
        return "subagent"
    role = str(r.get("role") or r.get("agent_type") or r.get("session_role") or "").lower()
    if role in ("subagent", "sub", "worker", "child"):
        return "subagent"
    if role in ("main", "primary", "root", "parent") or d == 0:
        return "main"
    return "unknown"


def usage_of(r):
    u = r.get("usage") or {}
    prompt = int(u.get("prompt_tokens") or r.get("prompt_tokens") or 0)
    completion = int(u.get("completion_tokens") or r.get("completion_tokens") or 0)
    cached = int(u.get("prompt_tokens_details.cached_tokens")
                 or (u.get("prompt_tokens_details") or {}).get("cached_tokens")
                 or r.get("cacheHitTokens") or r.get("cached_tokens") or 0)
    cached = min(cached, prompt)
    total = int(u.get("total_tokens") or r.get("total_tokens") or (prompt + completion))
    return {"prompt": prompt, "cached": cached, "uncached": prompt - cached,
            "completion": completion, "total": total, "requests": 1}


def split_cross_midnight(start, end, usage):
    """返回 [(date, usage_dict)]；无 start/end 或不跨零点则整笔归 end/ts 当天。"""
    if not start or not end or end <= start or start.date() == end.date():
        d = (end or start).date()
        return [(d, usage)]
    total_s = (end - start).total_seconds()
    parts, cur = [], start
    while cur.date() < end.date():
        nxt = datetime.combine(cur.date() + timedelta(days=1), datetime.min.time(), TZ)
        frac = (nxt - cur).total_seconds() / total_s
        parts.append((cur.date(), frac))
        cur = nxt
    parts.append((end.date(), (end - cur).total_seconds() / total_s))
    out, used = [], {k: 0 for k in FIELDS}
    for i, (d, frac) in enumerate(parts):
        if i == len(parts) - 1:
            seg = {k: usage[k] - used[k] for k in FIELDS}
        else:
            seg = {k: int(round(usage[k] * frac)) for k in FIELDS}
            seg["requests"] = 0  # 请求数归结束日，避免重复计数
            for k in FIELDS:
                used[k] += seg[k]
        out.append((d, seg))
    return out


def empty():
    return {k: 0 for k in FIELDS}


def add(dst, seg):
    for k in FIELDS:
        dst[k] += seg[k]


def finish(b):
    b = dict(b)
    b["cacheHitRate"] = round(b["cached"] / b["prompt"] * 100, 1) if b["prompt"] else None
    return b


def aggregate(rows, now=None):
    now = now or datetime.now(TZ)
    today = now.date()
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)
    periods = {"day": (today, today), "week": (week_start, today), "month": (month_start, today)}
    buckets = {p: {r: empty() for r in ("main", "subagent", "unknown", "all")} for p in periods}
    seen, dup, bad = set(), 0, 0
    for r in rows:
        rid = r.get("request_id") or r.get("req_id") or r.get("id")
        if rid:
            if rid in seen:
                dup += 1
                continue
            seen.add(rid)
        end = parse_ts(r.get("end_ts") or r.get("ts") or r.get("timestamp"))
        start = parse_ts(r.get("start_ts"))
        if end is None and start is None:
            bad += 1
            continue
        role, usage = role_of(r), usage_of(r)
        for d, seg in split_cross_midnight(start, end, usage):
            for p, (lo, hi) in periods.items():
                if lo <= d <= hi:
                    add(buckets[p][role], seg)
                    add(buckets[p]["all"], seg)
    return {"now": now.isoformat(), "tz": "Asia/Shanghai", "deduped": dup, "badRows": bad,
            "caliber": "cached 是 prompt 子集不相加；uncached=prompt-cached；跨零点按时长比例分账；请求数归结束日",
            "periods": {p: {r: finish(b) for r, b in roles.items()} for p, roles in buckets.items()}}


def selftest():
    rows = [
        # 主会话今日
        {"id": "a", "ts": "2027-01-01T10:00:00+08:00", "depth": 0,
         "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100,
                   "prompt_tokens_details.cached_tokens": 800}},
        # 子智能体今日
        {"id": "b", "ts": "2027-01-01T11:00:00+08:00", "depth": 1,
         "usage": {"prompt_tokens": 500, "completion_tokens": 50, "total_tokens": 550,
                   "prompt_tokens_details.cached_tokens": 100}},
        # 重复 id 应去重
        {"id": "b", "ts": "2027-01-01T11:00:00+08:00", "depth": 1,
         "usage": {"prompt_tokens": 500, "completion_tokens": 50, "total_tokens": 550}},
        # 跨零点：12-31 23:30 -> 01-01 00:30，一半归昨日一半归今日
        {"id": "c", "start_ts": "2026-12-31T23:30:00+08:00", "end_ts": "2027-01-01T00:30:00+08:00",
         "role": "main", "usage": {"prompt_tokens": 200, "completion_tokens": 20, "total_tokens": 220}},
        # UTC 时间戳换算上海日期：2026-12-31T16:30Z = 2027-01-01 00:30 上海
        {"id": "d", "ts": "2026-12-31T16:30:00Z", "role": "subagent",
         "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}},
    ]
    now = datetime(2027, 1, 1, 15, 0, tzinfo=TZ)
    out = aggregate(rows, now)
    day = out["periods"]["day"]
    assert out["deduped"] == 1, out
    assert day["main"]["prompt"] == 1100 and day["main"]["cached"] == 800, day
    assert day["main"]["uncached"] == 300 and day["main"]["cacheHitRate"] == 72.7, day
    assert day["subagent"]["prompt"] == 600, day
    assert day["all"]["total"] == 1100 + 550 + 110 + 110, day
    # 月档含今日全部；跨零点昨日那半不进 1 月
    assert out["periods"]["month"]["all"]["prompt"] == day["all"]["prompt"], out
    print(json.dumps(out, ensure_ascii=False, indent=1))
    print("SELFTEST_PASS main/subagent split, dedup=1, cross-midnight half, cache caliber, tz bucket")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", help="usage.log JSONL 路径")
    ap.add_argument("--now", help="ISO 时间，默认现在")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.log:
        ap.error("--log 必填（或 --selftest）")
    rows = []
    for line in Path(a.log).read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            rows.append(json.loads(line))
        except Exception:
            pass
    print(json.dumps(aggregate(rows, parse_ts(a.now) if a.now else None), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

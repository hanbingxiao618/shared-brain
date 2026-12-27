#!/usr/bin/env python3
import hashlib, hmac, html, json, os, secrets, threading, time, urllib.request, urllib.error
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HOST = os.environ.get("WORKBENCH_HOST", "127.0.0.1")
HOSTS = [h.strip() for h in os.environ.get("WORKBENCH_HOSTS", HOST).split(",") if h.strip()]
PORT = int(os.environ.get("WORKBENCH_PORT", "8090"))
PASSWORD = os.environ.get("WORKBENCH_PASSWORD", "")
SETUP = os.environ.get("WORKBENCH_SETUP", "") == "1"
ENV_FILE = Path(os.environ.get("WORKBENCH_ENV_FILE", "/opt/ai-workbench/workbench.env"))
DATA_DIR = Path(os.environ.get("WORKBENCH_DATA_DIR", Path(__file__).parent / "data"))
BRIDGE = os.environ.get("ANT_AUTO_URL", "http://127.0.0.1:7707/v1/chat/completions")
MODEL = os.environ.get("ANT_AUTO_MODEL", "auto-fast")
DATA_DIR.mkdir(parents=True, exist_ok=True)
TASKS = DATA_DIR / "tasks.jsonl"
CHATS = DATA_DIR / "chats.jsonl"
QUEUE_FILE = DATA_DIR / "queue.json"
EMP_FILE = DATA_DIR / "employees.json"
WORKER_TOKEN_FILE = DATA_DIR / "worker.token"
BRIDGE_LOG_DIR = Path(os.environ.get("BRIDGE_LOG_DIR", "/opt/ai-workbench/bridge-logs"))
_insights_cache = {"at": 0, "data": None}
LOCK = threading.Lock()
EMPLOYEES = {
    "worker_a": {"name": "员工A", "role": "本地主力 · 办公与代码"},
    "worker_b": {"name": "员工B", "role": "本地员工 · ACP"},
    "manager": {"name": "总经理AI", "role": "总经理 · 云服务器免费池"},
    "supervisor": {"name": "主管AI", "role": "主管 · 本地调度台"},
}

def worker_token():
    t = os.environ.get("WORKBENCH_WORKER_TOKEN", "")
    if t:
        return t
    if WORKER_TOKEN_FILE.exists():
        return WORKER_TOKEN_FILE.read_text(encoding="utf-8").strip()
    t = secrets.token_urlsafe(32)
    WORKER_TOKEN_FILE.write_text(t, encoding="utf-8")
    os.chmod(WORKER_TOKEN_FILE, 0o600)
    return t

def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default

def save_json(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)

def load_queue():
    q = load_json(QUEUE_FILE, None)
    if q is None:
        q = []
        for row in read_jsonl(TASKS):
            row.setdefault("assignee", "manager")
            row.setdefault("result", "")
            q.append(row)
        save_json(QUEUE_FILE, q)
    return q

def run_manager(task_id):
    with LOCK:
        q = load_queue()
        task = next((t for t in q if t["id"] == task_id), None)
        if not task:
            return
        task["status"] = "doing"; save_json(QUEUE_FILE, q)
        prompt = task["title"] + ("\n" + task["note"] if task.get("note") else "")
    try:
        payload = {"model": MODEL, "messages": [
            {"role": "system", "content": "你是云服务器 AI 公司工作台里的总经理AI，总经理角色，服务老板老板。说话简洁、认真、先结论后依据；不能假装已执行服务器操作。"},
            {"role": "user", "content": prompt}], "max_tokens": 800, "temperature": 0.4}
        req = urllib.request.Request(BRIDGE, data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer local"})
        with urllib.request.urlopen(req, timeout=120) as r:
            out = json.loads(r.read().decode())
        result = out["choices"][0]["message"]["content"]; status = "done"
    except Exception as e:
        result = f"执行失败：{type(e).__name__}: {e}"; status = "failed"
    with LOCK:
        q = load_queue()
        for t in q:
            if t["id"] == task_id:
                t["status"] = status; t["result"] = result[:8000]
                t["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        save_json(QUEUE_FILE, q)


def _tail_jsonl(path, max_bytes=2_000_000):
    rows = []
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes); f.readline()
            for raw in f:
                try: rows.append(json.loads(raw.decode("utf-8", "ignore")))
                except Exception: pass
    except Exception:
        pass
    return rows

def insights():
    now = time.time()
    if _insights_cache["data"] and now - _insights_cache["at"] < 60:
        return _insights_cache["data"]
    today = datetime.now().date()
    since7 = (today - timedelta(days=6)).isoformat()
    usage = [r for r in _tail_jsonl(BRIDGE_LOG_DIR / "usage.log") if str(r.get("ts",""))[:10] >= since7]
    route = [r for r in _tail_jsonl(BRIDGE_LOG_DIR / "route.log") if str(r.get("ts",""))[:10] >= since7]
    def agg(rows_u, rows_r):
        vendors, models = {}, {}
        tot = {"requests": len(rows_r), "ok": sum(1 for r in rows_r if r.get("status") == 200),
               "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "cached_tokens": 0}
        for r in rows_u:
            u = r.get("usage") or {}
            pt = u.get("prompt_tokens") or 0; ct = u.get("completion_tokens") or 0
            cached = u.get("prompt_tokens_details.cached_tokens") or r.get("cacheHitTokens") or 0
            tot["prompt_tokens"] += pt; tot["completion_tokens"] += ct
            tot["total_tokens"] += u.get("total_tokens") or (pt + ct); tot["cached_tokens"] += cached
            for bucket, key in ((vendors, r.get("vendor") or "?"), (models, r.get("chosen") or "?")):
                b = bucket.setdefault(key, {"name": key, "attempts": 0, "ok": 0, "total_tokens": 0, "cached_tokens": 0, "prompt_tokens": 0})
                b["attempts"] += 1; b["ok"] += 1 if r.get("status") == 200 else 0
                b["total_tokens"] += u.get("total_tokens") or (pt + ct); b["cached_tokens"] += cached; b["prompt_tokens"] += pt
        tot["cache_hit_rate"] = round(tot["cached_tokens"] / tot["prompt_tokens"] * 100, 1) if tot["prompt_tokens"] else None
        for bucket in (vendors, models):
            for b in bucket.values():
                b["cache_hit_rate"] = round(b["cached_tokens"] / b["prompt_tokens"] * 100, 1) if b["prompt_tokens"] else None
        return {"summary": tot,
                "vendors": sorted(vendors.values(), key=lambda x: -x["total_tokens"]),
                "models": sorted(models.values(), key=lambda x: -x["total_tokens"])[:12]}
    def is_today(r): return str(r.get("ts",""))[:10] == today.isoformat()
    events = []
    for r in route:
        kind = None
        if r.get("status") in (429, 402, 401, 404, 502): kind = f"上游 {r['status']}"
        elif (r.get("failovers") or 0) > 0: kind = "路由切换/故障转移"
        elif r.get("quotaExhausted"): kind = "额度耗尽标记"
        elif r.get("vendorCooldown"): kind = "商家冷却"
        elif (r.get("penalty") or 0) > 0: kind = "429 降权惩罚"
        if kind:
            events.append({"ts": r.get("ts"), "kind": kind, "vendor": r.get("vendor"),
                           "model": r.get("chosen"), "status": r.get("status"),
                           "failovers": r.get("failovers"), "source": "route.log"})
    events.sort(key=lambda x: x["ts"] or "", reverse=True)
    data = {"today": agg([r for r in usage if is_today(r)], [r for r in route if is_today(r)]),
            "week": agg(usage, route), "events": events[:60],
            "sources": ["usage.log", "route.log"],
            "notes": "日志无 finish_reason 字段，截断(length)与续写事件无法从现有日志统计，未编造；请求数以 route.log 行计，token 以 usage.log 计。只读聚合，零模型调用。"}
    _insights_cache.update(at=now, data=data)
    return data

def fleet():
    emp = load_json(EMP_FILE, {}); now = int(time.time())
    today = time.strftime("%Y-%m-%d")
    with LOCK: q = load_queue()
    out = []
    for key, meta in EMPLOYEES.items():
        st = emp.get(key, {})
        mine = [t for t in q if t.get("assignee") == key]
        todays = [t for t in mine if str(t.get("created_at",""))[:10] == today]
        done = sum(1 for t in todays if t.get("status") == "done")
        failed = sum(1 for t in todays if t.get("status") == "failed")
        current = next((t.get("title") for t in mine if t.get("status") == "doing"), None)
        last = int(st.get("last_seen", 0) or 0)
        out.append({"id": key, "name": meta["name"], "role": meta["role"],
                    "online": True if key == "manager" else (now - last < 30),
                    "detail": st.get("detail", ""),
                    "last_seen": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(last)) if last else None,
                    "current_task": current, "today_dispatched": len(todays),
                    "today_done": done, "today_failed": failed,
                    "success_rate": round(done / (done + failed) * 100) if (done + failed) else None,
                    "queued": sum(1 for t in mine if t.get("status") == "queued")})
    return out

def token(exp):
    msg = str(exp).encode()
    sig = hmac.new(PASSWORD.encode(), msg, hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"

def authed(handler):
    if not PASSWORD:
        return False
    c = SimpleCookie(handler.headers.get("Cookie", ""))
    if "wb_session" not in c:
        return False
    try:
        exp_s, sig = c["wb_session"].value.rsplit(".", 1)
        exp = int(exp_s)
        good = hmac.new(PASSWORD.encode(), exp_s.encode(), hashlib.sha256).hexdigest()
        return exp > int(time.time()) and hmac.compare_digest(sig, good)
    except Exception:
        return False

def read_jsonl(path, limit=100):
    if not path.exists():
        return []
    rows=[]
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines()[-limit:]:
        try: rows.append(json.loads(line))
        except Exception: pass
    return rows

def append_jsonl(path, row):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False)+"\n")

def health(url):
    t=time.time()
    try:
        req=urllib.request.Request(url, headers={"User-Agent":"ai-workbench/1.0"})
        with urllib.request.urlopen(req, timeout=3) as r:
            body=r.read(32768).decode("utf-8","ignore")
            return {"ok":200 <= r.status < 400,"status":r.status,"ms":round((time.time()-t)*1000),"body":body}
    except Exception as e:
        return {"ok":False,"status":0,"ms":round((time.time()-t)*1000),"error":type(e).__name__}

def server_status():
    mem={}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            k,v=line.split(":",1); mem[k]=int(v.strip().split()[0])//1024
    except Exception: pass
    try: up=int(float(Path("/proc/uptime").read_text().split()[0]))
    except Exception: up=0
    bridge=health("http://127.0.0.1:7707/health")
    pool={}
    if bridge.get("body"):
        try:
            d=json.loads(bridge["body"]); pool={"models":d.get("canonicalModels"),"sources":d.get("totalSources"),"vendors":d.get("vendors",[])}
        except Exception: pass
    bridge.pop("body",None)
    status_page=health("http://127.0.0.1:8080/"); status_page.pop("body",None)
    paid=health("http://127.0.0.1:7711/health"); paid.pop("body",None)
    return {
        "uptime_seconds":up,
        "memory_mb":{"total":mem.get("MemTotal"),"available":mem.get("MemAvailable")},
        "services":{
            "auto-router 云桥 7707":bridge,
            "状态页 8080":status_page,
            "paid-router 7711":paid,
        },
        "pool":pool,
        "tasks":len(read_jsonl(TASKS,10000)),
        "time":time.strftime("%Y-%m-%d %H:%M:%S"),
    }

PAGE = r'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI 公司工作台</title><style>
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f6efe3;color:#2f2416}
.wrap{max-width:960px;margin:auto;padding:14px 14px 96px}
header{position:sticky;top:0;z-index:10;display:flex;justify-content:space-between;align-items:center;gap:12px;background:rgba(246,239,227,.96);padding:10px 2px;border-bottom:1px solid #e3d3b8}
header b{font-size:19px}.logout{border:1px solid #c9a86a;background:#fffaf0;border-radius:999px;padding:8px 14px;font-size:14px}
.hero{background:linear-gradient(135deg,#ffcf6b,#ffb52e);border-radius:16px;padding:13px 15px;margin:10px 0;box-shadow:0 6px 18px rgba(138,90,22,.18)}
.hero h1{margin:0 0 4px;font-size:21px}.hero p{margin:0;line-height:1.6;color:#5c4318}
nav{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:14px 0}
nav button{border:1.5px solid #d8bd8a;background:#fffaf0;border-radius:13px;padding:9px 4px;font-size:14px;font-weight:700;color:#4a3512;min-height:46px}
nav button.active{background:#ffb52e;border-color:#8a5a16;box-shadow:0 3px 0 #8a5a16}
nav button:active,.person:active,.btn:active{transform:translateY(1px)}
.panel{display:none;background:#fffdf7;border:1px solid #e3d3b8;border-radius:16px;padding:13px;margin:10px 0}
.panel.active{display:block}.panel h2{margin:2px 0 10px;font-size:17px}
.people{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.person{text-align:center;border:1px solid #e3d3b8;background:#fff8ea;border-radius:14px;padding:10px 6px;font-size:13px;color:#2f2416;width:100%}
.person .ava{font-size:23px;display:block;margin-bottom:4px}.person b{display:block;font-size:13.5px;margin-bottom:2px;line-height:1.35}
.person span{color:#7a6238;font-size:11.5px;line-height:1.4}.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#22a35a;margin-right:5px}
.btn{background:#ffb52e;border:2px solid #8a5a16;border-radius:14px;padding:13px 18px;font-size:16px;font-weight:700;color:#3b2a12;width:100%}
.btn.secondary{background:#fffaf0;border-color:#d8bd8a}
input,textarea{width:100%;padding:13px;border:1px solid #d8bd8a;border-radius:12px;font-size:16px;background:white;margin:6px 0 10px;font-family:inherit}
.chat{max-height:420px;overflow:auto;margin:10px 0}.msg{padding:10px 12px;border-radius:14px;margin:8px 0;white-space:pre-wrap;line-height:1.6;background:#fff3d6}
.msg.me{background:#ffe0a3;text-align:right}.msg.ai{background:#f1ead9}
.small{font-size:14px;color:#7a6238;line-height:1.6}
.stats{display:grid;grid-template-columns:repeat(2,1fr);gap:10px}
.stat{background:#fff8ea;border:1px solid #e3d3b8;border-radius:14px;padding:13px}.stat b{display:block;font-size:20px;margin-top:4px}.stat span{font-size:13px;color:#7a6238}
.row{display:flex;justify-content:space-between;gap:10px;padding:11px 2px;border-bottom:1px solid #eee0c4;font-size:15px}
.task{background:#fff8ea;border:1px solid #e3d3b8;border-radius:14px;padding:12px;margin:9px 0}
@media(min-width:700px){nav{grid-template-columns:repeat(8,1fr)}.people{grid-template-columns:repeat(5,1fr)}.stats{grid-template-columns:repeat(4,1fr)}}
</style></head><body><div class="wrap">
<header><b>🏢 AI 公司工作台</b><button class="logout" onclick="logout()">退出</button></header>
<div class="hero"><h1>总部 · Lv.1</h1><p id="summary">正在读取服务器状态…</p></div>
<nav id="nav">
<button data-t="hq" class="active" onclick="show('hq')">🏢<br>总部</button>
<button data-t="tasks" onclick="show('tasks')">📋<br>任务</button>
<button data-t="lab" onclick="show('lab')">🔬<br>实验室</button>
<button data-t="server" onclick="show('server')">🖥<br>服务器</button>
<button data-t="files" onclick="show('files')">📁<br>文件</button>
<button data-t="ops" onclick="show('ops')">🛠<br>运维</button>
<button data-t="fleet" onclick="show('fleet')">🚢<br>编队</button>
<button data-t="insights" onclick="show('insights')">📊<br>洞察</button>
</nav>

<section id="hq" class="panel active"><h2>总部办公室</h2>
<div class="people">
<button class="person" onclick="focusChat()"><span class="ava">👔</span><b>老板<br>老板</b><span><i class="dot"></i>点这里下达任务</span></button>
<button class="person" onclick="focusChat()"><span class="ava">🍒</span><b>总经理<br>总经理AI</b><span><i class="dot"></i>在线 · 点这里聊天</span></button>
<button class="person" onclick="dispatchTo('worker_a')"><span class="ava">💻</span><b>员工A</b><span id="emp-worker_a">状态读取中…</span></button>
<button class="person" onclick="dispatchTo('worker_b')"><span class="ava">🫘</span><b>员工B</b><span id="emp-worker_b">状态读取中…</span></button>
<button class="person" onclick="dispatchTo('supervisor')"><span class="ava">🧭</span><b>主管 · 主管AI</b><span id="emp-supervisor">状态读取中…</span></button>
</div>
<h3>和总经理交流</h3>
<p class="small">这里调用云服务器 auto-router 免费池，是工作台里的总经理AI，不是主聊天助手本人；重要决定仍回主聊天确认。</p>
<div id="chat" class="chat"></div>
<textarea id="msg" rows="3" placeholder="老板，请下达任务或直接聊天"></textarea>
<button class="btn" onclick="sendChat()">发送</button>
<p id="chatState" class="small"></p></section>

<section id="tasks" class="panel"><h2>📋 任务中心</h2>
<select id="taskAssignee" style="width:100%;padding:13px;border:1px solid #d8bd8a;border-radius:12px;font-size:16px;background:white;margin:6px 0 10px">
<option value="worker_a">派给 员工A（本地）</option>
<option value="worker_b">派给员工B（本地）</option>
<option value="supervisor">派给 主管AI 主管（本地）</option>
<option value="manager">派给总经理AI（云服务器，立刻答）</option></select>
<input id="taskTitle" placeholder="新任务标题">
<textarea id="taskNote" rows="2" placeholder="备注（可选）"></textarea>
<button class="btn" onclick="addTask()">新增任务</button>
<div id="taskList"><p class="small">读取中…</p></div></section>

<section id="lab" class="panel"><h2>🔬 实验室</h2>
<p class="small">当前展示免费模型池规模，不自动跑实验、不烧付费额度。</p>
<div id="labState" class="stats"></div>
<p style="margin-top:12px"><button class="btn secondary" onclick="loadStatus()">刷新</button></p></section>

<section id="server" class="panel"><h2>🖥 服务器</h2>
<div id="serverState" class="stats"></div>
<p style="margin-top:12px"><button class="btn secondary" onclick="loadStatus()">刷新状态</button></p></section>

<section id="files" class="panel"><h2>📁 文件</h2>
<p class="small">只读清单，不提供下载、删除或任意路径访问。</p>
<div id="fileState"><p class="small">读取中…</p></div>
<p style="margin-top:12px"><button class="btn secondary" onclick="loadFiles()">刷新</button></p></section>

<section id="ops" class="panel"><h2>🛠 运维</h2>
<p class="small">工作台只在 Tailscale 组网内访问，未开放公网；不提供任意命令执行。</p>
<div id="opsState" class="stats"></div>
<p style="margin-top:12px"><button class="btn secondary" onclick="loadStatus()">刷新</button></p>
<h3>本地接单员令牌</h3><p class="small">填进本地电脑 worker 配置里，不要发到聊天或公开处。</p>
<button class="btn secondary" onclick="showToken()">显示并复制令牌</button>
<p id="workerToken" class="small" style="word-break:break-all"></p></section>

<section id="fleet" class="panel"><h2>🚢 编队视图</h2>
<p class="small">每名员工一张卡：在线状态、最近心跳、当前任务、今日派单/完成/成功率。数据来自任务队列与心跳记录。</p>
<div id="fleetState"><p class="small">读取中…</p></div>
<p style="margin-top:12px"><button class="btn secondary" onclick="loadFleet()">刷新</button></p></section>

<section id="insights" class="panel"><h2>📊 用量洞察</h2>
<p class="small" id="insightsNote">只读云桥日志聚合，零模型调用。</p>
<h3>今日</h3><div id="insToday" class="stats"></div>
<h3>近 7 天</h3><div id="insWeek" class="stats"></div>
<h3>商家（近 7 天）</h3><div id="insVendors"></div>
<h3>模型（近 7 天）</h3><div id="insModels"></div>
<h3>事件时间线</h3><div id="insEvents"></div>
<p style="margin-top:12px"><button class="btn secondary" onclick="loadInsights()">刷新</button></p></section>
</div><script>
const $=id=>document.getElementById(id);
function show(id){document.querySelectorAll('.panel').forEach(x=>x.classList.remove('active'));$(id).classList.add('active');
document.querySelectorAll('#nav button').forEach(b=>b.classList.toggle('active',b.dataset.t===id));
$(id).scrollIntoView({behavior:'smooth',block:'start'});
if(id==='tasks')loadTasks();if(['server','lab','ops'].includes(id))loadStatus();if(id==='files')loadFiles();if(id==='fleet')loadFleet();if(id==='insights')loadInsights()}
function focusChat(){$('msg').scrollIntoView({behavior:'smooth',block:'center'});setTimeout(()=>$('msg').focus(),350)}
async function j(url,opt){const r=await fetch(url,opt);if(r.status===401){location='/login';throw new Error('未登录')}return r.json()}
function stat(label,value){return `<div class="stat"><span>${label}</span><b>${value}</b></div>`}
async function loadStatus(){try{const d=await j('/api/status');const h=Math.floor(d.uptime_seconds/3600),m=Math.floor(d.uptime_seconds%3600/60);
$('summary').textContent=`服务器已运行 ${h} 小时 ${m} 分 · 可用内存 ${d.memory_mb.available} MB · 模型 ${d.pool.models||'-'} 个 / 来源 ${d.pool.sources||'-'} 个`;
$('serverState').innerHTML=stat('运行时长',`${h} 小时 ${m} 分`)+stat('可用内存',`${d.memory_mb.available} MB`)+stat('总内存',`${d.memory_mb.total} MB`)+stat('模型池',`${d.pool.models||'-'} 模型`);
$('labState').innerHTML=stat('模型',d.pool.models||'-')+stat('来源',d.pool.sources||'-');
const svc=d.services||{};$('opsState').innerHTML=Object.keys(svc).map(k=>stat(k,svc[k]&&svc[k].ok?'✅ 正常':'❌ 异常')).join('')||stat('状态','读取中');
}catch(e){$('summary').textContent='状态读取失败，请点运维刷新'}}
async function loadTasks(){try{const d=await j('/api/tasks');
const names={worker_a:'员工A',worker_b:'员工B',manager:'总经理AI',supervisor:'主管AI'};
const st={queued:'⏳ 排队中',doing:'🔄 干活中',done:'✅ 已完成',failed:'❌ 失败',todo:'待办'};
$('taskList').innerHTML=d.tasks.slice().reverse().map(t=>`<div class="task"><b>${escapeHtml(t.title)}</b><br><span class="small">${escapeHtml(t.created_at)} · ${names[t.assignee]||t.assignee||''} · ${st[t.status]||t.status}</span>${t.note?`<br>${escapeHtml(t.note)}`:''}${t.result?`<div class="msg ai">${escapeHtml(t.result)}</div>`:''}</div>`).join('')||'<p class="small">暂无任务，上面新增一条试试。</p>'}catch(e){$('taskList').innerHTML='<p class="small">任务读取失败</p>'}}
async function addTask(){const title=$('taskTitle').value.trim();if(!title)return alert('先写任务标题');
await j('/api/tasks',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({title,note:$('taskNote').value.trim(),assignee:$('taskAssignee').value})});
$('taskTitle').value='';$('taskNote').value='';loadTasks()}
async function loadFiles(){try{const d=await j('/api/files');
$('fileState').innerHTML=d.files.map(f=>`<div class="row"><span>📄 ${escapeHtml(f.name)}</span><span>${f.size} B</span></div>`).join('')||'<p class="small">暂无文件</p>'}catch(e){$('fileState').innerHTML='<p class="small">文件读取失败</p>'}}
function escapeHtml(s){return String(s||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
async function sendChat(){const text=$('msg').value.trim();if(!text)return;$('msg').value='';
$('chat').innerHTML+=`<div class="msg me">${escapeHtml(text)}</div>`;$('chatState').textContent='总经理AI思考中…';
try{const d=await j('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:text})});
$('chat').innerHTML+=`<div class="msg ai">${escapeHtml(d.reply||d.error||'无回复')}</div>`;
$('chatState').textContent=d.model?`模型 ${d.model} · ${d.ms} ms`:''}catch(e){$('chatState').textContent='发送失败'}
$('chat').scrollTop=99999}
async function showToken(){const d=await j('/api/worker-token');$('workerToken').textContent=d.token;
try{await navigator.clipboard.writeText(d.token);$('workerToken').textContent=d.token+'（已复制）'}catch(e){}}
async function logout(){await fetch('/logout',{method:'POST'});location='/login'}
function dispatchTo(who){show('tasks');$('taskAssignee').value=who;$('taskTitle').focus()}
async function loadEmployees(){try{const d=await j('/api/employees');
for(const e of d.employees){const el=$('emp-'+e.id);if(el)el.innerHTML=(e.online?'<i class="dot"></i>在线':'⚪ 离线（本地电脑未接单）')+(e.detail?' · '+escapeHtml(e.detail):'')}}catch(err){}}

function fmtTok(n){if(n==null)return '-';if(n>=1e8)return (n/1e8).toFixed(2)+' 亿';if(n>=1e4)return (n/1e4).toFixed(1)+' 万';return n}
async function loadFleet(){try{const d=await j('/api/fleet');
$('fleetState').innerHTML=d.employees.map(e=>`<div class="task"><b>${e.online?'<i class="dot"></i>':'⚪ '}${escapeHtml(e.name)}</b> <span class="small">${escapeHtml(e.role)}</span><br><span class="small">最近心跳：${e.last_seen||'无记录'}${e.detail?' · '+escapeHtml(e.detail):''}<br>当前任务：${e.current_task?escapeHtml(e.current_task):'无'} · 排队 ${e.queued}<br>今日派单 ${e.today_dispatched} · 完成 ${e.today_done} · 失败 ${e.today_failed} · 成功率 ${e.success_rate==null?'暂无':e.success_rate+'%'}</span></div>`).join('')}catch(e){$('fleetState').innerHTML='<p class="small">编队读取失败</p>'}}
function insCards(a){const s=a.summary;return stat('请求',s.requests)+stat('成功',s.ok)+stat('Token 总量',fmtTok(s.total_tokens))+stat('缓存命中',s.cache_hit_rate==null?'暂无':s.cache_hit_rate+'%')+stat('输入',fmtTok(s.prompt_tokens))+stat('输出',fmtTok(s.completion_tokens))+stat('缓存 Token',fmtTok(s.cached_tokens))}
function insRows(rows){return rows.map(b=>`<div class="row"><span>${escapeHtml(b.name)}</span><span class="small">${b.attempts} 次 · 成功 ${b.ok} · ${fmtTok(b.total_tokens)} tok · 缓存 ${b.cache_hit_rate==null?'-':b.cache_hit_rate+'%'}</span></div>`).join('')||'<p class="small">暂无数据</p>'}
async function loadInsights(){try{const d=await j('/api/insights');
$('insightsNote').textContent=d.notes+' 数据来源：'+d.sources.join('、');
$('insToday').innerHTML=insCards(d.today);$('insWeek').innerHTML=insCards(d.week);
$('insVendors').innerHTML=insRows(d.week.vendors);$('insModels').innerHTML=insRows(d.week.models);
$('insEvents').innerHTML=d.events.map(e=>`<div class="row"><span>${escapeHtml(e.ts||'')} · ${escapeHtml(e.kind)}</span><span class="small">${escapeHtml(e.vendor||'')} ${escapeHtml(e.model||'')} · ${e.source}</span></div>`).join('')||'<p class="small">近 7 天无异常事件</p>'}catch(e){$('insightsNote').textContent='洞察读取失败'}}
loadStatus();loadEmployees();setInterval(loadEmployees,10000);
setInterval(()=>{if($('tasks').classList.contains('active'))loadTasks()},8000);
</script></body></html>
'''

LOGIN = '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>登录 · AI 公司工作台</title>
<style>body{font-family:system-ui;background:#fff3cf;color:#3b2a12;display:grid;place-items:center;min-height:100vh;margin:0}.box{background:#fff9e6;border:3px solid #8a5a16;border-radius:22px;padding:28px;width:min(92vw,420px)}input,button{width:100%;padding:14px;border-radius:12px;font-size:17px;box-sizing:border-box}input{border:2px solid #8a5a16;margin:12px 0}button{background:#ffb52e;border:3px solid #8a5a16;font-weight:700}.err{color:#c62828}</style></head>
<body><form class="box" method="post" action="/login"><h1>🏢 AI 公司工作台</h1><p>老板老板，请输入工作台口令。</p>{error}<input type="password" name="password" autocomplete="current-password" required autofocus><button>进入总部</button></form></body></html>'''

SETUP_PAGE = '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>首次设置口令 · AI 公司工作台</title>
<style>body{font-family:system-ui;background:#fff3cf;color:#3b2a12;display:grid;place-items:center;min-height:100vh;margin:0}.box{background:#fff9e6;border:3px solid #8a5a16;border-radius:22px;padding:28px;width:min(92vw,420px)}input,button{width:100%;padding:14px;border-radius:12px;font-size:17px;box-sizing:border-box}input{border:2px solid #8a5a16;margin:8px 0}button{background:#ffb52e;border:3px solid #8a5a16;font-weight:700}.err{color:#c62828}</style></head>
<body><form class="box" method="post" action="/setup"><h1>🏢 首次设置口令</h1><p>老板老板，请设置你的工作台口令（至少 8 位）。设置后此页面自动失效。</p>{error}<input type="password" name="password" autocomplete="new-password" minlength="8" required autofocus placeholder="新口令"><input type="password" name="confirm" autocomplete="new-password" minlength="8" required placeholder="再输一次确认"><button>设置并进入总部</button></form></body></html>'''

def save_setup_password(new):
    lines=[]
    if ENV_FILE.exists():
        lines=ENV_FILE.read_text(encoding="utf-8").splitlines()
    esc=new.replace("\\","\\\\").replace('"','\\"').replace("$","\\$")
    out=[]; seen_pw=seen_setup=False
    for line in lines:
        if line.startswith("WORKBENCH_PASSWORD="):
            out.append(f'WORKBENCH_PASSWORD="{esc}"'); seen_pw=True
        elif line.startswith("WORKBENCH_SETUP="):
            out.append("WORKBENCH_SETUP=0"); seen_setup=True
        else:
            out.append(line)
    if not seen_pw: out.append(f'WORKBENCH_PASSWORD="{esc}"')
    if not seen_setup: out.append("WORKBENCH_SETUP=0")
    tmp=ENV_FILE.with_suffix(".env.tmp")
    tmp.write_text("\n".join(out)+"\n",encoding="utf-8")
    os.chmod(tmp,0o600); os.replace(tmp,ENV_FILE); os.chmod(ENV_FILE,0o600)

class H(BaseHTTPRequestHandler):
    server_version="AIWorkbench/1.0"
    def log_message(self, fmt, *args):
        print(time.strftime("%F %T"), self.command, urlparse(self.path).path, flush=True)
    def send_body(self, body, code=200, ctype="text/html; charset=utf-8", headers=None):
        data=body.encode() if isinstance(body,str) else body
        self.send_response(code); self.send_header("Content-Type",ctype); self.send_header("Content-Length",str(len(data)))
        self.send_header("X-Content-Type-Options","nosniff"); self.send_header("X-Frame-Options","DENY"); self.send_header("Referrer-Policy","no-referrer")
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(data)
    def send_json(self,obj,code=200): self.send_body(json.dumps(obj,ensure_ascii=False),code,"application/json; charset=utf-8")
    def redirect(self,path): self.send_body("",302,headers={"Location":path})
    def read_json(self):
        n=min(int(self.headers.get("Content-Length","0")),65536)
        return json.loads(self.rfile.read(n) or b"{}")
    def do_GET(self):
        p=urlparse(self.path).path
        if p=="/health": return self.send_json({"ok":True,"service":"ai-workbench"})
        if p=="/login": return self.send_body((SETUP_PAGE if SETUP else LOGIN).replace("{error}",""))
        if p=="/api/worker/next":
            if not hmac.compare_digest(self.headers.get("X-Worker-Token",""), worker_token()):
                return self.send_json({"error":"unauthorized"},401)
            assignee=(parse_qs(urlparse(self.path).query).get("assignee") or [""])[0]
            with LOCK:
                q=load_queue(); task=None
                for t in q:
                    if t.get("status")=="queued" and t.get("assignee")==assignee:
                        t["status"]="doing"; t["claimed_at"]=time.strftime("%Y-%m-%d %H:%M:%S"); task=t; break
                if task: save_json(QUEUE_FILE,q)
            return self.send_json({"task":task})
        if not authed(self):
            if p.startswith("/api/"): return self.send_json({"error":"unauthorized"},401)
            return self.redirect("/login")
        if p=="/": return self.send_body(PAGE)
        if not authed(self):
            if p.startswith("/api/"): return self.send_json({"error":"unauthorized"},401)
            return self.redirect("/login")
        if p=="/": return self.send_body(PAGE)
        if p=="/api/status": return self.send_json(server_status())
        if p=="/api/insights": return self.send_json(insights())
        if p=="/api/fleet": return self.send_json({"employees": fleet()})
        if p=="/api/employees":
            emp=load_json(EMP_FILE,{}); now=int(time.time()); out=[]
            for key,meta in EMPLOYEES.items():
                st=emp.get(key,{})
                online=True if key=="manager" else (now-int(st.get("last_seen",0))<30)
                out.append({"id":key,"name":meta["name"],"role":meta["role"],"online":online,
                            "detail":st.get("detail",""),"last_seen":st.get("last_seen",0)})
            return self.send_json({"employees":out})
        if p=="/api/worker-token":
            return self.send_json({"token":worker_token()})
        if p=="/api/tasks":
            with LOCK: q=load_queue()
            return self.send_json({"tasks":q})
        if p=="/api/files":
            files=[]
            for f in sorted(DATA_DIR.iterdir()):
                if f.is_file() and f.name not in ("workbench.env","workbench.env.tmp","worker.token","employees.json","queue.json") and not f.name.endswith(".env"):
                    files.append({"name":f.name,"size":f.stat().st_size})
            return self.send_json({"files":files})
        return self.send_json({"error":"not found"},404)
    def do_POST(self):
        global PASSWORD, SETUP
        p=urlparse(self.path).path
        if p=="/setup":
            if not SETUP: return self.send_json({"error":"setup disabled"},403)
            n=min(int(self.headers.get("Content-Length","0")),8192)
            form=parse_qs(self.rfile.read(n).decode())
            new=(form.get("password") or [""])[0]; confirm=(form.get("confirm") or [""])[0]
            if len(new)<8 or new!=confirm:
                return self.send_body(SETUP_PAGE.replace("{error}",'<p class="err">口令至少 8 位，且两次输入要一致。</p>'),400)
            try:
                save_setup_password(new)
            except Exception as e:
                print("setup save failed:",type(e).__name__,getattr(e,"errno",None),getattr(e,"strerror",None),flush=True)
                return self.send_body(SETUP_PAGE.replace("{error}",chr(39)+"<p class=err>保存失败，请联系助手。</p>"+chr(39)),500)
            PASSWORD=new; SETUP=False
            exp=int(time.time())+7*86400
            return self.send_body("",302,headers={"Location":"/","Set-Cookie":f"wb_session={token(exp)}; Path=/; Max-Age=604800; HttpOnly; SameSite=Strict"})
        if p=="/login":
            n=min(int(self.headers.get("Content-Length","0")),8192)
            form=parse_qs(self.rfile.read(n).decode())
            given=(form.get("password") or [""])[0]
            if PASSWORD and hmac.compare_digest(given,PASSWORD):
                exp=int(time.time())+7*86400
                return self.send_body("",302,headers={"Location":"/","Set-Cookie":f"wb_session={token(exp)}; Path=/; Max-Age=604800; HttpOnly; SameSite=Strict"})
            time.sleep(1)
            return self.send_body(LOGIN.replace("{error}",'<p class="err">口令不对。</p>'),401)
        if p=="/logout":
            return self.send_body("",302,headers={"Location":"/login","Set-Cookie":"wb_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"})
        if p in ("/api/worker/heartbeat","/api/worker/result"):
            if not hmac.compare_digest(self.headers.get("X-Worker-Token",""), worker_token()):
                return self.send_json({"error":"unauthorized"},401)
            data=self.read_json()
            if p=="/api/worker/heartbeat":
                with LOCK:
                    emp=load_json(EMP_FILE,{})
                    for key,detail in (data.get("employees") or {}).items():
                        if key in EMPLOYEES:
                            emp[key]={"last_seen":int(time.time()),"detail":str(detail)[:120]}
                    save_json(EMP_FILE,emp)
                return self.send_json({"ok":True})
            with LOCK:
                q=load_queue(); found=False
                for t in q:
                    if t["id"]==data.get("id"):
                        t["status"]="done" if data.get("ok",True) else "failed"
                        t["result"]=str(data.get("result",""))[:8000]
                        t["finished_at"]=time.strftime("%Y-%m-%d %H:%M:%S"); found=True
                if found: save_json(QUEUE_FILE,q)
            return self.send_json({"ok":found})
        if not authed(self): return self.send_json({"error":"unauthorized"},401)
        try:
            data=self.read_json()
            if p=="/api/tasks":
                title=str(data.get("title","")).strip()[:200]; note=str(data.get("note","")).strip()[:2000]
                assignee=str(data.get("assignee","manager"))
                if assignee not in EMPLOYEES: assignee="manager"
                if not title: return self.send_json({"error":"title required"},400)
                row={"id":int(time.time()*1000),"title":title,"note":note,"assignee":assignee,
                     "status":"queued","result":"","created_at":time.strftime("%Y-%m-%d %H:%M:%S")}
                with LOCK:
                    q=load_queue(); q.append(row); save_json(QUEUE_FILE,q)
                if assignee=="manager":
                    threading.Thread(target=run_manager,args=(row["id"],),daemon=True).start()
                return self.send_json({"ok":True,"task":row},201)
            if p=="/api/chat":
                msg=str(data.get("message","")).strip()[:4000]
                if not msg: return self.send_json({"error":"message required"},400)
                payload={"model":MODEL,"messages":[
                    {"role":"system","content":"你是云服务器 AI 公司工作台里的总经理AI，总经理角色，服务老板老板。你不是主聊天助手本人，没有主聊天完整记忆和工具。说话简洁、认真、先结论后依据；不能假装已执行服务器操作。"},
                    {"role":"user","content":msg}],"max_tokens":500,"temperature":0.4}
                req=urllib.request.Request(BRIDGE,data=json.dumps(payload).encode(),headers={"Content-Type":"application/json","Authorization":"Bearer local-workbench"})
                t=time.time()
                with urllib.request.urlopen(req,timeout=90) as r:
                    out=json.loads(r.read().decode())
                reply=out["choices"][0]["message"]["content"]
                model=out.get("model",MODEL); ms=round((time.time()-t)*1000)
                append_jsonl(CHATS,{"time":time.strftime("%Y-%m-%d %H:%M:%S"),"user":msg,"reply":reply,"model":model,"ms":ms})
                return self.send_json({"ok":True,"reply":reply,"model":model,"ms":ms})
        except urllib.error.HTTPError as e:
            return self.send_json({"error":f"auto-router HTTP {e.code}"},502)
        except Exception as e:
            return self.send_json({"error":f"{type(e).__name__}: {e}"},502)
        return self.send_json({"error":"not found"},404)

if __name__=="__main__":
    if not PASSWORD: raise SystemExit("WORKBENCH_PASSWORD is required")
    worker_token()
    import threading
    servers=[ThreadingHTTPServer((h,PORT),H) for h in HOSTS]
    print(f"AI workbench listening on {','.join(HOSTS)}:{PORT}",flush=True)
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever,daemon=True).start()
    servers[0].serve_forever()

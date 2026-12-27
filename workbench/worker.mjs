// 多 AI 协作工作台 · 本地接单员
// 在本地电脑运行:主动出站去工作台领任务,转交本地 AI 桥,结果交回。
// 本地不开任何公网端口;工作台地址建议走私有组网(如 Tailscale)。
// 配置:同目录 worker.config.json,见 worker.config.example.json
//   bridges: 员工名 -> 本地桥地址。桥接口约定二选一:
//     type "prompt": GET  {base}/prompt?text=...  返回 JSON 含 reply/text/result/content
//     type "openai": POST {base}/v1/chat/completions(OpenAI 兼容)
// 运行:node worker.mjs   (Node 18+)
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
let cfg = {};
try { cfg = JSON.parse(readFileSync(join(here, 'worker.config.json'), 'utf8')); } catch {}
const URL_BASE = (process.env.WORKBENCH_URL || cfg.url || 'http://127.0.0.1:8090').replace(/\/$/, '');
const TOKEN = process.env.WORKER_TOKEN || cfg.token || '';
if (!TOKEN) { console.error('缺 token:把工作台运维页的接单员令牌填进 worker.config.json'); process.exit(1); }
const BRIDGES = cfg.bridges || {
  'agent-a': { base: 'http://127.0.0.1:9331', type: 'prompt' },
  'agent-b': { base: 'http://127.0.0.1:9332', type: 'prompt' },
  supervisor: { base: 'http://127.0.0.1:7709', type: 'openai', model: 'example-model' },
};
const H = { 'Content-Type': 'application/json', 'X-Worker-Token': TOKEN };

async function j(url, opt = {}, timeout = 15000) {
  const r = await fetch(url, { ...opt, signal: AbortSignal.timeout(timeout) });
  const text = await r.text();
  let data; try { data = JSON.parse(text); } catch { data = { text }; }
  if (!r.ok) throw new Error(`${r.status} ${text.slice(0, 200)}`);
  return data;
}
async function probe(bridge) {
  const path = bridge.type === 'openai' ? '/health' : '/status';
  try { await j(bridge.base + path, {}, 2500); return true; } catch { return false; }
}
async function ask(bridge, prompt) {
  if (bridge.type === 'openai') {
    const d = await j(bridge.base + '/v1/chat/completions', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model: bridge.model || 'example-model', messages: [{ role: 'user', content: prompt }] })
    }, 600000);
    return d.choices?.[0]?.message?.content || JSON.stringify(d);
  }
  const d = await j(bridge.base + '/prompt?text=' + encodeURIComponent(prompt), {}, 600000);
  return d.reply || d.text || d.result || d.content || JSON.stringify(d);
}
async function heartbeat() {
  const employees = {};
  for (const [name, bridge] of Object.entries(BRIDGES)) {
    if (await probe(bridge)) employees[name] = '本地桥在线';
  }
  await j(URL_BASE + '/api/worker/heartbeat', { method: 'POST', headers: H, body: JSON.stringify({ employees }) });
  return employees;
}
async function runOnce() {
  const online = await heartbeat();
  for (const name of Object.keys(BRIDGES)) {
    if (!online[name]) continue;
    const { task } = await j(`${URL_BASE}/api/worker/next?assignee=${name}`, { headers: H });
    if (!task) continue;
    console.log(new Date().toLocaleTimeString(), '领到任务', task.id, name, task.title);
    const prompt = task.title + (task.note ? '\n' + task.note : '');
    try {
      const result = await ask(BRIDGES[name], prompt);
      await j(URL_BASE + '/api/worker/result', { method: 'POST', headers: H, body: JSON.stringify({ id: task.id, ok: true, result: String(result).slice(0, 8000) }) });
      console.log('  已交回结果', String(result).slice(0, 80));
    } catch (e) {
      await j(URL_BASE + '/api/worker/result', { method: 'POST', headers: H, body: JSON.stringify({ id: task.id, ok: false, result: '本地桥调用失败:' + e.message }) });
      console.error('  失败', e.message);
    }
  }
}
console.log('接单员启动,连', URL_BASE);
for (;;) {
  try { await runOnce(); } catch (e) { console.error(new Date().toLocaleTimeString(), '轮询失败', e.message); }
  await new Promise(r => setTimeout(r, 5000));
}

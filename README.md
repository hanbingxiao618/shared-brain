# Shared Brain — 多 AI 协作工作台 + 共用大脑

![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen.svg)
![Version](https://img.shields.io/badge/version-0.1.0-orange.svg)

[English README](README.en.md) · [CHANGELOG](CHANGELOG.md)

> **English abstract:** Shared Brain is lightweight, zero-dependency infrastructure for multi-AI collaboration: a dispatch queue, a shared memory store, a ticket ledger and a model-pool router. Multiple AI assistants (or sessions) share one task queue, one memory, one ledger — handing off through plain-text files (Markdown + JSONL) and active polling, with no platform-private memory and no public ports on local machines. Pure Python standard library; every tool runs with zero model requests.

给多 AI 协作场景用的轻量基础设施：**调度队列 + 记忆 + 工单**三件套。多个 AI 助手（或多个会话）共用一个任务队列、一份记忆、一本工单账本和一个模型池，靠文件落盘与主动轮询交接，不靠某个平台的私有记忆，本地也不开公网端口。

纯 Python 标准库，零第三方依赖，零模型请求即可运行全部工具。数据真源是 Markdown 和 JSONL 纯文本，可读、可 diff、可进 Git。

## 目录

- [为什么做这个](#为什么做这个)
- [功能清单](#功能清单)
- [快速开始](#快速开始)
- [架构](#架构)
- [配置说明](#配置说明)
- [路线图](#路线图)
- [许可证](#许可证)

## 为什么做这个

实际使用多个 AI 工具时反复遇到四个问题：

1. **记忆不互通**：A 助手知道的事 B 助手不知道，每次换工具都要重讲背景。
2. **交接靠复制粘贴**：任务做到一半换人，进度、失败原因、下一步全靠口头转述，容易丢。
3. **额度失控**：长会话和自动重试悄悄烧 token，发现时已经见底。
4. **规则靠自觉**：写在提示词里的规矩，模型忙起来就忘；能用程序卡死的，不该靠自觉。

Shared Brain 用一个工作台加四个小工具分别对应这四个问题。

## 功能清单

### 0. 协作工作台 `workbench/`

服务器侧任务队列 + 手机可用的派活页面，本地 AI 班子主动接单：

- **任务队列**：页面派活可选员工；服务器侧「总经理」走 OpenAI 兼容 LLM 接口立刻答，本地员工任务排队等待领取。
- **接单员轮询**：本地 `worker.mjs` 主动出站心跳、领取、交回，本地不开任何公网端口；员工在线状态靠 30 秒内心跳判定。
- **令牌鉴权**：接单员 API 用 `X-Worker-Token` 鉴权，令牌首次启动自动生成存本地文件（权限 600），页面登录后可在运维页查看复制；页面口令首次自设、HMAC 签名会话 cookie。
- **本地桥约定**：接单员支持两种桥——`prompt` 型（`GET /prompt?text=`）与 `openai` 型（OpenAI 兼容 chat completions），在 `worker.config.json` 里配置。
- 部署建议：只绑本机 + 私有组网地址（如 Tailscale），不要裸开公网。

```bash
# 服务器侧
cd workbench
cp workbench.env.example workbench.env   # 改口令与 LLM 接口，权限 600
set -a; . ./workbench.env; set +a
python3 app.py                            # 默认 http://127.0.0.1:8090

# 本地电脑
cp worker.config.example.json worker.config.json  # 填工作台地址与运维页令牌
node worker.mjs
```

> 📷 截图占位：工作台总览页（任务队列 / 员工在线状态 / 洞察）截图待补，补图后放 `docs/screenshots/workbench-overview.png` 并在此引用。

### 1. 记忆层 `memory.py`

Markdown 笔记为真源，JSON 索引为派生数据，删掉可一键重建。

- **写入自动脱敏**：API Key、GitHub/AWS/Slack token、Bearer、密码字段、私钥块共 8 类模式，落盘前替换为 `[REDACTED]`。
- **分层**：每条笔记带 `kind`（fact/decision/lesson/todo/handoff-note）和 `tier`（0 常驻 / 1 常用 / 2 归档），常驻层每轮读，细节按需检索。
- **supersede 不硬删**：新结论取代旧结论时，旧条目标记 `superseded` 保留可查，不物理删除。
- **claim-once 交接**：handoff 四段式（已完成 / 已失败 / 待办 / 下一步），接收方只能认领一次，第二次返回 `none_pending`，防重复接活。
- **零 LLM 简报**：`briefing` 只拼结构化数据，不发模型请求。

### 2. 工单账本 `tickets.py`

事件驱动、无心跳：状态由 `tickets.jsonl` 事件流推导，每次变更追加一行，全程可审计。

- 流转：`todo → doing → review → done`，另有 `budget_stop`（预算硬停）和 `failed`。
- **单指派防抢**：`claim` 在文件锁内重读状态，已被他人领取的工单拒绝二次领取。
- **独立验收**：验收人不能是执行人本人。
- **预算硬停**：每工单可设 token/费用上限，消耗达 80% 建议降档，达 100% 自动硬停。
- **危险动作审批**：付费、删除、发布等动作先 `approve-request` 记 pending，负责人批准后才执行（本工具只记账，不加门禁钩子）。
- **失败降权**：同一执行人累计失败 ≥3 次，`stats` 给出降档/换人建议。

### 3. 模型池路由骨架 `router.py`

只做选源决策，不发模型请求（真实调用接你自己的 OpenAI 兼容客户端，Key 走环境变量）。

- 用户只选档位（`auto/fast/balanced/max`），不选商家。
- 同名模型多来源合并登记，排序规则：**快过期优先 → priority 小优先**，先用掉要过期的额度。
- `auto` 关键词判档：代码审查、架构推理类升极致档，摘要翻译类降快速档。

### 4. 确定性护栏 `lint.py`

零 token、只读、不发网络请求的硬检查，每条 FAIL 带修法：

- pool 配置可解析、含三档启用源、**不含任何密钥字段**；
- 记忆笔记无密钥残留；
- 工单账本逐行可解析；
- 核心文件齐全。

## 快速开始

要求：Python 3.9+，无第三方依赖。

```bash
git clone https://github.com/hanbingxiao618/shared-brain.git
cd shared-brain

# 记忆：写一条决策笔记（写入自动脱敏）
python3 memory.py note use-markdown decision 0 记忆真源用 Markdown，索引可重建
python3 memory.py search Markdown
python3 memory.py briefing

# 交接：四段式 + claim-once 认领
python3 memory.py handoff h1 agent-a agent-b --done 骨架完成 --failed 无 --pending 补测试 --next 跑冒烟
python3 memory.py accept h1 agent-b

# 工单：建单 -> 领取 -> 提交 -> 独立验收
python3 tickets.py create t1 示例任务 --assignee agent-a --budget-tokens 100000
python3 tickets.py claim t1 agent-a
python3 tickets.py spend t1 12000
python3 tickets.py submit t1 agent-a 冒烟通过
python3 tickets.py verify t1 agent-b
python3 tickets.py stats

# 路由：看各档候选源 / 干跑选源（不发请求）
python3 router.py routes
python3 router.py pick auto 帮我审查这段代码的架构问题

# 护栏检查
python3 lint.py
```

## 架构

```
        ┌──────────────────────────────────────────────┐
        │  workbench/  协作工作台（服务器侧）            │
        │  任务队列 · 员工心跳 · 派活页面 · 运维/洞察    │
        └───────────────▲──────────────────────────────┘
                        │ 主动出站轮询（本地不开公网端口）
        ┌───────────────┴──────────────────────────────┐
        │  worker.mjs  本地接单员                       │
        │  心跳 / 领取 / 交回 → 本地 AI 工具桥           │
        └──────────────────────────────────────────────┘

        ┌─────────────┐  ┌─────────────┐  ┌─────────────┐
        │  memory.py  │  │ tickets.py  │  │  router.py  │
        │  记忆层      │  │  工单账本    │  │  模型池路由  │
        │  脱敏/分层/  │  │  单指派/验收/│  │  分档/快过期 │
        │  claim-once │  │  预算硬停    │  │  优先选源    │
        └──────┬──────┘  └──────┬──────┘  └──────┬──────┘
               │                │                │
        Markdown 笔记     tickets.jsonl     pool.json
        (真源)            (事件流)          (只登记元数据)
               └────────────────┴────────────────┘
                        lint.py 确定性护栏（零 token 只读检查）
```

```
shared-brain/
├── workbench/         # 协作工作台：app.py 队列服务 + worker.mjs 本地接单员
├── memory.py          # 记忆层：脱敏/分层/supersede/claim-once交接/零LLM简报
├── tickets.py         # 工单账本：单指派/独立验收/预算硬停/审批审计
├── router.py          # 模型池路由骨架：分档/快过期优先/干跑选源
├── lint.py            # 确定性护栏：零token只读检查，FAIL带修法
├── pool.example.json  # 模型池登记示例（只登记元数据，永不放Key）
├── memory-notes/      # 记忆笔记（Markdown真源，运行时生成）
├── memory-index.json  # 派生索引（可删，reindex重建）
├── handoffs.jsonl     # 交接事件流
└── tickets.jsonl      # 工单事件流
```

设计原则：

- **纯文本真源**：Markdown + JSONL，任何工具都能读，不绑平台。
- **事件流记账**：状态变更只追加不改写，审计和回滚都有据可查。
- **密钥永不落盘**：写入自动脱敏，配置只登记元数据，Key 走环境变量。
- **确定性优先**：能 lint 卡死的不靠提示词自觉；重复犯错第二次才加规则，不预先堆。
- **零模型请求**：记忆、工单、护栏全部离线可跑，不烧 token。

## 配置说明

`pool.example.json` 是模型池登记示例，字段：`provider` / `model` / `tier`（0 快速 1 均衡 2 极致）/ `priority`（小者优先）/ `expires`（额度到期日，快过期先用）/ `enabled`。复制为自己的 `pool.json` 后用 `router.py routes --pool pool.json` 查看。

环境变量：`MEMORY_DIR` 覆盖记忆目录，`TICKETS_FILE` 覆盖工单账本路径（测试隔离用）。

## 路线图

- [ ] 路由层接入 OpenAI 兼容客户端的参考实现（流式截断自动续写、429 惩罚衰减、会话粘性保缓存）
- [ ] 记忆检索升级：笔记量大到查不动时再上向量索引（派生层，可重建）
- [ ] 工单账本的 Web 只读看板

## 许可证

MIT，见 [LICENSE](LICENSE)。

## 服务赞助

本项目由七牛云 AI 开源项目扶持计划提供云资源支持。七牛云为开源项目提供对象存储、CDN 加速与 AI 大模型推理服务，助力项目的数据托管、资源分发与模型调用。

- 七牛云 AI 开源项目扶持计划：https://www.qiniu.com/ai-open-source-support

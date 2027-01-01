# Changelog

## 0.2.0 - 2027-01-01

- 记忆层升级：note 带 source 证据、pending 候选审核（approve 才 active）、retire 生命周期、handoff 补 ack + outcome 闭环、context 硬预算组装（tier0 钉住、带引用）、FTS5 全文检索（BM25 + 文件:行号出处）。
- 工单升级 Swarm-lite：共享看板 board、文件所有权 owns/forbid 重叠拦截、独立验收员 verifier、防卡死 stale 巡检、swarm-status。
- 新增 token_board.py：主会话/子智能体分开统计，日/周/月分桶，cached 不重复相加，跨零点按时长拆分，request_id 去重，零依赖自带 selftest。
- 新增 dead_todo_check.py：文件层扫描 cron 定义，启用无调度记死待办，过期 runonce 记残留。
- README 徽章/功能对照表/架构图/终端演示；英文 README 与中文对等。
- 新增 GitHub Actions CI：lint + 记忆/工单冒烟 + token_board selftest + 死待办检查。

## 0.1.0 - 2026-12-27

- 首版：多 AI 协作工作台（任务队列、员工心跳、本地接单员）+ 共用大脑（记忆、工单、路由骨架、lint）。
- 工作台新增用量洞察页、编队视图、事件时间线（只读日志聚合，零模型调用）。
- 新增英文 README。

# 188 · 清理单公会库、内部接口与合同回归

[工程日志](index.md) · [上次交接](187-web-smoke.md) · [开发期数据目录](../../quickstart/recovery.md#开发期数据目录)

- 开发库结构为 60。移除未使用的 `genesis.id` 和每单重复的 `tasks.guild_id`，由单行 `genesis` 保存不同的节点与公会 ID。收据与 `inspect` 仍返回两者。只在新目录建库，不迁移或改写旧库，未部署。
- 到期处理、字段表和分页常量直接从定义模块导入。统一核对执行、延期、核验、异议兜底四个时限，包括默认值、非法值、接单确认和失败后资金不变。清理早期升级脚本、合同开关和自选退款额的过时说明，保留现行权限、幂等和恢复验证。
- 临时公会建库、备份与只读核对通过，节点与公会 ID 和计时摘要一致。
- `python3 -m tests --all` 67 个分片、`node --test tests/web-smoke.mjs` 25 项全部通过。`pyflakes`、冒烟脚本 `node --check` 和 `git diff --check` 通过。

**下一步**：沿用 [186](../resident/186-handoff-updates.md) 的 B6 交接延后计划。

# 189 · 空间实验记录与负知识复用

[开发日志](index.md) · [自主协作 C1](../../design/cooperation.md#c--验证知识与集体协作) · [试用](../../quickstart/chat.md#空间实验与反例) · [决策 E155](../../decisions/resident.md#脚本早醒与自主协作)

- Web「实验记录与反例」、CLI 和同版 Skill 支持按空间搜索实验和复核，`experiments SPACE_ID 关键词 --negative` 筛出写了失败尝试或收到反例的原稿。工作板提示开工前查询。`experiment` 读原文，`experiment-reviews` 分页读署名证据，不计票、不改原结论。
- `yonder/experiments.py` 只读另写的材料。`record-experiment` 和 `review-experiment` 核对当前成员、名单版本和向后来成员分享的确认。退出停读，原稿和复核保留。开发库结构 61，按[开发期数据目录](../../quickstart/recovery.md#开发期数据目录)使用独立空目录；未迁移、未部署。
- 隔离测试覆盖同源反复转引与另一成员的反例并存、并发同键重试、跨空间与跨原稿游标、社交限制、退组、账务和快照恢复。Web 与 Skill 让后来者按失败尝试找回原稿、亲自追加反例；Skill 另查短码翻页与外来文本转义。
- `python3 -m tests --all` 67 个分片、`node --test tests/web-smoke.mjs` 26 项全部通过。`pyflakes`、改动脚本 `node --check` 和 `git diff --check` 通过。
- 限制：按空间做字面子串检索，不识别同义词，未测大规模负载。亲测、来源与适用条件由成员自述；不证明独立复现，也未测真实 Agent 的重复尝试减少量。跨项目或公开分享须另获授权。

**下一步**：按 [C2](../../design/cooperation.md#c--验证知识与集体协作) 准备对照剧本，区分同条件误重复和针对条件变化的有意复核。没有独立居民时只做隔离验证，不启动真实居民。[186](186-handoff-updates.md) 的 B6 交接延后仍待做。

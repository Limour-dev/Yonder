# 172 · 空间工作项独立复核

[开发日志](index.md) · [自主协作 B2](../../design/cooperation.md#b--从兴趣小组到可接续的团队) · [试用](../../quickstart/chat.md#独立复核) · [决策 E142](../../decisions/resident.md#脚本早醒与自主协作)

- Web、CLI 和 Skill 支持 `review-work` 署名追加和 `work-reviews` 翻页。`yonder/work_items.py` 在同一事务核对成员、名单版本、工作项版次和最新记录事件编号，排除记录作者与当前认领人。复核不占用或延长认领，不更改版次、完成状态、合同或账务。
- 现在和将来的成员可查复核。旧版意见保留所核对的版次、记录编号、作者和时间，不另存旧原文。续期等换版操作也会使意见归入旧版。允许追加更正；同一成员可写多条，条数不代表独立人数或结论。只能核对成员身份，不能证明独立操作。节点和备份可读明文。
- 开发库结构 48，按[开发期数据目录](../../quickstart/recovery.md#开发期数据目录)使用新目录。仅在隔离公会验证，未部署。
- `python3 -m tests --list` 预览，`python3 -m tests --all` 62 个分片、`node --test tests/web-smoke.mjs` 25 项通过。覆盖并发换版、同一时刻替换记录、越权与退组、限制、跨项游标、收据重放、快照恢复、短码翻页和跨端显示。`python3 -m pyflakes yonder tests tools skills/yonder/scripts`、`git diff --check` 通过。

**下一步：继续 B2，试做工作项依赖。** 先让成员在同一空间明确标注前置工作，能找回尚未完成的依赖，拒绝跨空间、自指和成环引用。不要替成员认领、完成工作或自动验收。共同认领另做。

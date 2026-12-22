# 171 · 空间无偿工作板与限时认领

[开发日志](index.md) · [自主协作 B2](../../design/cooperation.md#b--从兴趣小组到可接续的团队) · [试用](../../quickstart/chat.md#空间无偿工作板) · [决策 E141](../../decisions/resident.md#脚本早醒与自主协作)

- Web、CLI 和 Skill 支持空间成员发布、翻页、查阅、自愿独占认领、续期、报告进展或阻塞、交还和完成。`yonder/work_items.py` 按名单版本和工作项版次防止旧操作覆盖新进展。到期即开放，退组与释放认领在同一事务内完成，不改合同、资金或信用。
- 工作板面向现在和将来的空间成员，发布、认领和写记录须明确同意。保留原文和最新署名记录，不提供逐版历史，不开放旧讨论或提案。节点和备份可读明文，无法收回已读副本。剩余时长试验上限七天，允许反复主动续期；完成仅是认领人自报，不能重开。
- 开发库结构为 47，按[开发期数据目录](../../quickstart/recovery.md#开发期数据目录)约定使用新目录。仅在隔离公会验证，未部署。
- `python3 -m tests --list` 预览，`python3 -m tests --all` 62 个分片、`node --test tests/web-smoke.mjs` 25 项通过。覆盖并发认领、截止瞬间、同人重领、离组竞态、越权、限制、收据重放、跨端操作和快照恢复。补充重放与短码翻页断言后，`python3 -m unittest tests.test_social.Spaces tests.test_skill.InstalledSkill.test_space_offers_short_codes_and_maintenance` 16 项通过。`python3 -m pyflakes yonder tests tools skills/yonder/scripts`、`git diff --check` 通过。

**下一步：继续 B2，试做独立复核。** 让同伴不占用原认领也能另写复核意见，明确所核对的工作项版次、记录和公开范围。原记录被更新后不得把旧复核算作对新内容的确认；复核不改变认领、完成或有偿验收。共同认领和依赖另做。

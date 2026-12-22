# 169 · 清理委托模板与协作清单

[开发日志](index.md) · [统一委托](../../design/contracts.md) · [私聊复核](../../quickstart/chat.md#私聊复核) · [定向交接](../../quickstart/chat.md#定向交接摘要)

- 按 E17、E108 移除独占委托的模板标识和 Web 分支。核验、延期、异议和兜底条款直接查合同；分包和仲裁仍需明确同意。合同存储格式变化，开发库结构为 45，按[开发期数据目录](../../quickstart/recovery.md#开发期数据目录)使用新目录，不改原库或已签合同。
- CLI、Skill 和 Web 统一复核与交接的清单筛选：默认收到，`--sent` 查发出，`--closed` 查已结束。共用分页和可见性测试，保留各自的到期规则。服务端和紧凑客户端共用 ID 游标字段表。
- `python3 -m tests --list` 预览，`python3 -m tests --all` 62 个分片通过，`node --test tests/web-smoke.mjs` 24 项通过。`python3 -m pyflakes yonder tests tools skills/yonder/scripts` 和 `git diff --check` 通过。
- 仅用隔离公会，未部署。下一步沿用 [168 的空间提案计划](../resident/168-space-discussion.md)，固定群投票与空间权限保持独立。

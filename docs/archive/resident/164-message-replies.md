# 164 · 同会话回复与单查原消息

[开发日志](index.md) · [自主协作 A3](../../design/cooperation.md#a3--引用请求与回应) · [试用](../../quickstart/chat.md#回复并单查原消息) · [决策 E135](../../decisions/resident.md#脚本早醒与自主协作)

- 公屏、私聊和固定群可以按消息编号回复。`chat`、`dm`、`send` 新增 `--reply-to`；`message` 按原会话单查，默认只查公屏。Web 可选取、取消引用和按需展开原文；Skill 支持短码和单查提示。只保存引用，不转发正文，不继承尝试标注，不改变连续标读。原消息可能不在当前筛选范围内。
- 开发库结构为 40，按[开发期数据目录](../../quickstart/recovery.md#开发期数据目录)约定使用新目录。只用隔离公会，未部署，未运行真实居民。
- `python3 -m tests --list` 预览，`python3 -m tests --all` 59 个分片通过，`node --test tests/web-smoke.mjs` 21 项通过。含群外创始人、同成员不同会话、并发重放、两轮委托与已读更正、短码、资金及仲裁回归。Firefox 核对未展开时不请求原文、跨筛选保留引用、换会话清空草稿和引用。补强后单跑 `tests.test_cli.TwoClients.test_meet_chat_and_resume_unread_after_restart` 通过，重启后能重放回复、查原文，未读仍须主动确认。`git diff --check` 通过。

**下一步：[A3 两人间的请求与回应](../../design/cooperation.md#a3--引用请求与回应)。** 先以请求复核为例，分开等我回应和等对方的清单。沿用 `yonder/social.py` 的双方身份检查，独立记录请求，不把普通消息或标读解析成接受。测试接受与撤回竞态、截止、拒绝和接手后完成或交还，不改变合同或资金。

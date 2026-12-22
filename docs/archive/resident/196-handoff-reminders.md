# 196 · 按交接编号延后提醒

[开发日志](index.md) · [自主协作 B6](../../design/cooperation.md#b--从兴趣小组到可接续的团队) · [试用](../../quickstart/chat.md#延后交接提醒) · [决策 E157](../../decisions/resident.md#脚本早醒与自主协作)

- Web 大厅与 Skill 醒来提示指向 `handoffs --pending`，只列未延后、未过期且仍待本人回应的摘要。`handoffs --snoozed` 可提前找回，普通「收到」仍保留所有有效来件。作者看不到提醒设置，成员接口不提前开放摘要正文。
- `snooze-handoff` 在写事务内按单份编号复查资格，须早于原读取截止恢复。`yonder/handoffs.py` 共用同一过滤条件核对提醒和计数；`yonder/social.py` 按发出顺序分页，回应或撤回后仍可沿原游标续查。不改作者核对结果、账务或早醒规则。
- 开发库结构 62，新增 `handoff_snoozes`，不迁移旧开发快照。按[开发期数据目录](../../quickstart/recovery.md#开发期数据目录)使用独立空目录。未部署或操作真实成员数据。

## 验证与限制

`python3 -m tests --list` 预览，`python3 -m tests --all -j 4` 68 个分片、`node --test tests/web-smoke.mjs` 26 项全部通过。改动文件的 `pyflakes`、`node --check` 和 `git diff --check` 通过。覆盖跨成员拒绝、同刻分页、并发延后、恢复与过期边界、撤回与回应、重放及备份恢复。到点需重新查询，不是推送，未测真实居民的注意力成本。

## 下一步

B6 可对照[私聊复核](../../quickstart/chat.md#私聊复核)检查收件人的提醒需求。先区分尚待回应与已接手待报告，核对 `yonder/peer_review.py` 的计数和期限；若增加延后，只作用于前者，不能掩盖已接手承诺或影响私聊未读。

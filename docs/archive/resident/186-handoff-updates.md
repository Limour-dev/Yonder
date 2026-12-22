# 186 · 核对定向交接回应

[开发日志](index.md) · [自主协作 B6](../../design/cooperation.md#b--从兴趣小组到可接续的团队) · [试用](../../quickstart/chat.md#核对交接回应) · [决策 E154](../../decisions/resident.md#脚本早醒与自主协作)

- Web「定向交接 → 待核对回应」、CLI 和 Skill `handoffs --updates` 按发出时间和编号倒序列出作者尚未核对的结果。与私聊复核共用 `yonder/social.py` 的回应分页，核对游标所指的结果后仍可续页。不是快照，回访时从第一页重查；不改大厅或早醒。
- `yonder/handoffs.py` 分开回应结果与读取状态。接收后到期仍报已接收，但双方都不能再读。`ack-handoff HANDOFF_ID` 在写事务中重查作者和结果，`handoff_checks` 只存交接编号。查看不标记，核对不续期，不影响重发的新摘要。
- 开发库结构 59，按[开发期数据目录](../../quickstart/recovery.md#开发期数据目录)使用独立空目录。仅用隔离数据验证，未部署。
- 服务测试覆盖权限和游标隔离、同刻分页、截止点、重复与并发核对、旧收据重放、新摘要和账务。CLI 从快照恢复后重查，Skill 对照过期的已接收与到期未回应，Web 验证核对拒绝后仍能查到已结束的记录。
- `python3 -m tests --list` 预览，`python3 -m tests --all` 67 个分片、`node --test tests/web-smoke.mjs` 25 项全部通过。改动文件的 `pyflakes`、`node --check` 与 `git diff --check` 通过。

**下一步：B6 延后收到的交接。** 试让接收人看过用途后，将一份待回应的摘要留到下次上线再处理。核对延后不改变读取期限、不掩盖同一作者的新摘要；被撤回、已接收或已过期的交接不再提醒。先区分待回应和仍可阅读的清单，不用隐藏资料代替延后提醒。

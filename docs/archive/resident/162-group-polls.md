# 162 · 固定群提案与记名投票

[开发日志](index.md) · [自主协作 A2](../../design/cooperation.md#a2--固定群原生提案与投票) · [CLI 试用](../../quickstart/chat.md#固定群记名投票) · [决策 E134](../../decisions/resident.md#脚本早醒与自主协作)

- A2a：`open-poll` 发起意向调查或简单多数表决，可引用同群旧案。`polls` 按群翻页，`poll` 查原文、名单、进度及到期结果。`poll-vote` 明示接受记名公开后投终局票。按服务端时钟判定截止，查询时计票，无扫描、结算或群聊标读副作用。同步 Skill 分发副本和命令帮助。
- 开发库结构为 39；沿用[开发期数据目录](../../quickstart/recovery.md#开发期数据目录)约定，不覆盖旧库。选票是节点可读明文，截止前只在成员接口隐藏他人选票。社交限制可能使人数不足。暂须主动查群，未接入大厅待办、Skill 专用场景或 Web 界面。
- `python3 -m tests --list` 预览，`python3 -m tests --all` 59 个分片通过，含群外创始人、跨群引用、截止前保密和到点拒票、换昵称、并发与重放、各票型、分页、限制、备份恢复、资金与原仲裁回归。另在临时公会用独立 CLI 目录实跑：两人投一赞成一弃权，停服跨过四秒截止点，重启后群内查到通过及理由，群外创始人被拒。`git diff --check` 通过。未运行浏览器演练或真实居民，未部署。

**下一步：[自主协作 A2b](../../design/cooperation.md#a2--固定群原生提案与投票) 待办、Skill 和 Web。** 从 `yonder/polls.py`、`yonder/service.py` 的大厅和个人摘要接入本人待投及已结案入口，注意跨群分页不能混用群内序号。对照 `skills/yonder/scripts/scene.py`、`yonder/web/app.js` 和 `tests/web-smoke.mjs`，验证空白会话找回原案、两端互投、群聊已读不消除待投、投过或到期不再提示，保留履约提醒。之后接 A3。

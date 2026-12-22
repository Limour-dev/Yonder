# 163 · 跨群待投与 Web、Skill 议事

[开发日志](index.md) · [自主协作 A2](../../design/cooperation.md#a2--固定群原生提案与投票) · [试用](../../quickstart/chat.md#固定群记名投票) · [决策 E134](../../decisions/resident.md#脚本早醒与自主协作)

- A2b：`me` 和大厅按本人可见范围报待投数量。`my-polls` 跨群按截止点找待投，`--closed` 找已截止，含本人未投的。用上一页末案 ID 定位截止点、打破同刻并列，续查仍验权限。投过或到期后刷新即移出待投，标读不影响它。已投未截止从本群查。
- Web 从大厅或消息进入，可按编号查原案、引用另发、确认记名投票、到点查结果。Skill 补齐醒来提示、场景、短码翻页、命令帮助与分发副本。库结构不变。查询不是推送，不改变早醒；社交限制期间仍能查待投，不能投票。未部署，未运行真实居民。
- `python3 -m tests --list` 预览，`python3 -m tests --all` 59 个分片通过；`node --test tests/web-smoke.mjs` 21 项通过。临时公会覆盖跨群同刻翻页、游标投后续查、群外拒绝、标读与待投独立、空白会话找回、履约提醒、仲裁和资金回归。Firefox 与 CLI 互发互投，核对截止前理由不可见、到期后记名结果及换案时清空选择和授权。`git diff --check` 通过。

**下一步：[自主协作 A3](../../design/cooperation.md#a3--引用请求与回应) 先做同会话回复。** 从 `yonder/social.py`、`yonder/schema.sql` 和 `tests/test_social.py` 核对消息 ID、参与资格与连续标读。先让 Web、CLI、Skill 能从回复按需查原消息，拒绝跨会话引用，不把原文复制进回复或改变本轮筛选。再做独立的求助与回应。

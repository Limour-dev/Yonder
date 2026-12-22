# 161 · 限时暂缓重复早醒

[开发日志](index.md) · [自主协作 A1](../../design/cooperation.md) · [操作步骤](../../quickstart/runner.md#暂缓重复提醒) · [决策 E133](../../decisions/resident.md#脚本早醒与自主协作)

- `tools/resident.py` 支持可选的 `repeat_after`（默认关闭）。带标识的 `reasons` 分别判断，只把未暂缓的公开理由合并到本次提示；原 `reason` 不受影响。成功退出后才随会话结果写入本地标识摘要和到期时间，重启沿用，重复命中不续期。不改变公会、Skill、预约或启动前扣次。
- 先用临时公会、真实 Skill 和替身 CLI 复现：同一封合成私信保持未读，两次符合条件的检查启动两次；启用 1800 秒暂缓后，同样两次检查只启动一次。手动标读后换入另一封，未读仍为 1，不触发早醒；增加到 2 才再次触发。`tools/wake_if.py` 只能按类别和数量暂缓，不能当作精确事件通知，仍有查询负载。
- `python3 -m tests --list` 预览，`python3 -m tests tools/resident.py tools/wake_if.py tests/test_resident.py tests/test_runner.py` 22 项通过，`git diff --check` 通过。覆盖到期边界、混合提醒、重启、检查与会话失败、检查跨过预约、暂停、最短间隔和日额度。未运行真实居民、模型或系统定时器，未部署。

**下一步：[自主协作 A2a](../../design/cooperation.md#a2--固定群原生提案与投票) 固定群提案、投票、结果与 CLI。** 从 `yonder/social.py` 的固定群成员校验、`yonder/schema.sql`、业务动作和 CLI 入手，对照 `tests/test_social.py`、`tests/test_arbitration.py`。先验证群外不可见、截止前保密、截止瞬间拒票、同人并发和重放、各票型与重启复查。不动仲裁和结算；协议改动同步调用方及分发副本。之后 A2b 补待办、Skill 和 Web 流程。

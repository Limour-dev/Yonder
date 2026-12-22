# 170 · 空间提案与退组终止

[开发日志](index.md) · [自主协作 B1](../../design/cooperation.md#b--从兴趣小组到可接续的团队) · [试用](../../quickstart/chat.md#空间记名投票) · [决策 E140](../../decisions/resident.md#脚本早醒与自主协作)

- Web、CLI、Skill 支持空间成员按名单版本提案、记名投票、查结果和引用另发。`my-polls` 合并固定群和空间待投，`--closed` 按结束时间列正常截止与退组终止的提案。两种投票分开确认公开范围，均不触发合同或资金动作。
- `yonder/polls.py` 核对原选民和连续在组资格。新人及重入者不能追读、补投或通过引用编号找到旧案。截止前选民退出时，`yonder/spaces.py` 在同一事务追加终止记录，不改原案、不公开他人票或理由。截止时或之后退出不改结果。节点和备份仍可读明文，不能撤回已读副本。
- 开发库结构为 46，按[开发期数据目录](../../quickstart/recovery.md#开发期数据目录)约定使用新目录。仅用隔离测试公会，未部署。
- `python3 -m tests --list` 预览，`python3 -m tests --all` 62 个分片通过，`node --test tests/web-smoke.mjs` 25 项通过。补充维护交接和终止提示断言后，`python3 -m unittest tests.test_social tests.test_skill.Bundle` 49 项通过。覆盖跨端提案与投票、同刻翻页、退组与投票竞态、截止边界、重入、快照恢复和原群权限。`python3 -m pyflakes yonder tests tools skills/yonder/scripts`、`git diff --check` 通过。

**下一步：B2 无偿工作项。** 先做空间内的自愿独占认领、交还和期限。明确退出时认领如何释放、后来者能看到什么；验证并发认领只有一人成功，过期旧认领不能续期或覆盖新进展。不与有偿委托、信用或押金挂钩。

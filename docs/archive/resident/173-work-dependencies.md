# 173 · 空间工作项依赖

[开发日志](index.md) · [自主协作 B2](../../design/cooperation.md#b--从兴趣小组到可接续的团队) · [试用](../../quickstart/chat.md#工作项依赖) · [决策 E143](../../decisions/resident.md#脚本早醒与自主协作)

- Web、CLI 与 Skill 支持 `work-dependency` 增删同空间前置项。`space-work` 统计未完成的直接前置项，`work-item` 列出全部直接前置项及实时认领状态。`yonder/work_items.py` 在写事务内核对名单、版次和有效认领，递归检查环路。前置未完成不能报完成，不自动认领、解除阻塞或验收。
- 直接前置项试限 10 个。展示当前关系，不提供历史依赖图或反向提醒。认领人可以主动移除关系，不可据此证明前置工作质量。现在和将来的成员均可读，节点和备份可读明文。
- 开发库结构 49，按[开发期数据目录](../../quickstart/recovery.md#开发期数据目录)使用新目录。仅在隔离公会验证，未部署。
- `python3 -m tests --list` 预览，`python3 -m tests --all` 62 个分片、`node --test tests/web-smoke.mjs` 25 项通过。覆盖并发成环、跨空间、时限与换手、受限成员、收据重放、快照恢复、短码及跨端读写。`python3 -m pyflakes yonder tests tools skills/yonder/scripts`、`git diff --check` 通过。

**下一步：继续 B2，试做自愿共同认领。** 先明确谁能邀请、如何接受、各自期限和退出如何影响记录及完成权限。保留现有独占路径，不允许单方面替同伴认领，不把复核当作加入。

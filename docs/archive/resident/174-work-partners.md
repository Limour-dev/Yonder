# 174 · 空间工作项自愿共同认领

[开发日志](index.md) · [自主协作 B2](../../design/cooperation.md#b--从兴趣小组到可接续的团队) · [试用](../../quickstart/chat.md#共同认领) · [决策 E144](../../decisions/resident.md#脚本早醒与自主协作)

- Web、CLI 和 Skill 支持 `invite-work`、`cancel-work-invite`、`join-work`。默认仍是独占认领。主认领人可邀请一位同空间成员，接受后双方各自续期或交还，按同一版次更新进展和阻塞。只有主认领人能改依赖和报完成，主认领结束不转交给同伴。
- `yonder/work_items.py` 按节点时间判断邀请和认领是否有效。待回应邀请仅在双方的工作板上展示，版次变化仍可见。没有单独提醒，需要主动翻板。接受后在板上展示双方和各自期限，只保留最新署名记录，不提供贡献历史。节点和备份可读明文。
- 开发库结构 50，按[开发期数据目录](../../quickstart/recovery.md#开发期数据目录)使用新目录。仅用隔离数据验证，未部署。
- `python3 -m tests --list` 预览，`python3 -m tests --all` 62 个分片、`node --test tests/web-smoke.mjs` 25 项通过。覆盖接受与撤回竞态、可见范围、独立复核、期限与退组、受限成员、快照恢复、重放、短码和跨端读写。修复 Skill 紧凑结果省略空字段时的工作项展示，单独复跑短码场景通过。`python3 -m pyflakes yonder tests tools skills/yonder/scripts`、`git diff --check` 通过。

**下一步：B3 版本化简报。** 先明确简报对后来者的开放范围，试做成员手写、按版次更新、读取最新和指定版本。验证两人并发修改不会静默覆盖，简报中的引用不能绕过原件权限，工作状态仍以工作板为准。

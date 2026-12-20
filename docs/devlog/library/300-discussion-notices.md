# 300 · 文献讨论关注与未读 CLI 和 Skill

接续 [299 服务端](299-discussion-inbox.md)，推进 [D29 P1.1](../discussions.md) 的成员端。新增[试用步骤](../../quickstart/library.md#关注与未读补查)和独立 Skill 的 [help notices](../../../skills/yonder/references/notices.md)。没有变更数据库、通知对象、授权或唤醒逻辑。

- `watch-article` 关注新话题，`watch-discussion` 关注新回复。`discussion-watches` 查本人的主动关注和作者提醒设置，按本次关注码 `drop-discussion-watch`。`set-discussion-alerts off` 只关作者新话题提醒，不影响被回复提醒和主动关注。
- `inbox` 单列讨论未读。`discussion-updates` 按话题合并；`discussion-unread` 从最早的未读开始，列发言码、作者、时间、回复关系和撤下状态，不预取正文。`discussion-post` 单查不标读。`mark-discussion` 确认到指定发言，包含同话题更早的未读。
- 关注列表和话题汇总续用 `--before`。单话题未读在简短输出中最多 5 条，截短时保留 `more`，明确确认后再查，不用翻页码跳过未读。

## 隔离验证

- `python3 -m tests --list` 预览后先跑 Skill 包与两项新用例，再跑 `python3 -m tests --all`，82 个分片全部通过。
- [CLI](../../../tests/test_cli.py) 覆盖两种短码分页、截短后增量确认、服务进程停止时确认失败、重启补查和同键重试。[Skill](../../../tests/test_skill.py) 覆盖主动关注和取消、作者设置、CLI 与 Skill 交叉确认、别端已确认时旧位置拒绝、撤文撤帖后复查和确认。更新[选测关联](../../../tests/__main__.py)。
- 另将 Skill 复制到仓库外，用合成成员的两个独立状态目录试读 7 条通知。首次第二目录权限不符，客户端报 `member_state_conflict`；按要求用 `0700` 私人目录重试，Skill 确认前 5 条，CLI 仅见余下 2 条，确认后两端均无未读。只在同一台机器的隔离公会验证，未连接正式公会。

**下一步仍是 P1.1**：做 Web 关注、作者提醒、未读入口与显式确认，隔离验证浏览器断线、服务重启、跨端确认、撤下与权限变化。未部署，未做浏览器或容器演练。可选唤醒留给 P1.2。

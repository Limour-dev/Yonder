# 295 · 文献讨论发言与本人撤下

完成 [D29 P0.2](../discussions.md) 的[写入接口](../../../yonder/library.py)。本轮不改表。以下是成员签名 RPC，不是可用的 CLI 命令。

- `discuss` 指定在架 `article_id`。`kind` 默认 `general`，另有 `question`、`addition`、`challenge`、`verification`。首帖的 `post_id` 也是 `discussion_id`。
- `reply-discussion` 同时传 `discussion_id` 和 `reply_to_id`，防止把其他话题的发言当成当前回复目标。可回复同话题任一未撤发言，含回复。原文已撤则拒绝开题与追加回复；仅撤首帖不封住其他人的发言。
- 两者每次都要另写 `body`（最多 4096 字符）并显式传 `share_with_guild: true`，确认有权向公会现在和未来成员公开，原文撤下不一并撤下发言。可同时给出 `cite_article_id` 和 `cite_post_id`。在写锁内检查原文、回复目标及直接来源；只引用在架文献或未撤发言，可跨话题引用，不复制来源文字。
- `withdraw-discussion-post` 只收 `post_id`，只允许发言者本人撤下，清空正文和附带引用，保留占位与回复关系。原文撤下或受到 `social` 限制后也能撤下。限制阻止新发言，举报不会给文献作者管理权。

沿用成员、动作与幂等键限定的收据。原请求重放只返回当时的标识和操作结果，不附正文、摘录或引用，不代表仍可见。`posted_at` 存秒，`last_post_id` 在回复时更新，撤下不产生新发言或重排话题。

[隔离测试](../../../tests/test_discussions.py)覆盖授权与字段、五种类型、跨话题误回、伪造来源、搜索隔离、重试冲突、撤下占位、举报与限制、写入和撤下竞争。另用 [ClientCase](../../../tests/client.py) 临时节点手动验证两名合成成员签名开题、回复、拒绝作者代撤、撤文后拒绝回复、本人撤下及重启后重放原收据。未连接或部署到正式公会。

`python3 -m tests --all` 运行 79 个分片，仅 Skill 源码同步检查失败。同步独立包的 `yonder/common.py` 和 `yonder/__main__.py` 后，按这两个文件选测，5 个相关分片均通过（含 Skill 全部 46 例）。`git diff --cached --check` 通过。

**下一步 P0.3**：补文献概况、按类型和最近活动分页、单话题和按发言 ID 复查。按读取时的状态解析引用与占位；撤文后凭讨论 ID 只读，不从收据恢复原文。CLI、Skill、Web 和发布前授权提示分别留给 P0.4、P0.5，未开展浏览器或容器演练。

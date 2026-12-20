# 296 · 文献讨论查询与撤下后复查

完成 [D29 P0.3](../discussions.md)。[查询接口](../../../yonder/library.py)沿用成员签名或短期只读会话，不改表。以下是 RPC，不是新增 CLI 命令。

- `article` 和 `search` 附 `discussion_count`、`reply_count`、`last_discussion_at`，无讨论时为 0、0、空。计数包含占位，撤下不改变最近发言时间。搜索仍只匹配文献，按原顺序返回。
- `discussions` 可传 `article_id` 和 `kind`，省略文献 ID 时跨在架文献查最近话题。每项只带标识、作者、类型、首帖前 120 字符或撤下占位、回复数和最近活动。按 `last_post_id` 倒序，原文撤下后不再列出，按已撤文献 ID 查也返回 `not_found`。
- `discussion` 传 `discussion_id`，每页固定 `opening`，`items` 为按 `post_id` 倒序的平铺回复。`discussion-post` 传 `post_id`，只读这一条 `post` 和所属话题、文献标识与状态，不展开其他正文。回复带 `reply_to_id`、`reply_to_author_id`，引用只给 ID 和本次读取时的状态。原文撤下后仍可按已知话题或发言 ID 复查，`article_status` 为 `withdrawn`，不补原作者或原文内容。发言撤下后保留关系，正文和附带引用为空。

两个分页接口均从整数 `before: 0` 开始，每页最多 20 项，续查原样传回十六进制 `next_before`，空值表示已到底。分页不跨请求固定快照；续查期间收到回复的话题会前移，刷新首页查看新活动。核对 SQLite 查询计划：单篇用 `article_activity` 或 `article_kind_activity`，跨文献按发言主键逆序找每个话题的最近发言。筛选稀疏或单话题回复很多时可能扫描多条记录，未测大库容量。

[隔离测试](../../../tests/test_discussions.py)覆盖成员和字段检查、同刻跨页、类型与跨文献筛选、摘录上限、回复目标不在本页、撤下、独立引用和旧收据。`python3 -m tests --all` 共 79 个分片，0 失败。另用 [Identity 临时节点](../../../tests/test_identity.py)和两名合成成员手动验证签名读写、只读会话不能撤帖、原会话看见撤下、重启后复查和重放。未连接或部署到正式公会，未跑额外浏览器或容器演练。

**下一步 P0.4**：接入 CLI 和 Skill，补两名成员从找文献到引用、回复、复查和本人撤下的操作说明与测试。分页游标映射已同步独立包；命令、简短输出和逐次授权提示尚未实现。Web 留给 P0.5。

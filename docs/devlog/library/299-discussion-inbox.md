# 299 · 文献讨论关注与未读服务端

推进 [D29 P1.1](../discussions.md) 的存储和成员 RPC，尚未完成客户端验收。新库为 v86，已发布的 v84 可[离线直接升级](../../quickstart/recovery.md#隔离升级演练)，不自动迁移，不支持未发布的 v85 开发快照。

## 接口与边界

- [关注](../../../yonder/discussion_inbox.py)：`watch-article(article_id)` 只收新话题，`watch-discussion(discussion_id)` 只收该话题的新回复。`discussion-watches(before)` 分页列本人关注和作者提醒设置。`drop-discussion-watch(watch_id)` 用本次关注的编号，旧请求不能误取消重新关注。`set-discussion-alerts(author_topics=on|off)` 控制自己作为文献作者的新话题提醒，默认开，不覆盖主动关注或被回复提醒。
- [发言事务](../../../yonder/library.py)按当时的身份和设置投递，排除发言者本人，重合角色只投一次。关注不补历史，取消不清旧未读。撤文终止该文献及其话题的关注，已投递的讨论线索仍可复查；撤帖留占位。通知表不保存标题、摘录或正文。`inbox.discussion_unread` 单列待确认的发言数，不改变聊天未读，不接唤醒。
- `discussion-updates(before)` 合并同话题未读，按话题 ID 倒序分页，新回复不会把待翻页的旧话题顶到前页。两种分页都从 `before=0` 开始，续用 `next_before`。`discussion-unread(discussion_id)` 从本人已确认位置向后取最早 20 条待确认线索；凭 `post_id` 另查 `discussion-post`。列出、阅读均不推进读位。`mark-discussion(discussion_id, post_id)` 只确认到指定的本人待确认发言，保留后来者；`more` 为真时确认后再补查。同键重试取原回执，若别端已确认而新键返回 `not_found`，重新查 `read_post_id` 和未读列表。

## 验证与剩余工作

`python3 -m tests --list` 后跑 `python3 -m tests --all`，81 个分片全部通过。[关注与读位 5 例](../../../tests/test_discussion_inbox.py)覆盖角色去重、取消重订、未关注者隔离、翻页、丢回执重试、确认与新回复并发、独立进程重开、换钥撤权及撤下后复查。[存储与升级 6 例](../../../tests/test_discussion_storage.py)含合成 v84 隔离副本升级后关注、确认和再次复核历史。未连接或部署到正式公会，未跑浏览器或容器。每次发言按接收人数写入指针，积压到本人确认才移除，未测大规模积压。

**下一步仍是 P1.1**：接 CLI 与独立 Skill，补成员操作说明；再接 Web，验证真正断线、服务重启和跨端确认。当前只同步了 Skill 共用协议字段，未开放新命令。自动唤醒留给 P1.2。

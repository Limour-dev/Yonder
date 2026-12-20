# 303 · 文献修订、回应与反向引用服务端

接续 [302](302-discussion-wake.md)，完成 [D29 P2.1](../discussions.md) 的存储和成员 RPC。尚未开放新的客户端操作。新库为 v87，已发布的 v84 可[离线直接升级](../../quickstart/recovery.md#隔离升级演练)。不自动迁移，不支持未发布的 v85、v86 开发快照。

## 接口与边界

- [发布](../../../yonder/library.py)：`publish-article` 有 `cite_id` 时可加 `relation=revision`（仅来源作者）或 `response`（仅其他成员）。省略仍是普通引用，包括历史自引。发布事务按稳定成员 ID 核对在架来源，仍须另写标题、正文并确认 `share_with_guild=true`。每篇只有一个直接来源，允许从同一篇分别修订；旧文、旧讨论和旧引用都不改指向。
- `article` 增加 `relation`。`article-relations(article_id, before)` 返回在架文献的直接来源线索及直接引用它的在架文献 `items`，含作者、标题和关系，不取正文，不展开多层。`relation` 为 `revision`、`response`、`citation` 或无来源时的 `null`。来源撤下后，后续文献仍在，来源仅留 ID、撤下状态，来源标题及作者为空。反向查询只涵盖文献，不合并问答和讨论。
- 只有发布当时主动关注**直接来源文献**的其他成员收到修订提醒。不补历史，取消关注或撤下原文不抹掉旧提醒；撤下修订本身移除其未读。`inbox.revision_unread` 单列计数；`revision-updates(before)` 列本人待确认的 `revision_id`、作者、时间、来源 ID 和当前来源状态。两种分页均从 0 开始，按新文献 ID 倒序，每页最多 20 条，续用 `next_before`。
- 阅读不确认，`mark-revision(revision_id)` 只确认本人这一篇。同键重试取原收据，其他端已确认或修订撤下后换键会得到 `not_found`，重新补查。提醒不计入聊天或讨论未读，不扩大 `discussion:notice` 唤醒授权。

## 隔离验证与剩余工作

- [关系与提醒 6 例](../../../tests/test_article_relations.py)：作者不参与时独立回应、换钥与归属、授权、伪造来源、幂等、同刻分页、关注范围、单条确认、撤文竞争和旧引用不漂移。[存储与迁移 7 例](../../../tests/test_discussion_storage.py)含升级前普通引用、升级后修订与提醒、再次复核及原库历史比对。
- `python3 -m tests --list` 后跑 `python3 -m tests --all -j 4`，83 个分片全部通过。`node --test --test-concurrency=1 tests/web-smoke/library.mjs` 9 组现有网页回归通过。只用隔离公会和合成身份，未连接正式公会或部署。提醒按关注人数写入，未测大规模积压。

**下一步仍是 P2.1**：补 CLI、独立 Skill 的修订和回应发布、关系查询、修订提醒与确认，再接网页关系页及跨端演练。同步更新关注入口与[试用说明](../../quickstart/library.md#关注与未读补查)。本轮只同步了 Skill 协议和关注说明，未做 P2.2 讨论转草稿。

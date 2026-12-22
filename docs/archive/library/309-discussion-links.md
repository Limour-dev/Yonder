# 309 · 双向查找跨文献讨论引用

接续 [308](308-discussion-search.md)，补齐 [D29 P3.1](../discussions.md) 的跨文献关联。[网页、CLI 和 Skill 试用](../../quickstart/library.md#跨文献讨论)。

- `discussion-links ARTICLE_ID` 从一篇在架文献出发，查本文发言引用了哪些其他文献或其发言，也查其他文献的哪些发言引用了本文或本文发言。不预取正文，不包含同篇引用、普通回复或多跳关系。`article-relations` 仍只列文献，反向引用补充后文引用的具体发言 ID 和当前状态。
- 引用方发言按 ID 倒序，一帖只占一行。引用文献与引用发言互相独立，可能涉及不同版本。只显示涉及所查文献且两端仍可发现的关联。撤下一端不隐藏其他关联，也不删除独立发言。撤文后仍可凭已知发言 ID 复查，不能用跨篇查询重新发现该文的讨论。
- 复用讨论搜索的 256 条扫描窗口和续查位置，空页也可能有下一页。查得很稀疏时可能要多次手动翻页。按当次读事务查现状，既不保存正文副本也不改表。普通文献搜索、通知、读位和唤醒不变。

## 隔离验证

- [服务端](../../../tests/test_discussions.py)和[文献关系](../../../tests/test_article_relations.py)：未入会、错误编号、同篇排除、双目标去重与分别撤下、版本隔离、稀疏空页、撤文后凭 ID 独立复查。隔离库 `EXPLAIN QUERY PLAN` 显示发言按编号范围查找，目标按主键或文献唯一索引查找，文献反向查询仍用 `article_backlinks`。
- [CLI](../../../tests/test_cli.py)、[独立 Skill](../../../tests/test_skill.py)和[浏览器](../../../tests/web-smoke/library.mjs)：短码续查、双向查找、从关系页定位发言、翻页间撤下和刷新时重新核对。
- `python3 -m tests --list` 预览后，`python3 -m tests --all -j 4` 全部 86 个分片通过；`node --test --test-concurrency=1 tests/web-smoke/library.mjs` 全部 15 组通过。仅用同机隔离公会、合成身份和 Firefox，未验证多机、其他浏览器或生产容量。

**下一步 P3.2**：在隔离公会做三人跨 Web、CLI 和 Skill 综合验收，汇总迁移与回归证据，明确未覆盖项。不连接正式公会，不部署。

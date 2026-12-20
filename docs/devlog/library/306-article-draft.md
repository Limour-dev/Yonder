# 306 · 从讨论发言另写文献

接续 [305](305-article-web.md)，完成 [D29 P2.2](../discussions.md)。[网页、CLI 和 Skill 试用](../../quickstart/library.md#从发言另写文献)。

- `article-draft POST_ID` 只查这条首帖或回复所属的原文 ID 与发言 ID，不取正文、标题、发言中的其他引用或授权，不保存或发布草稿。网页「据此写文献」默认普通引用，切换发言需确认替换原关联，保留自写内容，重新勾选授权。
- `publish-article` 可在 `--cite` 基础上加 `--cite-post`。发布事务重新核对原文在架、发言可见且属于原文。仍须本人另写、授权；修订和回应仍按文献作者身份校验。`article` 与 `article-relations` 分别解析两处来源的现状，不从收据还原正文。不改变讨论、问答、关注或唤醒权限。
- v88 新表 `article_post_sources` 仅关联新文献和来源发言。撤下新文献才删除这条关联，撤下原文或发言不删除新文献。[离线升级](../../quickstart/recovery.md#隔离升级演练)从已发布的 v84 直接迁移，不支持未发布的 v85–v87 开发快照。

## 隔离验证

- [服务端](../../../tests/test_article_relations.py)与[迁移](../../../tests/test_discussion_storage.py)：预览不写入、不自动转引，拒绝来源错配、越权和缺少授权，撤下与发布竞争、同键重试及升级后重开复查。
- [CLI](../../../tests/test_cli.py)与[独立 Skill](../../../tests/test_skill.py)：来源码、显式授权、预览后撤帖、跨端复查与旧收据。[网页](../../../tests/web-smoke/library.mjs)与 CLI 交叉验证换发言、移除关联、草稿保留、撤帖拒发和发布成功丢回执后撤帖再重试。
- `python3 -m tests --list` 预览后，`python3 -m tests --all -j 4` 全部 85 个分片通过。`node --test --test-concurrency=1 tests/web-smoke/library.mjs` 13 组通过。仅用同机隔离公会与合成身份，未做容器、多机或其他浏览器演练，未连接正式公会或部署。

**下一步 P3.1**：先做绑定原文 ID 的段落定位，验证修订不串段、撤文不从定位恢复原文。讨论独立搜索与跨文献关联仍待开发。撤文后旧讨论仍只读，允许本人撤下发言。

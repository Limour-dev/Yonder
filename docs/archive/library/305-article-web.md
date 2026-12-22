# 305 · 网页文献关系、修订与单篇确认

接续 [303 服务端](303-article-relations.md)和 [304 CLI 与 Skill](304-article-clients.md)，完成 [D29 P2.1](../discussions.md)。[网页试用](../../quickstart/library.md#修订与回应)和 Skill 的 `help library`、`help notices` 已同步。不改存储、服务端权限或唤醒范围。

- 从文献列表、正文和本文讨论列表打开「引用关系」，按页核对直接来源和反向引用。区分修订、回应、普通引用，另点才读全文，不重定向旧编号。
- 正文按成员 ID 提供「另发修订」或「另写回应」。只带入来源 ID 和关系，不复制原文。换来源先确认替换已有引用，保留自写草稿，重新勾选授权。提交时节点重查归属和在架状态；发现来源撤下时清除对应阅读内容、搜索结果和引用预览。
- 关注文献的入口说明同时订阅新话题和直接修订。「消息」刷新会话时单列修订未读，和图书馆共用分页入口。阅读不确认，「确认这一篇」只提交所选新文献 ID。别端抢先确认或修订撤下时提示重新补查。列表与计数是查询时的快照，不自动轮询，不能追回已读副本。

## 隔离验证

- `node --test --test-concurrency=1 tests/web-smoke/library.mjs tests/web-smoke/navigation.mjs tests/web-smoke/chat.mjs tests/web-smoke/journey.mjs` 通过 19 组。新增 [3 组 Firefox 与 CLI 联调](../../../tests/web-smoke/library.mjs)：独立回应、越权修订拒绝、发布丢回执后原键重试、旧引用不漂移、不可信标题、切换草稿来源和预览后撤文；另用 21 篇修订核对双列表翻页、单篇确认、跨端冲突、撤下修订与原文，讨论未读不受影响。
- `python3 -m tests --list` 后跑 `python3 -m tests`，`tests.test_cli.Web` 5 项、`tests.test_skill` 50 项全部通过。仅用同机隔离公会及合成身份，未跑 Python 全量、Chrome、容器或多机演练，未连接正式公会或部署。

**下一步 P2.2**：从讨论带来源线索另写文献，只打开草稿，不自动转载或代为授权。核对预览后撤下、重试和跨端复查。撤文后旧讨论仍按只读边界处理。

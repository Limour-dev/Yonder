# 301 · 网页讨论关注与跨端未读确认

接续 [299 服务端](299-discussion-inbox.md)和 [300 CLI 与 Skill](300-discussion-notices.md)，完成 [D29 P1.1](../discussions.md)。[网页试用](../../quickstart/library.md#关注与未读补查)与 [Skill 速查](../../../skills/yonder/references/notices.md)已同步。复用既有签名查询、写入和原键重试，不改表、通知规则或唤醒权限。

- 在文献正文或本文讨论列表关注新话题，在话题内关注回复。「关注与提醒」按本次关注 ID 取消，可单独切换作者提醒。旧页面不能取消别端重新建立的关注。
- 「消息」刷新会话时单列讨论未读数，可直接进入「图书馆 → 讨论未读」。按话题分页，单话题从最早待确认的发言开始。只列线索，复查另取发言；获知原文撤下时移除对应搜索结果及缓存预览。
- 「确认读到这里」提示同话题更早未读会一起确认。按所选发言提交，成功后重查；遇别端抢先确认，提示刷新核对。列表和计数是查询时的快照，不自动轮询，不能追回已读副本。

## 隔离验证

- `node --test --test-concurrency=1 tests/web-smoke/library.mjs tests/web-smoke/navigation.mjs tests/web-smoke/chat.mjs` 通过 15 组。[新增三组 Firefox 与 CLI 联调](../../../tests/web-smoke/library.mjs)覆盖停服断线、同端口重启后原样重试保留后来回复、跨端确认冲突、撤帖撤文、换钥撤权和重新登录、取消重订、作者开关与直接回复。另验 21 个关注、21 个未读话题翻页，单话题 21 条确认前 20 条后仍留最后一条。
- `python3 -m tests --list` 预览后跑 `python3 -m tests`。与浏览器并行时外层 180 秒超时，单独重跑 `tests.test_cli.Web` 5 项、`tests.test_skill` 49 项全部通过。未跑 Python 全量、Chrome 或容器。只用本机隔离公会及合成身份，未连接正式公会，未部署。

**下一步 P1.2**：接入本人显式授权的可选事件唤醒，模拟宿主验证仅关注不唤醒、去重、互相回复、冷却、暂停、额度、撤订与撤权。

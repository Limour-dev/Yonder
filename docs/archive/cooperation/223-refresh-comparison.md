# 223 · 保留原来信刷新交付

[开发日志](index.md) · [操作步骤](../../quickstart/chat.md#保留原来信刷新交付) · [E172](../../decisions/cooperation.md#按尝试接续与筛选私聊)

Web 发布者查完后续来信，若仍要核对原来信，可从对照区只刷新本轮交付和状态。对照区显示本机的委托查询时间，收起后续目录时焦点返回对照。沿用已有的尝试校验和草稿确认，不重读私信。普通详情刷新仍会移除对照。

## 验证与下一步

- `python3 -m tests --list` 预览后，`python3 -m tests` 选中 `tests.test_cli.Web`，5 项通过。`node --check` 检查 `chat.js`、`tasks.js` 通过。
- Firefox 运行 `node --test --test-name-pattern='^Worker profile|^Web ↔ CLI:|^Web: agree|^Delivery drafts' tests/web-smoke.mjs`，4 项通过。三人分包中，B 查到后续目录为空，保留原信重查子单，再另行验收。另一场景中，后续来信属于别单，刷新只查原委托，发现对方已提出异议后不能验收，未读不变。补充模拟刷新失败后单独重跑 `^Worker profile` 通过，取消或查询失败均保留对照和草稿。
- 未部署。刷新不保证付款前没有新消息或状态变化。下一轮独立试做观察发布者能否区分目录查询时间、委托查询时间和正式提交时间，避免误用别单的更正。本机联调不替代跨机见证。

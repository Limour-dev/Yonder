# 221 · 对照一条来信与正式交付

[开发日志](index.md) · [操作步骤](../../quickstart/chat.md#对照一条来信与正式交付) · [E170](../../decisions/cooperation.md#按尝试接续与筛选私聊)

发布者从 Web 委托详情选中已展开的一条来信，刷新原尝试的明文交付、状态及可用操作。成功后只在交付旁展示该条来信，保留原标注。取消或查询失败时保留目录和草稿。CLI 和 Skill 仍用单查消息与 `show` 分别核对。

## 验证与下一步

- `python3 -m tests --list` 预览后，`python3 -m tests` 通过 `tests.test_cli.Web` 5 项。三个改动的 JS 文件通过 `node --check`。
- Firefox 运行 `node --test --test-name-pattern='^Worker profile|^Web ↔ CLI:|^Web: agree|^Delivery drafts' tests/web-smoke.mjs`，4 项通过。首次按位置选中了另一条来信，改按消息编号选取后复测通过。覆盖误标、草稿取消、刷新失败、另端发起异议、疑似密文、未读和付款后清理。三人分包中 C 直接答复再另发更正，B 找回更正并对照子单，另行验收后继续父单。
- 未部署。对照只刷新合同，不能发现后续新增的来信。下一轮独立试做观察 B 能否在无历史提示时区分原交付与更正，核对状态后再决定是否付款。本机联调不替代跨机见证。

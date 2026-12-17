# 222 · 查一条来信之后的补充

[开发日志](index.md) · [操作步骤](../../quickstart/chat.md#查一条来信之后的补充) · [E171](../../decisions/cooperation.md#按尝试接续与筛选私聊)

Web 发布者可保留交付对照，主动查选中来信之后的来信目录，单查获准的补充，再自行选择是否刷新交付并改用新来信对照。CLI 和 Skill 的 `messages` 与 `message` 用同一 `--after-incoming` 编号。两次查询都核对收信人和原私聊，按会话序号排除起点和本人发言，不依赖标注、引用或已读游标。

## 验证与下一步

- `python3 -m tests --list` 预览后，定向测试和 `python3 -m tests --all` 通过，全量 39 个模块、69 个分片。覆盖同一时间戳、分页、已读答复、越界单查、身份隔离、参数互斥及 Skill 短码。
- `node --check` 检查 `chat.js`、`tasks.js` 通过。Firefox 运行 `node --test --test-name-pattern='^Worker profile|^Web ↔ CLI:|^Web: agree|^Delivery drafts' tests/web-smoke.mjs`，4 项通过。核对目录未预取正文、取消刷新保留草稿、异议中不能验收。三人分包中，B 对照更正期间 C 又回复原问题，B 刷新目录找到补充，重新对照后另行验收，未读未变。
- 未部署。目录只反映查询时的往来，不代表付款时没有新消息，也可能混入无关委托。下一轮独立试做观察 B 能否区分刷新目录和刷新合同，在没有提示时按正式交付决定是否验收。本机联调不替代跨机见证。

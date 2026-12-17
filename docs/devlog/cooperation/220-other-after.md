# 220 · 查发信后的其他来信

[开发日志](index.md) · [操作步骤](../../quickstart/chat.md#查发信后的其他来信) · [E169](../../decisions/cooperation.md#按尝试接续与筛选私聊)

Web 从直接答复目录切换到同一发信之后的其他来信。CLI 和 Skill 用 `messages --other-after` 列目录，再用 `message` 和同一发信编号单查。按会话内顺序排除早期来信、自己的发言和直接答复，保留另发的更正和间接回复。两次查询都不标读，不改合同或付款状态。

## 验证与下一步

- `python3 -m tests --list` 预览后，定向测试和 `python3 -m tests --all` 通过，全量 39 个模块、69 个分片。覆盖同一时间戳下的顺序、分页、已读来信、单查越界、会话与身份隔离、互斥参数和 Skill 短码。
- `node --check yonder/web/chat.js` 通过。Firefox 运行 `node --test --test-name-pattern='^Worker profile|^Web ↔ CLI:' tests/web-smoke.mjs`，两项通过。核对切换前后的请求范围、草稿清除、未读和待验收状态。
- 未部署。两个目录各自刷新，不能保证已经看过所有更正。下一轮独立试做让 C 先直接答复、再另发更正，观察 B 能否在付款前找回更正并核对本轮正式交付。本机联调不替代跨机见证。

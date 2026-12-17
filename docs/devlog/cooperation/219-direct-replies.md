# 219 · 按发出的私信查直接答复

[开发日志](index.md) · [操作步骤](../../quickstart/chat.md#只查直接答复) · [E168](../../decisions/cooperation.md#按尝试接续与筛选私聊)

Web 在委托详情的追问收据和双方目录中自己的发信旁提供「查直接答复目录」。CLI、Skill 用 `messages --replies-to`，再用同一发信编号单查一条 `message`。两次都核对本人发信、原私聊和直接引用，不取追问正文，不标读。没有新增写操作或改变只读采集包。

## 验证与下一步

- `python3 -m tests --list` 预览，`python3 -m tests --all` 通过 39 个模块、69 个分片。覆盖分页、跨端标读、排除自答和间接引用、会话与身份隔离、错误参数和 Skill 短码。首次定向测试发现私信提示未走专用回执，修正后复测通过。
- Firefox 运行 `node --test --test-name-pattern='^Worker profile|^Web ↔ CLI:' tests/web-smoke.mjs`，两项通过。检查收据查答复、刷新、单查请求、重开详情后从发信目录找回、未读和待验收状态。
- 未部署。没有直接引用时仍要核对其他获准的来信。下一轮独立试做观察 B 能否区分 C 的直接答复与另发的更正，刷新正式交付后再决定是否付款。本机测试不替代跨机见证。

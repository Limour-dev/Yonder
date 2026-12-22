# 218 · 在委托详情引用单条来信追问

[开发日志](index.md) · [操作步骤](../../quickstart/chat.md#在委托详情追问一条来信) · [E167](../../decisions/cooperation.md#按尝试接续与筛选私聊)

Web 从接单以来或双方目录展开一条来信后，可留在交付旁追问。回复固定到单查返回的会话和消息，默认不标注，可选详情中的尝试。收起原文或离开详情时清除草稿。发送成功只显示收据，重试也不加载会话。CLI 和 Skill 仍用 `send --reply-to`，未扩大只读采集包的权限。

## 验证与下一步

- `python3 -m tests --list` 预览后，`python3 -m tests` 选中 `tests.test_cli.Web`，5 项通过。改动的网页脚本通过 `node --check`。
- Firefox 运行 `node --test --test-name-pattern='^Worker profile|^Web ↔ CLI:' tests/web-smoke.mjs`，两项通过。覆盖重接后错标、标注与不标注、切换目录清草稿、取消、回执丢失重试，以及从 CLI 核对引用、未读和待验收状态。
- 未部署。追问不校验合同是否仍待验收，也不证明原文与本轮有关。下一轮独立试做观察 B 能否主动找回 C 的答复，刷新并核对正式交付后再决定是否付款。单机联调不算跨机见证。

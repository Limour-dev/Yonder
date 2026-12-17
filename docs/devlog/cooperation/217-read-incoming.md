# 217 · 沿用接单以来的范围单查来信

[开发日志](index.md) · [操作步骤](../../quickstart/chat.md#先查目录再读单条) · [E166](../../decisions/cooperation.md#按尝试接续与筛选私聊) · [跨机试做](../../quickstart/fieldtrial.md#排查接单以来的更正)

从接单以来的目录展开单条原文时，Web、CLI 和 Skill 现在可以沿用查目录的尝试编号。`message --since-attempt-id` 在取正文时复查原会话、对方和发送时间。即使错标了上一轮也能核对；自己的回复、接单前的旧信和别的会话不会返回。不跟读引用，不标读。

采集包另设 `read-incoming`。保管者固定获准的完整编号，工具验签并复查父子单摘要，只取一条来信。交给 B 的结果不含引用、会话名单或其他轮次编号。`incoming` 仍只查目录，`query`、`inspect` 和九份报告不变。

## 验证与下一步

- `python3 -m tests --list` 预览，`python3 -m tests --all` 跑了 39 个模块、69 个分片。首次仅新增的 Skill 断言误把原件当短码视图，分开断言后 `python3 -m tests tests.test_skill` 重跑 38 项通过。覆盖越权、时间边界、重接错标、HTTPS 请求范围和付款后拒绝重查。改动 Python 文件的 pyflakes 和 JavaScript 语法检查通过。
- Firefox 运行 `node --test --test-name-pattern='^Worker profile|^Web ↔ CLI:' tests/web-smoke.mjs`，两项通过。核对单查使用原尝试而非整段会话、未标注的补充和未读不变。
- 未部署。时间范围内仍可能有无关来信，工具不能证明阅读授权。下一轮独立试做观察 B 能否辨认更正、向 C 核实并在付款前区分聊天和正式交付。单机测试不算跨机见证。

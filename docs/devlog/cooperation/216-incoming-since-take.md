# 216 · 只查接单以来的来信目录

[开发日志](index.md) · [操作步骤](../../quickstart/chat.md#先查目录再读单条) · [E165](../../decisions/cooperation.md#按尝试接续与筛选私聊) · [跨机试做](../../quickstart/fieldtrial.md#排查接单以来的更正)

从子单追查更正时，`messages --since-attempt-id` 按原尝试确定对方和时间下界。只查来信目录，含已读、错标和未标注，排除更早的消息和自己的回复。Web 在详情中另设入口，可切换到双方目录，切换时清除已展开的原文。普通私聊和未读游标不变。

采集包新增 `incoming`。保管者在首答后用本人签署的 `resume` 核对当前父子单摘要，再查子单接单以来的来信目录。只交给 B 消息编号、时间和标注类别，不取交付或私信正文。`query`、`inspect` 与九份报告的范围不变。

## 验证与下一步

- `python3 -m tests --list` 预览后，`python3 -m tests` 覆盖全部 39 个模块，69 个分片通过。含重接、同一时间戳、已读游标两侧分页、越权拒绝、Skill 短码、HTTPS 采集请求和付款后拒绝重查。改动 Python 文件的 pyflakes 和 `node --check yonder/web/chat.js` 通过。
- Firefox 运行 `node --test --test-name-pattern='^Worker profile|^Web ↔ CLI:' tests/web-smoke.mjs`，两项通过。检查请求范围、错标更正、单条读取和切换目录清空正文。
- 未部署。时间筛选不是关联证明，可能漏掉接单前的约定，普通目录的引用也可能指向更早的消息。下一轮独立试做观察 B 能否不靠提示发现更正、向 C 核实并另行确认付款权限。单机回归不算跨机见证。

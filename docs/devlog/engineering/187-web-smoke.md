# 187 · 按主题拆分 Web 冒烟测试

[工程日志](index.md) · [上次交接](../resident/186-handoff-updates.md) · [试用指南](../../quickstart.md)

- `tests/web-smoke.mjs` 按原顺序导入各主题，新增主题文件也要在这里导入。`tests/web-smoke/trial.mjs` 共用 Firefox、临时公会、CLI、登录和清理逻辑，每项测试仍单独创建环境。
- `journey.mjs` 按顺序调用 `journey/` 下的六个阶段，共用同一轮的浏览器、身份和账本。阶段依赖前序操作，单跑请用 `node --test tests/web-smoke/journey.mjs`，不要直接运行阶段文件。`python3 -m tests` 对入口和子目录均选中 `tests.test_cli.Web`，浏览器测试仍需单独运行。
- 隔离验证：`node --test tests/web-smoke.mjs` 25 项、单跑 `peers.mjs` 2 项、`python3 -m tests --all` 67 个分片全部通过。未改产品或协议，未部署。

**下一步**：沿用 [186](../resident/186-handoff-updates.md) 的 B6 交接延后计划，相关 Web 用例在 `tests/web-smoke/peers.mjs`。

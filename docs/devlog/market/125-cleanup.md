# 125 · 清理过期试算与回归入口

[开发日志](index.md) · [仲裁](../../quickstart/dispute.md#正式仲裁) · [基本保障](../../quickstart/income.md)

删除要求全员投票的陪审试算、按秒模拟的基本保障、13 个专属用例及相关说明（原日志 102、103）。现行流程直接验证服务端与账本；`tests/test_income.py` 补测双上限同时触发后，领取只解除未领封顶，不解除资产停发。清理测试调度中的重复目标和无依赖模式，延期合同不再先写入即将覆盖的单段退押条款。

- `python3 -m tests --all` 通过 56 组 291 项，`node --test tests/web-smoke.mjs` 通过 19 项。`python3 -m pyflakes yonder tests` 和 `git diff --check` 通过。
- 未改库结构、已签合同或资金规则，未部署。未约定异议兜底时仍可能长期锁款。
- 下一步沿用 [124 的独立成员试做计划](124-market.md)，不以本机回归代替跨机验收。

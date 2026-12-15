# 102 · 离线陪审对照试算

[开发日志](index.md) · [陪审试算](../quickstart/residents.md#陪审试算) · [决策 E89](../09-decisions.md)

`python3 -m tests.residency panel-demo` 复用单案 `panel`，对照当事人与关联方回避、独立成员缺票、严格多数、意见分散、平票和重复投票。单案报告分列回避席和待投成员，满席全投后才列各金额票数。拒绝空白或首尾带空白的标签；多次指定 `--related` 时合并名单，避免后一次覆盖前一次。

`python3 -m tests --list` 选中 `tests.test_residency`，`python3 -m tests` 通过 9 项，包括重复投同一票、改票、席外投票和 2∶1∶1 相对多数。运行手册的 `panel-demo`、`panel` 和 `income` 示例。未改服务、合同或账务。

标签与关联均由试算者提供，不能验证独立性。全员投票的候选规则下，一人缺席即可长期阻塞；下一步可离线比较补选方案，明确资格、旧票是否保留和申诉边界。未赋予实际裁决权。

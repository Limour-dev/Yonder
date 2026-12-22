# 363 · 测试随行为退役，删除旧分段单测

[开发规则](../../../AGENTS.md#验证与交接)要求同批删掉过时、重复的测试，不为一次性验证不断新增永久用例。[CLI 单测](../../../tests/test_cli_units.py)删除 `test_split_boundaries_and_structure`，不再固定切点、段数和旧字数上限。空白、NUL 和无效在线参数检查并入现有用例。净减一个测试，未改运行行为。

隔离选测 `python3 -m tests tests.test_cli_units` 13 项通过。另跑 `python3 -m tests tests.test_wait_client.Waiting.test_split_lost_receipt_same_prefix_different_suffix_and_cross_mail tests.test_cli_writes.Writes.test_split_uses_one_intent_across_lost_middle_receipt -j 2`，丢回执、重试与交叉来信两项通过。未跑全量。

下一轮仍是 [D34 L1](../content-limits.md)：新消息停止拆段时，一并删除剩余依赖拆段的验证，保留对原件、旧数据、重试与读位的保障。

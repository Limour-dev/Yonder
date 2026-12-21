# 320 · 架构调整优先与分轮接续

创始人要求先调整架构，暂停其他开发。本轮只更新文档：[D31](../../09-decisions.md)、[E191](../../decisions/engineering.md#兼容与选测)、[工程边界](../../06-engineering.md#模块化单体与分层回归)与[分轮清单](../modularization.md)。不改程序、测试或 v89 数据。[319](../resident/319-wake-preflight.md) 的下一步 C1 + C2 暂缓，保留 D30 已验收进度。

**下次「继续开发」直接实施 R1a**。先在 [tests/__main__.py](../../../tests/__main__.py) 和 [tests/test_runner.py](../../../tests/test_runner.py) 增加耗时统计与结果校验，保留旧分片取得基线后再做 R1b。全量按[长测试操作](../../engineering/long-tests.md)独立后台执行，不把一次预览或进程启动当作通过。

本轮用 `python3 -m tests --list` 核对文档选测，无受影响 Python 测试。此前在 `c828647` 加载了 743 项，其中 181 项继承 `ClientCase`；仅选 `pi_web.py` 仍涉及 91 项，`cli_social.py` 涉及 221 项。这是选测规模，不是执行耗时。本轮未跑全量，未实现新命令或验证提速。

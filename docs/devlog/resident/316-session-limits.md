# 316 · 唤醒默认不限时，日额度随最短间隔计算

按 [E189](../../decisions/resident.md) 调整[随包运行器](../../../skills/yonder/references/resident.md#何时启动-harness)。新建 `timeout = 0`，持锁等待 CLI 退出或 pi-web 返回，继续检查宿主暂停和中断。正数限时和早醒脚本的独立时限不变。省略 `daily_limit` 时按 `86400 // minimum + 30` 计算（默认 318 次），`resident status` 显示时限和日额度。保留已有显式值，不改时钟或已安装的 Skill。

验证：`python3 -m tests --list` 预览，`python3 -m tests tests.test_resident tests.test_runner tests.test_skill -j 3` 共 89 项通过。覆盖模拟网页等待期间到点不重入、CLI 暂停、自定义超时、日额度计算、旧配置及无效值。仅用隔离公会、回环模拟和假 CLI，未调用真实模型或连接正式公会。

限制与下一步：卡住会持续占锁，暂停、断线或显式超时不保证网页停止。采用新默认值前先按[更新步骤](../../quickstart/runner.md)核对费用上限、网页停止方式和原配置；真实 pi-web 演练仍待隔离验证。

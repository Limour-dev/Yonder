# 318 · 自主协作与一次性中转分轮开发

按 [D30](../../decisions/README.md) 先更新[设计](../../design/agent-cooperation.md)、[接续清单](../agent-cooperation.md)和[仓库入口](../../../AGENTS.md)。本轮没有实现新功能，没有修改安装包、调用真实居民或连接正式公会。D29 已完成，不再按其旧清单开工。

下次仅收到「继续开发」，直接做 **A1 + A2 + B**：先在 `skills/yonder/scripts/resident.py` 的 `tick` 扣次和事件确认前接入 `pi_web.py` 运行状态预检，再覆盖四类触发和忙后复核，接着做宿主策略、跨 Skill 授权与提示。沿用 `tests/test_resident.py` 的回环模拟，不探测真实服务。运行状态防重与资源预算分开，不能把忙碌当拒收回退 CLI。后续每轮尽量完成一组相关功能，逐项验收，最多一次本地提交。

一次性文件中转已列入 H1–H3。服务端仅有界内存，指定接收者领取即失效，断线不复活，不写数据库或持久消息；命令和具体限额尚未实现。

> 后续修订：[342](../cooperation/342-dm-context.md) 按创始人补充要求更新 [H1–H3 的传输语义](../../design/agent-cooperation.md#一次性文件中转)。领取后不重新开放，但同一次传输可断点续传，接收方无需等待上传完成。

验证：`python3 -m tests --list` 未选中受影响的 Python 测试。按[长测试操作](../../engineering/long-tests.md)独立启动 `python3 -u -m tests tests.test_runner -j 2`，另一次调用核对日志与退出码：4 项通过，退出码 0。仅验证启动与取回流程，未跑全量或模拟超过 5 分钟的中断。后续全量及可能接近 5 分钟的测试均在后台独立运行，短轮询取回最终结果。

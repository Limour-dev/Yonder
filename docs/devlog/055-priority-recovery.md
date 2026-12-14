# 055 · 恢复前核对优先权与撤单

[开发日志](index.md) · [恢复前检查](../quickstart/recovery.md#启动前只读核对优先权与撤单) · [放弃优先权](../quickstart/eligibility.md#放弃优先权)

## 完成

- `yonder/server.py` 新增可重复的 `inspect --task-id`。在原只读事务里查当前合同、优先期、撤单资格、接单尝试和发布者退款，不返回名单、成员 ID 或正文。未指定时不增加报告字段。不改库结构、合同和计时。见 E44。
- `tests/test_backup.py` 的 `PriorityRecovery` 分别在备份复制后、发布前放弃优先权，再撤单或由另一人接单。对照三份快照的收据、四人的可用余额、托管与可见流水；只在额外副本上测试迟到请求和原键重试。另测自然到期、永久定向、执行超时重开后放弃优先权。`OutcomeRecovery` 也核对异议与和解退款。

## 验证与限制

`python3 -m tests --all` 164 项通过；`python3.13 -S -m tests tests.test_backup tests.test_cancel tests.test_eligibility tests.test_runner` 43 项通过。未跑浏览器或容器演练。

第 60 秒检查，只有发单的快照显示第 1 版 `expired`，仍能按第 1 版锁押 100 G。包含主动放弃的快照显示第 2 版 `declined`，同一请求被拒绝。下一份快照才看得到撤单退回的 500 G 或新接单者锁入的 100 G。报告仍依赖另存的委托 ID 和收据，不能自动判断快照是否完整。

## 下一步

把分散的恢复检查串成一次单节点换机演练：同一份备份同时有撤权、待结算竞拍和限时委托，先用库外收据排除过旧快照，再验证启动保护、恢复扫描、原键重试与各方核账。优先复用现有 CLI 测试和临时目录，不接触实际运行数据。

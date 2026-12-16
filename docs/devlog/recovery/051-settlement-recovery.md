# 051 · 按事件查本人流水与和解恢复核账

[开发日志](index.md) · [恢复步骤](../../quickstart/recovery.md#和解退款与退押核账) · [上次演练](050-outcome-recovery.md)

## 完成

- `history --event-id` 按收据事件 ID 筛选本人流水，仍按流水序号倒序，支持 `--before`。`yonder/service.py` 按账户归属逐笔判断，不返回事件收据或他人的独立退押、退款。见 E40。
- `yonder/schema.sql` 新增 `transfers_by_event`。临时库的 `EXPLAIN QUERY PLAN` 显示按事件查流水，并按主键查事件和两端账户。开发库版本为 16，不迁移旧目录，旧快照用[匹配代码](../../quickstart/recovery.md#开发期数据目录)查看。
- `tests/test_backup.py` 的 `OutcomeRecovery` 在 SQLite 复制完成、备份发布前提交和解，再备份一次。对两份快照只读核对提案与结案事件、双方清单、钱包和流水。另在 CLI 恢复用例中验证双方用同一事件 ID 查到不同流水。

## 验证与限制

`python3 -m tests --all` 153 项通过。`python3.13 -S -m tests tests.test_service tests.test_dispute tests.test_backup tests.test_cli.TwoClients.test_extend_then_dispute_and_settle_across_snapshots` 36 项通过。

A 出资 500 G，B 押 100 G 并追加 100 G。第一次快照有提案但没有和解事件，仍为 `disputed`，执行计时已停止，双方均未收到退款。第二次快照双方均为 `settled`，托管归零，B 收回 200 G 押金。三人初始各 1000 G，总发行量始终为 3000 G。

| A 退款 / 前轮 C 罚押（G） | B 实收赏金（G） | A / B / C 结案后可用（G） |
| --- | --- | --- |
| 125 / 0 | 375 | 625 / 1375 / 1000 |
| 500 / 0 | 0，无 `pay` | 1000 / 1000 / 1000 |
| 500 / 100 | 100 | 1000 / 1100 / 900 |

C 即使曾接过此单，也查不到 B 这一轮的结案流水。过滤结果与从各自完整流水中选取同一事件的结果一致。未测新索引在长历史下的写入和磁盘开销，未运行容器或浏览器演练。

## 下一步

演练昵称竞拍在备份窗口内被超价、截拍并结算，核对出价人和被超价者各自的托管、退款、租金及通知。区分出价事件和实际触发退款或收租的事件。

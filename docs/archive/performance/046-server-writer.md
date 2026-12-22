# 046 · 单节点服务复用 SQLite 写连接

[开发日志](index.md) · [工程说明](../../engineering/README.md#单节点入口与-docker-验证范围) · [故障演练](../../quickstart/docker.md#复用写连接的故障演练) · [写进程异常退出后的 WAL 恢复](045-wal-recovery.md)

## 完成

- 按 E36 把 042–045 验证过的复用逻辑提取到 `yonder/writer.py`。明文和加密入口的写请求与到期扫描共用专用线程。每笔仍独立开启事务，归还时回滚未提交的事务。SQLite 报错后丢弃连接，下一笔重新建连，不自动重试。未改库结构、合同计时、幂等键或读并发上限。
- `serve` 退出时停止接收连接、取消请求协程，在写线程上排队关闭连接，再等待线程退出。`tests/test_server.py` 验证首次扫描失败时不接收请求、扫描取消后写入仍串行，以及停机时已开始的入会可凭原键取回收据、仍在等锁的发单未扣款。
- `tests/capacity.py` 默认使用服务的 `reuse` 实现，保留 `fresh` 和 `dedicated` 两个逐笔建连对照。演练只替换本次服务实例的写入方法，不再替换全局 `asyncio.to_thread` 和 `service.connect`。异常退出测试直接运行服务写线程。

## 验证与限制

`python3 -m tests --all` 138 项通过。另用 `python3.13 -S -m tests tests.test_server tests.test_capacity tests.test_wal tests.test_wal_recovery` 验证 24 项。`python3 -m tests.compose_smoke` 通过，覆盖容器重建、在线备份、重启保护和快照恢复。

隔离容器限 1 核、512 MiB、无额外交换空间。用 `--history 25 --pending 25 --reconcile --reopen 25 --peers reading --writer publisher` 跑三组混合负载，均完成三批到期结算和核账。`fresh`、`dedicated`、`reuse` 的成功建连数 / 写请求与扫描数分别为 108/108、104/104、1/154。复用组关停前 WAL 长度 4,120,032 字节，三组关停后均为 0。各轮实际写入量不同，不据此推算吞吐或磁盘上限。

正常取消等待不能中断已开始的 SQLite 操作，停机可能需要等存储恢复响应。强制终止不保证执行清理，异常退出验证范围仍见 045。

## 下一步

在临时公会中把在线备份与持续发单、重放和到期扫描放到同一轮演练。核对快照中的每笔收据与资金是否一致、恢复后续扫是否只罚一次，并记录备份期间 WAL 增长与写入等待。不要把恢复旧快照当作重放快照后的全部交易。

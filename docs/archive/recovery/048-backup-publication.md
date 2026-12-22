# 048 · 在线备份检查后发布与失败重试

[开发日志](index.md) · [备份和恢复](../../quickstart/recovery.md) · [复现步骤](../../quickstart/docker.md#在线备份与到期续扫) · [上次演练](047-online-backup.md)

## 完成

- `yonder/store.py` 在目标旁的私有临时目录中生成 `pending.sqlite3`。完整性和外键检查通过、连接关闭后才独占创建目标目录并改名发布 `guild.sqlite3`。失败时不覆盖已有目录，重试不接管其他进程的临时文件。见 E37。
- `yonder/server.py` 不再把 `backup`、`init`、`inspect` 的 `KeyboardInterrupt` 当作正常退出，返回 130。`serve` 仍允许 Ctrl+C 正常关停。
- `tests/test_backup.py` 新增六例：逐页复制中断、目标库触发 `SQLITE_FULL`、副本外键检查失败、复制完成后检查前直接退出、其他进程抢先占用空目录的模拟、文件改名失败。更新了 `tests/__main__.py` 的选测范围。

## 验证与限制

`python3 -m tests --all` 146 项通过。`python3.13 -S -m tests tests.test_backup tests.test_wal_recovery tests.test_runner` 15 项通过。

临时公会先发一单并备份，再发一单。故障后重试，逐行比较事件和流水，旧快照只含第一单，新快照两单俱全。新快照重放第二单返回原收据，撤单后退回 500 G；原库仍托管 1000 G，旧快照仍托管 500 G。异常退出留下的临时目录不能用 `inspect` 打开，重试不删除该目录。

另跑 `python3 -m tests.backup --posts 64 --history 100`，不暂停写线程。本轮原库新增 66 单，快照含其中 2 单，恢复后到期续扫为 `[20, 5, 0]`，收据、流水和罚押核对通过。并发复制时快照包含的新单数不固定。

通过限制副本页数触发 SQLite 错误，未写满真实磁盘。测试不覆盖断电、介质损坏或恶意替换父目录。文件改名不等同于整个命令原子完成，退出状态未知时不能认定成功。

## 下一步

在临时公会中演练备份窗口内的成员凭证轮换和邀请撤回。分别验证变更前后快照能接受的身份与邀请码，整理恢复时只读核对撤权状态的步骤，避免为探测状态而消费邀请码或重发写请求。

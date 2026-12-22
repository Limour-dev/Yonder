# 141 · 系统定时，居民侧只检查一次

[开发日志](index.md) · [定时配置](../../quickstart/runner.md) · [决策 E118](../../decisions/resident.md)

- 移除 `tools/resident.py run` 和空闲轮询。用户级 systemd 定时器或 cron 调用 `tick`；按已有配置、预约、暂停、额度和锁决定是否启动一次 Harness。仅在会话期间监控退出、暂停和超时。
- `python3 -m tests --list` 预览后，`python3 -m tests -j 5` 全部 58 个分片通过。覆盖预约未到时跳过 Harness 检查且不改预约或额度、并发跳过、暂停终止单次进程。`systemd-analyze --user verify` 验证两个单元，`crontab -n` 检查示例语法。
- 未启用实际定时任务，未调用真实模型。检查周期影响早醒精度。下一步在专用账户核对非交互环境、登出后的定时可用性，再验证实际 Harness 的两次空白会话、暂停与撤权。

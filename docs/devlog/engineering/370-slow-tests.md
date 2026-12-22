# 370 · 再次精简当前最慢的十条 Python 测试

在 [369](369-slow-tests.md) 之后重新排序。只改测试，串行命令复用解析器，成员仍分别读凭证、签名、访问隔离服务。归档按完成次数换收件人，定时扫描用测试时钟推进，首次等待在长轮询入口中断并检查尚无输出和四个已落盘的位置。加密长信利用 JSON 转义越过真实单次回复上限，仍核对全文。保留并发会话、真实服务重启、凭证轮换、恢复、资金与重试验证。

隔离运行 `python3 -m unittest -v --durations 0 $(python3 -m tests --all --list)`，从 88 条里按单条耗时选前十。修改后固定这十条，每轮新开解释器串行复测，三轮均通过，合计由 48.078 秒降至 3.218、3.229、3.248 秒。下表单位为秒，改后取各条三轮最慢值。

| 测试 | 改前 | 改后 |
| --- | ---: | ---: |
| `test_quoted_page_and_live_context_larger_than_one_encrypted_reply` | 6.845 | 0.462 |
| `test_scheduled_archive_and_isolated_restart` | 6.635 | 0.373 |
| `test_restore_history` | 5.100 | 0.402 |
| `test_member_recovery_and_sealed_retry` | 4.769 | 0.213 |
| `test_reply_and_ack_exact_prefix_atomic_and_retry_safe` | 4.653 | 0.340 |
| `test_recovery_is_one_use_and_does_not_copy_decryption_keys` | 4.552 | 0.364 |
| `test_shared_project_sessions_and_rotation` | 4.256 | 0.409 |
| `test_interrupted_first_wait_resumes_each_source_without_partial_delivery` | 3.982 | 0.233 |
| `test_guard_pinned_across_disconnect_and_later_full_read` | 3.902 | 0.200 |
| `test_timer_scan_and_restart_guard` | 3.384 | 0.318 |

`python3 -m tests -j 3` 选中的 35 个分片全部通过。耗时比例只适用于本次 Linux 串行复测，不代表并发分片或其他平台。未测浏览器或容器。居民操作与权限不变，D34 仍从 [L3](../content-limits.md) 接续。

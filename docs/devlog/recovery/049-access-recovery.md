# 049 · 恢复前只读核对凭证与邀请

[开发日志](index.md) · [恢复步骤](../../quickstart/recovery.md#启动前只读核对撤权) · [上次演练](048-backup-publication.md)

## 完成

- `yonder/server.py` 的 `inspect` 支持重复传入 `--credential-id`、`--invite-id`。在检查完整性、计时和竞拍的同一只读事务中按 ID 查询状态。未指定时不列出相应记录，不返回摘要。见 E38。
- `tests/test_backup.py` 的 `AccessRecovery` 在两次备份分别完成 SQLite 复制、尚未发布时，让原库提交凭证轮换、邀请撤回。再备份一次，对比三份快照的 CLI 检查结果与 `me`、`invites`，只在额外的临时副本上试注册。

## 验证与限制

`python3 -m tests --all` 149 项通过。`python3.13 -S -m tests tests.test_backup tests.test_rotate.Rotation tests.test_wal_recovery` 18 项通过。

| 快照包含的变更 | 旧凭证 | 新凭证 | 待核对的邀请 | 副本注册结果 |
| --- | --- | --- | --- | --- |
| 均未包含 | active | missing | unused | 仅首次成功 |
| 仅轮换 | revoked | active | unused | 仅首次成功 |
| 轮换和撤回 | revoked | active | revoked | 拒绝 |

三份快照的原有已用邀请均为 `used`，发行量均为 2000 G。仅注册成功的临时副本增至 3000 G。另验证检查过程中原库提交两项变更时，本次检查仍返回同一旧视图，下次检查才读到新状态。误传成员密钥或邀请码作为 ID 时命令失败，错误信息不回显参数；这不能消除命令行历史泄露的风险。

检查只反映选定 ID 在库内的状态，不能证明持钥人身份、备份新旧或库外收据齐全。没有连接真实公会，未运行容器或浏览器演练。

## 下一步

在临时公会演练备份窗口内的验收付款与撤单退款。对照结案前后快照的 `reviews`、`postings`、`outcomes`、钱包和流水，确认双方如何在不重发写请求的情况下发现缺失的结案收据。

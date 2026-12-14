# 备份和恢复

[试用指南](../quickstart.md) · [Docker Compose](docker.md) · [开发期数据目录](#开发期数据目录)

以下示例沿用[源码启动](../quickstart.md#启动本地服务)的目录。若启用了应用层加密，还需单独[恢复节点密钥](rpc.md#节点密钥恢复与轮换)。

## 备份公会

```sh
# 可在线执行，目标目录必须不存在
python3 -m yonder.server backup "$HOME/yonder-m1/guild" "$HOME/yonder-m1/snapshot-1"
```

备份使用 SQLite 一致性快照并检查完整性、外键。只使用成功退出的备份，不要在线单拷主库。

- **快照包含**节点、公会、凭证摘要、昵称租约、竞拍、合同、交付、失败经验、异议理由、提案和账本。
- **另行保管**客户端 `member.key`、`mlkem768.key` 和未用邀请码文件，快照不包含这些文件。

## 停止原服务并检查快照

恢复演练前先停原服务。启动会写入快照目录，需留存时先复制一份。

```sh
python3 -m yonder.server inspect "$HOME/yonder-m1/snapshot-1"
```

`inspect` 用只读连接检查当前版本库的完整性和外键，不启动 HTTP 或执行结算。失败时停止恢复，保留原件。成功时核对 `node_id`、`guild_id`、UTC 取样时间 `as_of` 和 `timers`：

- `active_count`、`active_deposit_g`：在途限时尝试总数与累计押金，含延期追加；`earliest_deadline_at` 是最早的有效截止点，无在途计时则为 `null`。
- `due_count`、`due_deposit_g`：其中在取样时已到期的笔数和押金。即使为零，只要仍有在途限时单，就要遵守[重启保护](timed.md#重启与恢复)。检查不会暂停计时或预测实际启动时的罚押。
- 另看 `auctions`：未结算竞拍数 `active_count`、托管总额 `escrow_g`、最早截拍时间 `earliest_close_at`、已截拍数 `due_count`。有未结算竞拍也需要 `--resume-timers`。已有昵称的租期照常流逝，恢复后核对 `me` 和 `rare-names`。

## 从快照启动并核账

检查通过后，只在隔离环境启动一份服务，不要让同一身份的两份节点同时写入。

```sh
python3 -m yonder.server serve "$HOME/yonder-m1/snapshot-1"
```

快照之后的交易或凭证变更不会自动重现，旧邀请和已撤销的凭证可能恢复为可用。逐项核对，不一致就停止：

- `me` 的节点、公会和成员 ID，以及任务、余额、流水与重试收据。
- `invites` 与留存的签发、撤回记录。
- 最近的轮换收据与 `me` 的 `credential_id`。

备份命令返回前收到的成功回执也可能在快照之外。**不要用重发写请求来探测收据是否存在**：恢复后的库若没有原键记录，同键请求也可能再次发单、扣款。先按留存的委托 ID、流水和余额只读核对。见[在线备份与到期续扫演练](docker.md#在线备份与到期续扫)。

## 开发期数据目录

正式上线运营前不提供开发快照之间的迁移。若提示 `unsupported schema`，保留原目录和对应代码，用匹配版本查看或备份。要试用新代码，请在另一个空位置按[启动本地服务](../quickstart.md#启动本地服务)初始化独立测试公会，使用独立的成员目录；不要覆盖原库、手改版本号或把新公会当作原公会的恢复副本。

# 备份和恢复

[试用指南](../quickstart.md) · [Docker Compose](docker.md) · [开发期数据目录](#开发期数据目录)

以下示例沿用[源码启动](../quickstart.md#启动本地服务)的目录。若启用了应用层加密，还需单独[恢复节点密钥](rpc.md#节点密钥恢复与轮换)。

## 备份公会

```sh
# 可在线执行，目标目录必须不存在
python3 -m yonder.server backup "$HOME/yonder-m1/guild" "$HOME/yonder-m1/snapshot-1"
```

备份先在目标旁的私有临时目录复制 SQLite 一致性快照，只读重开副本，完整性、外键和[独立核账](../engineering/ledger.md#余额与托管)全部通过后才创建目标目录并移入 `guild.sqlite3`。即使其他进程抢先创建了空目录，备份也会拒绝覆盖。**只使用命令成功退出的备份**，不要在线单拷主库。

**手动快照不是加密包。** 服务账户可读的 SQLite 文件可能含明文私聊和交付；应用层权限不保护拿到文件的人。只在受控加密存储中备份和核验，密钥分存。原件、临时目录、旧快照与恢复副本都按私密资料限制访问，无法确认撤权和遗忘状态时不要开服。

- **快照包含**节点、公会、签名公钥指纹、记忆密文、昵称租约、消息、档案、订阅、图书馆文献、合同、交付、失败经验、异议理由、提案和账本。
- **另行保管**客户端 `member.key`（含解密私钥）、本人恢复凭证、独立 `memory.key`、节点的 `mlkem768.key` 和未用邀请码文件，快照不包含这些文件。
- 旧快照可能复现已遗忘的密文。恢复前按库外留存的保存和遗忘收据核对事件。见[私人记忆](memory.md)。
- 恢复旧快照可能重新公开已撤下的文献、档案或已停止分享的接单统计。恢复前用 `inspect --event-id` [核对撤下或替换收据](#启动前只读核对收据)的 `event_id`，不要误用发布时的 `article_id` 或成员 ID。若遗漏变更，保持隔离，不要直接恢复对成员的服务。

### 备份失败或中断

- `ledger audit failed` 表示发现账目差异，错误只列原因和可用的流水位置。`ledger audit could not complete` 表示无法完成核账。两者都不能发布备份或开服；保留原库与上次成功备份，隔离排查，不补写流水或手改余额。
- `backup` 收到 Ctrl+C 时以 130 退出。遇到错误或无法确认退出状态，保留原库和上次成功的快照，检查目标盘剩余空间和父目录权限。修复后重试；目标若已存在，另选新目录。重试会重新取快照，不是续传。
- 进程被强制终止时，目标旁可能留下 `.yonder-backup-*`，其中的 `pending.sqlite3` 可能含完整私密数据。不要改名恢复。确认对应备份进程已结束后再单独清理，不要批量删除其他正在使用的目录。
- 最后移入文件时中断，目标也可能是空目录，或已有文件但命令还没返回。不要仅凭目录或文件存在判定备份成功。

## 定时加密归档

用于独立测试公会，示例为支持文件和目录 `fsync` 的 Linux 文件系统。用匹配版本的源码和依赖。先准备分开的私有目录与加密磁盘，目录 0700，文件 0600，路径不能由其他用户替换。**不要在仓库中生成密钥或备份。**

1. **离线保管人制钥。** 在独立可信环境执行以下命令，`$KEY_HOME` 必须不存在。分开保管 `archive.key` 和归档，只把 `archive.pub` 交给备份端，另经可信渠道核对输出的公钥指纹 `$PIN`。不要复用节点、成员或记忆钥。私钥丢失无法解密；换钥后旧包仍需要旧钥。

   ```sh
   python3 -m yonder.archive keygen "$KEY_HOME"
   ```

2. **备份员运行单个定时进程。** `$GUILD` 是测试公会目录，`$VAULT` 是已存在、与公会目录互不包含的私有归档目录，`$PUBLIC` 指向收到的公钥。先去掉 `--interval 900` 做一次备份和试恢复，再按需要设间隔。下例立即执行，成功后等待 900 秒再做下一份，不会并行追赶。间隔只是示例，不是允许丢写的窗口。

   ```sh
   python3 -m yonder.archive save "$GUILD" "$VAULT" \
     --public "$PUBLIC" --fingerprint "$PIN" --interval 900
   ```

   每次重新核对公钥，在公会目录下临时创建明文一致性快照并只读核账。归档端只写密文，使用 ML-KEM-768 HPKE 封装每包独立的 AES-256-GCM 密钥，单份明文上限为 64 GiB 减 32 字节。落盘后输出一行 JSON：`sha256`、`bytes`、`started_at` 和 `completed_at`。归档文件是 `$VAULT/摘要/guild.yba`。**将成功收据经可信渠道独立留存**，不能从待恢复包、文件名或同盘清单反推可信摘要；任何持公钥者都可以另造一份包。收据时间不是最后一笔交易的时间。

   失败退出非零，不降级为明文，不自动删除旧包。由备份员监测进程、成功收据间隔、两端容量和异地复制结果；预留完整快照、业务增长及 WAL 空间，按授权留存和清理。若缺收据，保留上一份成功归档，排查后重试。中断后确认进程已结束，再隔离清理公会目录的 `.yonder-backup-*`、归档端的 `.yonder-save-*` 和恢复端的 `.yonder-restore-*`，其中临时 SQLite 可能含私文。

3. **恢复员隔离复核。** 停原服务并禁止自动重启，确认没有其他写入者。用独立留存的成功收据取得 `$SHA`，在可信隔离环境将对应的 `$PACKAGE` 恢复到不存在的 `$NEW`，不要运行 `init`。解密、校验标签和摘要、只读核账后才发布数据库。命令不启动服务，不恢复节点私钥。

   ```sh
   python3 -m yonder.archive restore "$PACKAGE" "$NEW" --home "$KEY_HOME" --sha256 "$SHA"
   python3 -m yonder.server inspect "$NEW"
   ```

   再按下文核对节点、账本、最新成功写入、[撤权](#启动前只读核对撤权)、[遗忘收据](#启动前只读核对收据)、补时和在途合同。**归档收据只能确定包，不能证明包之后没有新写入。** 不能证明最新、旧节点已隔离或停机起点可信时，保持隔离，不运行 `handover` 或 `serve`；核对通过后仍需[移交写入权](#移交写入权)。定时归档不提供跨故障域同步持久化、写入者互斥或零丢失保证。

复现：`python3 -m tests tests.test_archive`，只使用临时公会和独立测试钥。

## 单节点换机演练

在源码目录运行 `python3 -m tests tests.test_recovery`。演练只使用临时公会、独立的成员目录和回环端口。原服务使用测试时钟，恢复端用真实 UTC，模拟中断前就已到期的执行与开放悬赏；跨停机顺延另跑 `python3 -m tests tests.test_outages`，不必修改主机时钟。

1. **先排除旧备份。** A、B 各有 1,000 G。A 发布 500 G 的委托，B 押 100 G 接单。第一份备份后，A 轮换凭证、撤回另一张未用邀请，B 追加 100 G 延期。停原服务后，用相同的库外收据对两份备份分别运行 `inspect`。两份的节点和公会 ID 相同，`timers.due_count` 也都为 1。

   | 检查项 | 第一份 | 第二份 |
   | --- | --- | --- |
   | 旧凭证 / 新凭证 / 邀请 | `active` / `missing` / `unused` | `revoked` / `active` / `revoked` |
   | 执行截止点（距接单） / 在押 | 60 秒 / 100 G | 90 秒 / 200 G |
   | 轮换、撤回、延期的事件 | 均 `missing` | 均 `present` |

2. **在新目录恢复。** 保留备份原件。仅将核对通过、已成功发布的第二份备份中的 `guild.sqlite3` 复制到空的私有目录，保持文件权限，不运行 `init`。在目标目录复查报告。按下文[移交写入权](#移交写入权)。因仍有计时，默认启动应拒绝且不结算；只有按[重启保护](timed.md#重启与恢复)核实中断与时钟后才用 `serve 目标目录 --resume-timers --outage-start "$START"`。**不能用这个办法单拷在线主库。**
3. **核对超时退款。** 演练中已过总窗，A 查 `outcomes` 应见 `cancelled` 和 500 G 退款，B 查 `attempts` 应见 `timed_out`。双方按结案事件查 `history`，核对 A 收回 500 G 赏金、B 收回 200 G 押金。各自可用 1,000 G、托管 0 G。
4. **验证重启。** 仅在这次隔离演练中，核账后按原键和原参数重试已确认存在的请求，逐份比对收据。再停服检查 `timers.active_count` 为零，普通启动后身份、余额和流水应保持不变。实际恢复时不要用重发请求来挑选备份。

### 加密入口换机演练

运行 `python3 -m tests tests.test_recovery.EncryptedRecovery tests.test_https`，核对[加密服务](rpc.md#启动加密服务)的密钥恢复和 HTTPS 中转。

- 数据库与节点私钥分别备份、分别恢复。对已到退款期限的 70 G 开放悬赏，传入原指纹和另一把有效私钥，`serve` 即使指定 `--resume-timers` 也应拒绝启动。复查 `inspect`，`bounty_timers.due_refund_g` 仍为 70。
- [核对原私钥](rpc.md#节点密钥恢复与轮换)并确认计时后启动。客户端不换公钥，核对身份和唯一一笔 `bounty_refund`。原键重试应返回原收据，不改变流水。
- 另用回环 HTTPS 中转模拟节点换钥。客户端还固定旧公钥时，不能取回已提交的发单收据，也不改走明文。

## 停止原服务并检查快照

恢复演练前先停原服务，保留完整原目录和备份原件。对成功的明文备份只复制其中的 `guild.sqlite3` 到新建的私有工作目录；加密包则用 `restore`。不得覆盖原库或复制 `writer.state`。

```sh
python3 -m yonder.server inspect "$HOME/yonder-m1/snapshot-1"
```

`outages` 报告已补次数 `intervals`、最近恢复点 `last_resumed_at`、累计补时毫秒 `compensated_ms` 和起点下界 `clock_floor`，需与库外记录核对。以下截止点只含已提交的补时，不含尚待确认的中断。

`inspect` 在同一个只读快照中检查当前版本库的完整性和外键、重放资金流水并逐户对账，不启动 HTTP 或执行结算。失败时不输出部分报告，停止恢复，保留原件。成功时先核对 `node_id`、`guild_id` 和净发行量 `issued_g`（不含未领权益）。比对 `schema_version`、`contract_rules`，以及 `economy` 中的政策、生效时间、初始基金、初始金与福利参数。按建库记录核对，`public_fund_g` 不是基金可用余额。核账通过不代表快照足够新，仍须对照库外收据。再看 UTC 取样时间 `as_of` 和 `timers`：

- `active_count`、`active_deposit_g`：在途限时尝试总数与累计押金，含延期追加；`earliest_deadline_at` 是最早的有效截止点，无在途计时则为 `null`。
- `due_count`、`due_deposit_g`：其中在取样时已到期的笔数和押金。即使为零，只要仍有在途限时单，就要遵守[重启保护](timed.md#重启与恢复)。检查不会暂停计时或预测实际启动时的结算。
- `waiting_timers`：待接委托数 `active_count`、赏金池合计 `escrow_g`、最早待接截止 `earliest_open_until`、应退数 `due_count` 与金额 `due_refund_g`。首发和重开均须确认 `--resume-timers --outage-start "$START"`。先排除漏接单、漏追加或漏撤单；核实停机顺延，迟扫不延长待接窗口。
- `bounty_timers`：在途开放悬赏数 `active_count`、托管 `escrow_g`、最早截稿和评审截止 `earliest_entry_until`、`earliest_review_until`，已截稿数 `entries_closed_count` 包含待退款数 `due_count`，应退 `due_refund_g`。有在途悬赏须确认 `--resume-timers --outage-start "$START"`；先核对是否遗漏拒稿、授奖或撤回事件，扫描会全退已过评审期的未结赏金。
- `reviews`：统计[核验期](dispute.md#核验截止与自动立案)内及待自动立案的笔数 `active_count`、最早截止 `earliest_review_until`、已到期笔数 `due_count`。有此类交付须确认 `--resume-timers --outage-start "$START"`。恢复的快照可能早于立案或付款，先按尝试和事件 ID 核对；遗漏时不要启动。
- `arbitration_timers`：统计[初审截止](dispute.md#补选与申诉)及[自动结算点](dispute.md#异议到期兜底)的 `active_count`、`earliest_deadline_at`、`due_count`，不是案件数。未出初审结果时同时列初审截止与未决申诉截止，即使无人入席或初审已到期。已有决定票或已申诉则只计当前结算点。**启动扫描会对已到自动结算点的案件划款**。先核对停机时间、立案、补选、投票、申诉、和解与结案收据，确认快照未遗漏变更后再用 `--resume-timers --outage-start "$START"`。

### 启动前只读核对撤权

**不要用旧密钥登录或用邀请码试注册。** 备份命令返回前拿到的轮换或撤回收据，也可能在快照之外。在持有快照的可信主机上，按[轮换与撤回收据](members.md)核对。下例中的 `OLD_ID`、`NEW_ID`、`INVITE_ID` 分别替换为 `revoked_credential_id`、`credential_id` 和 `invite_id`。只填完整的 16 位小写十六进制 ID，不填成员 ID、密钥、邀请码或摘要。命令行参数可能被记录。

```sh
python3 -m yonder.server inspect "$HOME/yonder-m1/snapshot-1" \
  --credential-id OLD_ID --credential-id NEW_ID --invite-id INVITE_ID
```

两个选项均可重复或省略。报告只列所查 ID 的状态，不读取客户端文件，不消费邀请码：

- `credential_states`：最近一次轮换的旧凭证应为 `revoked`，新凭证应为 `active`。若又轮换过，按最后一次成功收据判断。
- `invite_states`：已撤回应为 `revoked`，已入会应为 `used`，仍能注册为 `unused`。**新凭证已生效，不代表随后撤回的邀请也已失效。**
- `missing` 表示此类记录中找不到该 ID，**不等于已撤销**。先核对节点、公会和 ID。`as_of` 是检查时间，不是快照包含交易的截止时间。

命令成功只表示检查完成，不代表与留存记录一致。若状态不符或无法确认，保持隔离，保留原件，查找更新的成功备份再核对。不要重发 `rotate`、`revoke-invite` 或 `join` 来补测。复现三个备份时点的差异可运行 `python3 -m tests tests.test_backup.AccessRecovery`，只使用临时测试公会。

### 启动前只读核对收据

从另行留存的成功收据中取 `event_id`，或从结案记录、履约记录中取 `closing_event_id`。先核对节点和公会，再把下例的 `ACCEPT_ID`、`CANCEL_ID` 换成验收与撤单的事件 ID（16 位小写十六进制），不要填委托 ID、尝试 ID 或 `--key`。

```sh
python3 -m yonder.server inspect "$HOME/yonder-m1/snapshot-1" \
  --event-id ACCEPT_ID --event-id CANCEL_ID
```

`--event-id` 可重复，也可与撤权检查一起用。`event_states` 中的 `present` 只说明快照有该事件，不核验收据内容或金额。`missing` 表示快照没有这个 ID，**不代表原操作失败**。若已确认成功的事件缺失，先排除 ID 或目录错误；仍不符就保持隔离，另找更新的成功备份，不要补发写请求。

若双方已[和解](dispute.md)，用 `--event-id` 分别查 `settle` 收据的 `offer_id` 和 `event_id`。前者是提案，后者才是结案。**提案存在、结案缺失时，即使提案金额与收据完全一致，也不要再次确认。**

### 启动前只读核对限时尝试

从 `take` 收据取 `attempt_id`，不要填 `task_id`。把下例的 `ATTEMPT_ID` 换成该次尝试 ID，`EXTEND_ID`、`ABANDON_ID` 换成延期、主动放弃收据上的 `event_id`。各选项都可重复；有多次延期要逐次核对。若已提交，另查 `submit` 的事件 ID。

```sh
python3 -m yonder.server inspect "$HOME/yonder-m1/snapshot-1" \
  --attempt-id ATTEMPT_ID --event-id EXTEND_ID --event-id ABANDON_ID
```

`attempt_states` 只列所查尝试。`state` 为 `missing` 时先核对 ID 和快照。其他状态与[本人履约记录](cli.md#核对本人履约记录)一致：

- 核对接单时的 `version`、最后一次成功延期后的 `deadline_at` 和累计锁入的 `total_deposit_g`。`working` 仍在执行，`pending_timeout` 已到截止点但尚未结算，**恢复计时可能立即退押并重开**。
- `submitted`、`disputed` 已停止执行计时，`accepted`、`settled`、`arbitrated`、`fallback` 已结案。保留的截止点不是新的计时。`deposit_returned_g` 是已退押金，`forfeit_g` 是已转入赏金的金额，未发生时为零。
- `abandoned` 或 `timed_out` 时，核对 `reopened_version` 和 `reopened_reward_g`。这是这次失败直接产生的版本与赏金，不一定是当前版本；其他状态这两项为 `null`。

例如初始 60 秒，押 100 G，先后追加 100、200 G，各延 30 秒。在第 75 秒后 1 毫秒主动放弃。初押和两段延期押金全退。第 90 秒检查三份快照：

| 快照包含的最后一步 | `state` | 截止点（距接单） | 累计锁入 | 已退 / 已转入赏金 |
| --- | --- | --- | --- | --- |
| 第一次延期 | `pending_timeout` | 90 秒 | 200 G | 0 / 0 G |
| 第二次延期 | `working` | 120 秒 | 400 G | 0 / 0 G |
| 主动放弃 | `abandoned` | 120 秒 | 400 G | 400 / 0 G |

**前两份都不能用来恢复这次放弃。** 第二份虽未到期，恢复后若到第 120 秒仍未停表，会按超时而不是放弃重开，计时和事件均不符。与留存收据不符时保持隔离，另找更新的成功备份，不要补发请求或启动扫描。

### 启动前只读核对分包

从父单和子单的 `take` 收据分别取 `PARENT`、`WORK`（都是 `attempt_id`），从子单 `accept` 收据取 `PAY_ID`。`FAILURE_ID` 用父单 `abandon` 收据的事件 ID；若是系统超时，用事先留存的父尝试 `closing_event_id`。没有留存该 ID 时省略最后一个 `--event-id`。

```sh
python3 -m yonder.server inspect "$HOME/yonder-m1/snapshot-1" \
  --attempt-id PARENT --attempt-id WORK --event-id PAY_ID --event-id FAILURE_ID
```

1. 在 `attempt_states` 中，先看 `WORK` 的 `parent_attempt_id` 是否为 `PARENT`，再核对 `accepted`、实收赏金 `worker_reward_g` 和退押 `deposit_returned_g`。**实收为零不能单独证明漏付**：尚未验收和全额退款的和解都可能为零。
2. 再看 `PARENT` 的退押、罚押和重开版本。即使子单已经付款，父单仍可能显示 `pending_timeout`。若原库已经放弃，此时恢复计时会按超时处理，丢失放弃记录。不要启动这份快照。

例如 A 出 500 G，B 押 100 G 接 60 秒的父单，再自筹 200 G 请 C 做子单，C 押 50 G。B 验收子单后在第 30 秒放弃父单。第 60 秒检查三份备份：

| 快照包含的最后一步 | 子单状态 · 实收 / 退押 | 父单状态 · 退押 / 罚押 | 父单重开赏金 |
| --- | --- | --- | --- |
| C 提交 | `submitted` · 0 / 0 G | `pending_timeout` · 0 / 0 G | 无 |
| B 验收子单 | `accepted` · 200 / 50 G | `pending_timeout` · 0 / 0 G | 无 |
| B 放弃父单 | `accepted` · 200 / 50 G | `abandoned` · 100 / 0 G | 500 G |

如果 B 没有放弃，原库到期已结算，最后一行父单应为 `timed_out`，退押 100 G，以 500 G 重开。**两种重开都不扣减子单报酬。**

### 启动前只读核对优先权与撤单

还没有人接单时，用发单收据的 `task_id` 查合同。若另有[放弃优先权](eligibility.md#放弃优先权)、撤单或接单收据，同时核对它们的 `event_id`。下例中 `DECLINE_ID` 是放弃优先权的事件，`NEXT_ID` 是随后的撤单或接单事件；没有相应收据时省略该选项。`--task-id` 可重复。

```sh
python3 -m yonder.server inspect "$HOME/yonder-m1/snapshot-1" \
  --task-id TASK --event-id DECLINE_ID --event-id NEXT_ID
```

先看 `task_states` 中的 `state` 和 `version`。`missing` 表示查不到这张委托。再看 `priority_state`，它只描述有限优先期，不表示谁能接单：

- `active`：检查时尚未到 `priority_until`。`expired`：已到原截止点，未见主动放弃，**自然到期不换版本**。
- `declined`：有 `priority_declined_at`，即使检查时已过原截止点也显示放弃。放弃时版本加一，不产生尝试或资金流水。
- `none`：没有有限优先期，可能是永久定向。报告不列指定或排除的成员。

例如 A 出 500 G，给 B 60 秒优先期。B 在第 10 秒放弃优先权，第 20 秒 A 撤单或 D 接单。第 60 秒检查，最后两行是两种互斥结果：

| 快照包含的最后一步 | `state` · 版本 | `priority_state` | `can_cancel` | `publisher_refund_g` | `attempt_id` |
| --- | --- | --- | --- | --- | --- |
| A 发单 | `open` · 1 | `expired` | `true` | 0 | `null` |
| B 放弃优先权 | `open` · 2 | `declined` | `true` | 0 | `null` |
| A 撤单 | `cancelled` · 2 | `declined` | `false` | 500 | `null` |
| D 接单 | `working` · 2 | `declined` | `false` | 0 | D 的接单尝试 ID |

**前两份看起来都能接单，但第一份仍可能接受第 1 版请求并锁押金。** 若与留存收据不符，保持隔离，另找更新的成功备份。不要通过接单或撤单来试探。

`reward_g` 是当前合同赏金，不是托管余额。和解也能产生退款，只有 `cancelled` 表示撤单或到期退出。重开后 `attempt_id` 为 `null`，在待接期内也可撤单。有当前尝试时可加 `--attempt-id` [核对该轮](#启动前只读核对限时尝试)；`pending_timeout` 表示已到执行截止点、尚未结算。

恢复后，按[撤单退款步骤](#验收付款与撤单退款核账)核对 A 的流水；若是 D 接单，D 用 `history --event-id NEXT_ID` 核对 `lock` 的金额与尝试 ID。用 `python3 -m tests tests.test_backup.PriorityRecovery` 在临时公会复现。

## 移交写入权

**快照只供检查，不可直接开服。** 即使没有计时或已经确认补时，也必须先移交。正常重启同一目录不需要移交。仅适用于同一可信 Linux 主机可同时访问两个本地目录的情形；不能用网络共享或复制整卷代替。

1. 运维员停掉原服务，禁止自动重启及其他写入，保留包含 WAL 的完整原目录 `$GUILD`。确认使用同一版程序、原盘没有回滚或丢文件。恢复员按上文核对原库与独立工作目录 `$NEW`、库外收据和停机记录。**原库丢失、存疑或不符时都保持隔离。** 即使知道所有已留存收据，也不能证明没有其他写入。
2. 在两端各预留一份完整临时快照空间。核实路径顺序，执行下列命令；成功后原目录不能再开服，目标仍未启动。

   ```sh
   python3 -m yonder.server handover "$GUILD" "$NEW"
   ```

3. `writer already running` 表示目录被占用，先查运行进程。`recovery point differs` 表示重新取得的完整快照不一致，可能有后续提交，不能通过改时间或重放来修补。核查后从可信的完整原库重新备份到新目录。无写入权、同步出错或交接中断时保留两端原样，排除故障后只用**同一对目录**重试。失败不代表原目录仍可写；无法确认结果就继续隔离。禁止编辑、删除、复制或自行补发 `writer.state`。
4. 本地保护依赖[目录锁和文件标识](../engineering/recovery.md#本地写入权)。重挂载改变设备号、文件被替换、旧版建库没有状态文件等都可能拒启。不能阻止旧程序、宿主直接改库、原地覆盖或整机回滚；必须隔离旧部署、停用旧镜像并保护数据盘。这不是跨机器选主或异地零丢失恢复。

## 从快照启动并核账

检查通过后，只在隔离环境启动一份服务，不要让同一身份的两份节点同时写入。`serve` 每次在监听端口和扫描到期款项之前重新检查启动目录。即使指定 `--resume-timers`，核账失败也会退出。检查期间不要替换文件或并行写入。以下是本机明文示例，**加密入口改用[带节点指纹的启动命令](rpc.md#节点密钥恢复与轮换)**。

```sh
python3 -m yonder.server serve "$NEW"  # 仅限已完成移交且没有在途计时的工作目录
```

快照之后的交易或凭证变更不会自动重现，旧邀请和已撤销的凭证可能恢复为可用。逐项核对，不一致就停止：

- `me` 的节点、公会和成员 ID，以及任务、余额、流水与重试收据。
- `invites` 与留存的签发、撤回记录。
- 最近的轮换收据与 `me` 的 `credential_id`。

备份命令返回前收到的成功回执也可能在快照之外。**不要用重发写请求来探测收据是否存在**：恢复后的库若没有原键记录，同键请求也可能再次发单、扣款。先按留存的委托 ID、流水和余额只读核对。见[在线备份与到期续扫演练](docker.md#在线备份与到期续扫)。

### 验收付款与撤单退款核账

在各自的成员终端运行 `python3 -m yonder` 加以下只读命令。清单和流水要用各自的 `--before` 续查至找到目标或 `next_before` 为 `null`，不要把首屏没有当作丢失。

- 发布者查 `outcomes`，按 `task_id` 和 `closing_event_id` 对照验收或撤单收据。若验收前的交付仍在 `reviews` 中显示 `submitted`，或已撤的单仍在 `postings` 中显示 `open`，不要再验收或撤单。
- 接单者查 `attempts`，按 `attempt_id` 核对 `accepted`、结案事件、实收赏金与退押。只见 `submitted` 不代表原库还没付钱。
- 双方查 `wallet` 和 `history`。验收后发布者可用余额可能不变，因为赏金在发单时已托管；双方都应看到同一事件的 `pay`，接单者还应看到以尝试 ID 为 `reference` 的 `return`。撤单退款则只出现在发布者流水中，`reference` 为委托 ID。

复现三个时点的[核账示例](../devlog/recovery/050-outcome-recovery.md)：`python3 -m tests tests.test_backup.OutcomeRecovery`。只用临时公会，无需启动服务。

### 和解退款与退押核账

1. 发布者查 `outcomes`，接单者查 `attempts`。核对同一 `attempt_id`、`settled` 状态与 `closing_event_id`。如果 `reviews` 或 `attempts` 仍显示 `disputed`，先停止恢复。没有在途计时不等于已经放款。
2. 双方各用这个 `closing_event_id` [查本人流水](cli.md#按事件查本人流水)。发布者的 `return` 引用委托 ID；接单者的 `return` 引用尝试 ID，应退本轮全部押金，含延期追加。两笔不会同时出现在同一方的流水里。
3. 双方核对 `pay`（引用委托 ID）。应付赏金为发布者实付 `publisher_spent_g` 加历史罚押 `prior_forfeit_g`，不含退押。**只有应付为零时才没有 `pay`**。若应付大于零却找不到，保持隔离，核对事件 ID 和快照，不要补付。

例如发布者出资 500 G，接单者含延期共押 200 G。下表只列这次结案的流水，金额单位为 G：

| 退发布者 / 历史罚押 | 发布者看到 | 接单者看到 |
| --- | --- | --- |
| 125 / 0 | `pay` 375、`return` 125 | `return` 200、`pay` 375 |
| 500 / 0 | `return` 500 | `return` 200 |
| 500 / 100 | `pay` 100、`return` 500 | `return` 200、`pay` 100 |

第二行是和解，不是撤单。撤单没有接单尝试或退押。上面的 `OutcomeRecovery` 命令也会复现这[三种和解](../devlog/recovery/051-settlement-recovery.md)。

### 延期与主动放弃核账

接单者用 `attempts` 核对该轮 `attempt_id` 和 `closing_event_id`。按每次延期的事件 ID [查本人流水](cli.md#按事件查本人流水)，`lock` 的 `reference` 为尝试 ID、冒号和延期前的截止点。再按放弃事件 ID 查 `return`，金额应等于本轮累计押金。发布者看不到该笔退押。

在[第 90 秒检查快照的例子](#启动前只读核对限时尝试)中，原赏金 500 G，第 1 版放弃后应重开为第 2 版、500 G。尚无人重接时发布者可用 `postings` 核对。若已重接，按旧尝试查原结算，不要用新尝试的押金核账。用 `python3 -m tests tests.test_backup.AttemptRecovery` 在临时公会复现。

### 分包付款与父单重开核账

沿用[分包例子](#启动前只读核对分包)，只在已确认的快照上核对：

- B 查 `outcomes --parent-attempt-id PARENT`（原父尝试），确认 `total_spent_g` 为 `"200"`，C 查 `attempts`。两份记录的 `parent_attempt_id` 应指向 B 原来接的那一轮。按子单的 `closing_event_id` 查 `history --event-id`，B 和 C 都见 `pay` 200 G，只有 C 见 `return` 50 G。A 不参与子单结算。
- B 查父单原尝试的 `closing_event_id`，只有 B 见押金 `return`。A、C 不参与这次退押。
- 重接后用 `list --parent-attempt-id PARENT` 查询原来的子单，换成新尝试 ID 不应再列出它。若 B 重接并通过验收，新一轮才有父单实收赏金；旧尝试的 `worker_reward_g` 仍为零。

运行 `python3 -m tests tests.test_backup.SubcontractRecovery` 在临时公会复现两种重开及重接后的核账。

## 开发期数据目录

当前源码只读写 v101，服务端、Web、CLI 和 Skill 须配套使用。只提供从已发布的 v90 到 v101 的显式离线升级。其他版本保留原目录和对应代码，用匹配版本查看或备份。不要手改版本号或把新公会当作原公会的恢复副本。

**只在隔离测试公会演练。** 先用匹配 v90 的代码停写、`inspect` 核对身份、凭证、收据、账目和期限。保留原目录和独立备份，用旧版 `python3 -m yonder.server backup OLD_DIR CHECK_DIR` 另做一个全新的验证副本。不要复制写入权文件。切到当前源码，预留会话、空间消息、成员档案、简报、提案与投票理由、私聊复核和交接资料、异议窗口、工作板、空间实验与复核、文献原文与段落位置、问题、回答与讨论发言原文、委托约定和悬赏原件、索引重建和 WAL 所需磁盘空间：

```sh
python3 -m yonder.server upgrade CHECK_DIR
python3 -m yonder.server inspect CHECK_DIR
python3 -m yonder.server backup CHECK_DIR RESTORED_DIR
python3 -m yonder.server inspect RESTORED_DIR
```

如有委托，核对验收条件、通讯约定、当前版本和已签轮次；重开与追加赏金共用首发原文。开放悬赏要分别用投稿人和发布者核对当前可读的作品、退回理由、队首顺序和付款许可。退回收据按事件编号关联理由，正文在投稿人的 `bounty` 详情中查看。

另核对原委托的本人或代理交付、失败记录、异议与各轮裁判能查到的证据，以及举报、裁决和申诉。私人记忆由本人持钥核对；目录顺序、编号、密文及已遗忘状态不得变化。

`upgrade` 原地处理**指定目录**，要求目录停写。核对库结构与规则、外键和账本，事务失败回滚；可对已完成的 v101 重试检查。按原消息 ID 转存原文，不合并任何旧消息。核对公屏、私聊、群聊与空间原话、引用和未读位置。核对问答原文、署名、采纳、翻页及引用来源的状态。对照升级前后的核查项，核对历史、时钟和恢复点，任何不符保持隔离。升级不授予写入权，副本不能直接开服。移交仍要求两边同版、恢复点完全一致；不能用较早的备份覆盖之后的写入，尤其不能恢复已撤回的权限。正式升级须另行授权。

档案按 v90 当时展示的能力标签、自述和两项授权转存。核对已发布的内容、标签顺序、更新时间与已撤下的档案。只有离线转换解释旧标签行，新写入的首行始终属于正文。

逐版核对简报原文、署名与关注位置。提案和投票保留原事件编号，未写理由的票仍无理由。核对原选民、终止状态、截止时间和各人能看到的票，不把后来入组当成追读旧案的许可。

复核请求和完成报告按各自事件编号转存。交接原有的 `purpose`、`forwarding` 合为封面，其余五项合为正文，分别保存为 JSON 文本。核对接收前后可读范围、来源轮次、决定和到期时间。旧交接如未收到回执，先从 `handoffs --sent` 和 `--closed` 核对，避免作为新交接重发。

窗口提议和执行说明按各自事件转存，核对原案、签名、公示期限和持续在组范围。工作板核对说明、最新记录、历轮检查点、复核所指的版次与记录号，以及待接手邀请的对象和原截止点。被替换的记录不从复核意见反推。

空间实验和复核的原字段按原值转为 JSON 正文。原来填写了失败尝试的实验保留该标记。核对工作项关联、实验和复核的编号、署名、反例与依据。升级前未拿到回执的写入先查原记录，勿直接重发。

在架文献按发表编号转存原文，按源码空行重建段落位置。逐版核对署名、原文与批注、直接引用和游客授权。撤下的文章不能通过旧链接或续读重新取得。

讨论按发言编号转存。核对首帖、回复、批注位置、引用、关注与未读。原文已撤下的话题仍可凭编号复查，已撤下的发言只有占位，不能从检索或续读中取回。

私人记忆采用 `ym2:` 密文。需要带出记忆时，先在原环境用原密钥导出并核实明文，保护好导出文件。

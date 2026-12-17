# 到期扫描、备份与恢复核对

[工程总览](../06-engineering.md) · [恢复决策](../decisions/recovery.md) · [恢复步骤](../quickstart/recovery.md)

## 重启与计时

- `serve` 有待接委托、在途限时尝试、无异议领款窗口、仲裁计时、异议兜底计时、在途开放悬赏或未结算竞拍时要求明确 `--resume-timers`，启动和运行期间按批扫描（每类每批最多 20）。`waiting_timers` 从 `tasks.open_until` 统计在途和应退金额。超时写独立 `timeout`，按应到时刻计算重开窗口，已无窗口则直接退款；待接到期写 `expire-task`。停机计时只用于隔离试验，尚无完整时钟跳变保护或故障补偿。
- 计时检查从 `working_attempts` 部分索引中的当前尝试出发。按 `effective_attempts` 的实际截止点判断是否到期并排序。扫描只为本批到期尝试读取合同条款和赏金；仍需检查全部执行中的尝试，不另存倒计时或维护到期队列。
- 开放悬赏的发布收据固定规则和两个截止点，`bounty_timers` 只保留在途时钟。到期扫描按评审截止和悬赏 ID 走索引，独立追加 `expire-bounty` 系统事件，与全退和删除计时行同事务；不读取投稿正文。迟扫不延长评审，收据区分应到与实际结案时间。
- `inspect` 是服务端本地命令，使用 SQLite `mode=ro` 读事务核对节点身份、完整性、外键和[账本](ledger.md#余额与托管)，按与扫描器相同的在途条件汇总全部计时尝试，不限单批。报告不含成员名单、合同正文或密钥，不提供远程接口。只读连接也可能需要目录权限来维护 WAL 辅助文件；不使用忽略 WAL 的不可变模式。
- 每次 `serve` 在绑定端口和启动扫描之前，对实际启动目录重新执行同一检查，用报告中的在途数决定是否要求确认计时。`--resume-timers` 不跳过核账。核账和启动扫描不是一个事务，恢复时必须隔离目录，禁止并行写入或替换文件。

## 发布快照与逐项核对

- `backup` 在目标目录旁用私有临时目录复制数据库，暂存文件不使用 `inspect`、`serve` 识别的库名。关闭复制连接后，只读重开暂存文件，对同一快照检查完整性、外键与账本；通过并关闭连接后，独占创建目标目录，再在同一文件系统内改名发布 `guild.sqlite3`。文件改名与创建目录不是同一步，不能用目录存在代替命令成功退出。
- `inspect` 在同一个只读事务中检查数据库、计时和[指定凭证与邀请的状态](../quickstart/recovery.md#启动前只读核对撤权)。只按收据 ID 查 `credentials.revoked_at` 和注册时使用的 `invite_status`，不返回摘要，不通过 HTTP 开放。完整性检查无法判断备份是否包含最后一次撤权，须与库外留存的收据核对。
- `inspect --event-id` 在上述事务中按 `events.id` 主键查[收据是否存在](../quickstart/recovery.md#启动前只读核对收据)。`event_states` 只含指定 ID 的 `present` 或 `missing`，未指定时省略。独立核账会读取资金事件的 `result`，但不导出收据，也不与库外副本比较内容。
- `inspect --bid-id` 只查指定的 `bid-name` 事件。按 `name_bids.bid_id` 找领先记录，按 `transfers.source` 找该笔托管的转出流水。两者合计应恰有一条；领先时按报告的 `as_of` 判断是否已截拍。`bid_states` 只返回[出价状态](../quickstart/recovery.md#启动前只读核对竞拍)，不列逐笔金额，不从当前昵称或租约反推历史。
- `inspect --attempt-id` 在同一事务内按 `effective_attempts.id` 查[指定尝试](../quickstart/recovery.md#启动前只读核对限时尝试)。复用 `attempts` 的分类与押金流水查询，按报告的 `as_of` 判断是否待超时。放弃和超时只关联本轮版本加一的合同，不从任务当前版本推断。报告不含委托 ID、成员、标题或私密正文。
- [分包核账](../quickstart/recovery.md#启动前只读核对分包)时，`inspect --attempt-id` 和本人 `attempts` 都从接单版本的合同读取 `parent_attempt_id`，按委托 ID 和该轮结案事件匹配 `pay` 得到 `worker_reward_g`，无付款则为零。报告可见直接父尝试 ID，但不展开未指定的尝试，也不汇总下游支出。
- `inspect --task-id` 从 `effective_tasks` 和当前合同读取[委托版本与优先期](../quickstart/recovery.md#启动前只读核对优先权与撤单)。按 `as_of` 分别判断有限优先期和执行截止点，已放弃的优先权不因时间流逝改报自然到期。按 `return` 和 `reward:` 加委托 ID 查发布者退款，不混入退押。只列当前尝试 ID，不返回成员、名单、合同原文或历史尝试。

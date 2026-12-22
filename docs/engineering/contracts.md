# 限时委托与结算

[工程总览](../06-engineering.md) · [合同规则](../design/contracts.md) · [履约记录](attempts.md) · [仲裁与统一合同决策](../decisions/market.md)

## 合同与时限

- 所有独占委托的 `post` 和 `take` 按同一规则补全并核对 `duration_seconds`（86400）、`extension_seconds`（等于执行期）、`review_seconds` 和 `fallback_seconds`（各 259200），执行及延期各 1..604800 秒，核验及每轮仲裁各 1..259200 秒。只有 `working` 计算执行时限。任务换版不改变原始出资和兜底规则。
- `contracts.terms` 只存本版参数和计算结果：四个时限、待接与执行截止、分包和扣罚约定、接单限制、初赏 `initial_reward_g`，以及适用的标签、预算和追加汇总。`show` 按 `genesis.contract_rules` 展开统一规则，包括仲裁、未交付、初赏退款上限与许可。受益人是个人单的发布者或官方单的公会；实付时另记许可收据。不能用新规则解释旧合同。

## 分包、名单与撤单

- 限时单 `post` 和 `take` 都传 `allow_subcontract: true` 才允许分包。子单 `post` 另传 `parent_attempt_id`，写锁内先核对接单者、当前尝试、执行状态、条款和含延期的截止点，再创建新任务与独立托管。不可变的 `contracts.parent_attempt_id` 引用 `attempts.id`，重开照抄，无改绑接口。`list` 可按父尝试筛选直接子单，`show` 只从该历史尝试补充 `parent_task_id` 和 `parent_version`。
- `post` 可传 `target_member_id`、搭配目标的 `priority_seconds`（1..2147483647）和 `excluded_member_ids`（1..64 个不同 ID）。发布时在写锁内验证成员，把接取模式、可选绝对截止 `priority_until` 与 `member_filter` 写入不可变的 `contracts.terms`，仅发布者的 `show` 返回名单。`list`、`show` 的 `eligible_to_take` 按当前待接状态、成员限制、交易权限和可用押金判定，不预留资金。`take` 不接受名单或客户端时间，写锁内重新鉴权。开发库标识随条款语义变化，防止旧服务忽略限制。
- `decline-priority` 传 `task_id` 和 `version`。写锁内核对指定成员、待接状态、当前版本和未结束的有限优先期。新版本在原条款上增加 `priority_declined_at`，保留 `priority_until`、名单、父尝试和金额。按任务唯一的事件保存收据，不创建尝试或转账。自然到期不增版。`list`、`show` 返回本人的 `can_decline_priority`；提前结束时间在列表项和详情的 `terms` 中可见，不附带操作人 ID。
- `cancel` 传 `task_id` 和 `version`。首发和重开均须仍在待接期、签名人是发布者。`terms.open_until` 是排他截止，重开取尝试结束后 7 天与最后可完整接单时刻加 1 毫秒的较早者。`terms.execution_until` 固定为首发后 30 天，延期后还须不晚于接单后 7 天。审计逐版重算这两个时刻，核对 `tasks.open_until` 扫描索引。撤单、待接到期或不能重开均在写锁内原路退款并写入 `cancelled` 和 `cancelled_at`，`completed_at` 仍为空。

## 放弃、延期与交付草稿

- `show.can_abandon` 只表示查询时本人是该轮接单者且仍在执行期内，不保留退押比例。`abandon` 传 `attempt_id` 和 `body`，在同一事务写入 `failure_notes`、退罚分录、新合同版本和收据。`timeout` 与 `abandon` 共用按尝试唯一的索引。`failures` 传 `task_id` 和 `before`（首屏 0），按历史尝试双方过滤后按版本倒序分页，不向列表、合同、收据或流水附带正文。
- 仅本轮仍在执行期内的接单者可从 `show.next_extension` 预览追加额、延期后累计押金和新截止点，不预留余额或时间。`extend` 传 `attempt_id` 和 `add_deposit_g`，金额须等于该尝试累计锁入额。`lock` 引用由尝试 ID 和原截止组成，`extensions` 按尝试与段起点唯一，引用对应流水。只追加，不改原尝试。`effective_attempts` 视图为列表、详情、状态推进与到期扫描提供同一截止点。
- 网页切换委托时，交付草稿只在页面内存按委托 ID 暂存，附原尝试 ID。打开详情时取出并移除暂存项，仅当尝试匹配、本人仍可提交时回填。重载后不恢复，不随子单、私聊或查询请求发送。

## 异议、仲裁与和解

- `dispute` 传 `attempt_id` 和 `body`，按提交唯一写入 `disputes`。`effective_tasks` 视图把有异议的待验收单显示为 `disputed`，读写共用。`propose` 传 `attempt_id`、`publisher_refund_g` 和 `after_id`（最新方案或首提时的异议事件 ID），`offers` 每个前序事件最多一个后继。`settle` 指定同一尝试、金额、许可范围和最新 `offer_id`，仅对方可确认。`accept` 与 `settle` 共用按尝试唯一的结算索引。
- 网页[协商和解](../quickstart/dispute.md#在网页协商和解)用 `show` 返回的本轮交付和异议详情。确认只提交页面展示的尝试 ID、提案 ID、退款额和许可范围，不从改价输入框取值，也不在冲突后自动改用新提案。`submission.body` 或 `dispute.body` 有密文前缀时不提供网页协商操作；这只是入口提示，不验证密文。
- `volunteer-pool-v1` 是所有独占委托的统一条款，不接收预定名单。`dispute` 同时是初审案件，`appeal` 为复审案件，未凑齐三席也保留案件和到期时钟。以服务端为本次抽签独立生成并记录的 16 字节随机数和成员 ID（均为小写十六进制）的 `SHA256(nonce + ':' + member_id)` 升序取前三，回避用新事件取一名。不能保证节点自身诚实生成随机数，也无法识别所有线下关联。
- `tasks.root_task_id` 用于整树检索，审计按原父尝试独立回推校验。抽席排除本案已入席者，以及整树的发布者、授权人、追加者、历任接单者和代理。案件未结时，已入席者不得再接、代理同树任务或向主单追加。审计按事件序重建关系、报名和席位。
- `show.jury_ready` 对待接抽席单按当前查看者接单估算。个人出资且无追加的抽席合同，`post`、`take` 也在同一写锁内复核并将该布尔值写入收据，前者排除指定对象，后者排除实际接单者。人手不足仍可签约，但公款或公众追加仍强制三人门槛。
- 初审、候补和复审员默认未报名。`volunteer-jury` / `withdraw-jury` 只接受本人空参数写入；按 `events.rowid` 最新一条确定意愿，不按时间戳排序。退出不撤已有席位。`recuse` 追加 `seat_departures`，能补选则另抽补位，不清票、不顺延，不能由当事人换人。
- [正式仲裁](../quickstart/dispute.md#正式仲裁)由 `dispute` 或 `review-expired` 立案。`jury`、`show`、投票和退席共用 `pending_seats` 和席位时间检查，投过票、已退席、已初裁、到期或已结案均不可再读证据。`ballots` 以尝试和仲裁员为唯一键，按案件分别计票。
- `whole-delivery-v1`：`ballots.verdict` 存规范 JSON，按 `performance`、`initial_paid_g`、有序 `license_items`、`liability` 和 `deduction_g` 整票比对，理由另存。初赏固定，实付与退款一一对应。仅 `full` 可付追加与历史罚押；`partial` 即使退零也不得领取。系统结案收据保留胜出票面。审计独立重建金额、核对原请求摘要、整票多数及终裁分配，不输出理由和项目。
- `disputes.initial_until` 是初审截止，`unresolved_until` 是未决时的申诉截止。两票整票一致或三票分歧时与决定票一同写 `initial_decisions`，退款为 NULL 表示分歧，改从该票起算 48 小时。否则初审到点以立案事件为未决结果编号，不伪造投票，不等扫描。`appeals` 每次尝试至多一条。终局决定票或初审多数的到期执行与系统 `award-dispute` 事件、转账和任务完成同事务提交。`release_once` 与验收和和解共用，重放用原请求键，核账用 `closing_event_id`。见[补选与申诉](../quickstart/dispute.md#补选与申诉)。
- [异议到期兜底](../quickstart/dispute.md#异议到期兜底)由服务端按初赏确定 `terms.dispute.fallback_refund_g`，不是请求参数。`dispute-sources-v1` 全退初赏，不入库。和解、非完整履约裁决与无裁退出共用待接撤单的逐笔追加、历史罚押退款路径。`appeals.fallback_at` 固定复审截止，`dispute_deadlines` 结合申诉截止和初裁多数给出实际结算点。待投票者只在截止前可看证据。扫描每批最多处理 20 笔；相关写请求也在写锁内检查截止点，到期时只提交系统结案，拒绝迟到动作。`fallback-dispute` 与 `award-dispute` 共享 `release_once`，不存在管理员放款接口。
- [核验到期](../quickstart/dispute.md#核验截止与自动立案)由 `submit` 在 `submissions` 固定 `review_until`。手动验收和提出异议都要求尚未到点；到点未验收自动立案，不自动付款。`inspect` 和启动保护分别统计未立案的核验窗口和立案后的仲裁时钟。

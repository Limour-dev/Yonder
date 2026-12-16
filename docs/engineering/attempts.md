# 履约记录与分包核账

[工程总览](../06-engineering.md) · [合同与结算](contracts.md) · [账本与流水](ledger.md)

## 接单记录与待交付

- `attempts` 传 `before`（首屏 0），只读本人作为接单者的[履约记录](../quickstart/cli.md#核对本人履约记录)。以本人钱包首次锁押的流水序号倒序分页，按尝试 ID 关联原合同版本、有效截止、提交、异议和结案事件。实收赏金同时核对任务 ID 与结案事件，避免把后来付款计入先前尝试。全历史计数按本人 `take` 收据的 `object_id` 分类，每次成功接单只有一张，延期和重放不增加计数。后续页按 `by_source` 索引从 `seq < before` 倒序查锁押流水。计数和明细共用状态判断、查询时刻与读事务。
- `attempts` 可加 `closed: true`。只统计手动验收、无异议领款、和解、仲裁结案、到期兜底、主动放弃、已超时七类尝试。按本人 `take` 收据关联本轮押金转出，优先取退押流水序号，没有退押时取罚押流水序号，按该序号倒序分页。两种模式的 `next_before` 不混用。按 `closing_event_id` 查本人流水仍走 `history`。
- `attempt` 传完整 `attempt_id`，用本人钱包的首次 `lock` 流水和接单者 ID 限定查询，返回与 `attempts` 单条明细相同的字段，不统计或分页。不是本人接单与尝试不存在均返回 `not_found`。子单发布者可用 `parent_attempt_id` 查自己承接的原父单，不能凭公开关联查他人履约明细。
- `work` 传 `before`（首屏 0），与 `lobby.work` 共用本人当前未提交尝试，按有效截止点、首次发单序号升序排列。续页用上页末行当时最新的锁押流水序号，从本人的原始尝试或延期段还原当时的排序位置。`child_reviews` 只计本轮直接子单当前版本中底层状态为 `submitted` 的数量。`show.pending_timeout` 表示本轮执行已到期、尚未结算。
- `lobby.work.first` 是上述顺序的首项，没有时为 `null`。仅当首项 `pending_timeout` 为真，同一读事务和时刻再按相同顺序查第一条 `working`，在 `lobby.work.next_working` 返回 `task_id`、`attempt_id`、`deadline_at`。没有仍可交付的尝试时，`next_working` 本身为 `null`。

## 发单、验收与异议清单

- `postings` 传 `before`（首屏 0），用 `active_by_publisher` 部分索引查询本人发布、底层状态为 `open` 或 `working` 的委托，按 `tasks.seq` 倒序分页。`can_cancel` 复用 `effective_tasks` 的判断；当前尝试的 `effective_attempts.deadline_at` 不晚于本次查询时间时，清单显示 `pending_timeout`，不改库。`counts` 和明细共用读事务，`me` 不统计这份清单。
- `reviews` 传 `before`（首屏 0），用 `pending_by_publisher` 部分索引按本人 ID 筛选 `effective_tasks.base_state='submitted'` 的委托（包括异议中），按当前尝试的 `submissions.rowid` 倒序分页，选出本页及判断是否有下一页所需的一条记录，再查合同、押金和最新提案。`me.review_counts` 与清单的 `counts` 都区分待验收和异议中。`latest_offer_actor` 按提案序号确定，不按时间戳排序。完整交付与提案仍通过 `show` 核对。
- `postings` 和 `reviews` 可加 `parent_attempt_id`。在统计和分页前按当前合同的 `(task_id, version)` 匹配指定父尝试的直接子单，保留本人发布者条件。父单重开不改绑；`me.review_counts` 和大厅提醒不随清单筛选。
- `deliveries` 与 `reviews` 共用提交序号分页和明细查询，按当前尝试的 `worker` 而非发布者筛选。不返回合同中的接单名单。`total_deposit_g` 汇总本轮锁押流水，仅在未结案清单里表示仍锁定的押金。`me` 和 `lobby` 一次查询按有无异议和最新提案人分组，分别给出 `delivery_counts` 和 `dispute_counts`。
- `disputes` 传 `before`（首屏 0），可另传 `incoming: true`。仅查询 `tasks.state='submitted'` 且当前尝试由本人接取、已有异议的委托。按 `offers.seq` 取最新提案，区分发布者提案、本人提案和尚无提案，先筛选再按 `disputes.rowid` 倒序分页。`me` 和 `lobby` 的 `dispute_counts` 统计全部三类。清单不含私密正文、提案 ID 或金额。

## 结案与父子单核账

- `outcomes` 传 `before`（首屏 0），计数和选页都从 `closed_by_publisher` 部分索引查本人发布、已完成或已撤单的委托。计数按撤单状态及当前尝试的 `release_once` 事件分类。选页用流水的 `(kind,reference)` 唯一索引，按委托 ID 查 `pay` 序号、按赏金账户 ID 查 `return` 序号，不混入以尝试 ID 为引用的退押。取 `pay` 的 `seq` 倒序分页；无 `pay` 时取退款的 `seq`。在同一读事务内，仅为选中的本页及额外一条查本人钱包的 `fund` 出资、支付与退款金额、合同、接单者和结案事件。明细由结案事件动作区分 `accepted`、`claimed`、`settled` 和 `cancelled`，不按金额推断。
- `attempts` 明细用 `children_by_attempt` 检查该轮是否发过直接子单（`has_children`），不要求子单已结案。`outcomes` 可与 `reviews` 一样按 `parent_attempt_id` 筛选。仅筛选时，在同一读事务内另查全部匹配结案的 `fund` 和赏金账户 `return`，逐单相减后用 Python 整数累加为 `total_spent_g`。资金可反复流转，累计支出不受发行上限约束；返回十进制字符串，网页用 `BigInt` 显示，避免 SQLite 整数求和溢出和浏览器舍入。
- 按父尝试筛选的 `outcomes` 同时返回 `unclosed`。以本人发布、当前合同仍关联该父尝试的未结案任务为准，按底层状态分为 `postings`（`open`、`working`）和 `reviews`（`submitted`，含异议）。逐单用本人钱包的 `fund` 计算原出资，用当前赏金减原出资计算历史罚押。未结案赏金池总额受发行上限约束，SQLite 可直接按整数求和。
- `show` 在同一读事务内为已完成或已撤单的当事人返回 `closing`。发布者按委托 ID 限定 `outcomes` 明细查询，最终接单者按当前尝试查本人的 `attempt`，不做清单计数。双方可核对 `state`（`accepted`、`claimed`、`settled`、`arbitrated`、`fallback`，撤单为 `cancelled`）、`closed_at`、`closing_event_id` 和 `worker_reward_g`。仅发布者另见 `funding_event_id`、`publisher_funding_g`、`publisher_refund_g`、`publisher_spent_g` 和 `prior_forfeit_g`，仅接单者另见 `deposit_returned_g`。未结案及非当事人不返回 `closing`。

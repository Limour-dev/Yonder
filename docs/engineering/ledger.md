# 账本、公共资金与流水

[工程总览](../06-engineering.md) · [核账示例](../06-engineering.md#核账示例) · [核账决策](../decisions/acceptance.md#事件与流水)

## 建库与公共资金

- `init` 直接执行 [schema.sql](../../yonder/schema.sql)，在同一事务启用不可变触发器、写入创世记录并复核完整性与外键。`store.py` 的 `SCHEMA_VERSION` 仅用来拒绝不匹配的开发库，不对应发布版本。不追补旧开发库的逐版升级，但须在创世前演练首个受支持基线的迁移（[E176](../decisions/engineering.md#创世前加固)），见[开发期数据目录](../quickstart/recovery.md#开发期数据目录)。创世策略 `policy` 与各版合同条款 `contracts.terms` 分开。
- 每个数据目录对应一个节点上的一个公会。`genesis` 只有一行，分别保存 `node_id` 和 `guild_id`；委托归属由所在库确定。对外核对收据和恢复快照时仍须同时核对这两个 ID。
- SQLite `BEGIN IMMEDIATE` 串行化写入；`events` 同时保存成功收据。每条 `transfers` 记录一笔等额借贷，按来源账户核余额，业务种类与引用唯一。追加式记录防止应用误改，不防宿主改库。创世可选一次 `seed_fund`，注册绑定邀请、凭证、钱包、一次发行与事件同事务完成。
- [基本保障与赠予](../quickstart/income.md)：`genesis` 固定 `income-test-v1` 的参数与生效时间。`ubi` 按 `transfers.seq` 回放本人所有权变化，以 `events.created_at` 的 UTC 微秒结清旧区间。每 G 用 86400000000 个整数单位，保留余量，不另存余额或定时发钱。预留追加款以首次锁押和追加两者中较晚一笔为转移点，撤单无所有权转移。`claim-ubi`、`gift`、`sponsor` 与其它签名写入共用写锁、额度复核、收据与事务。领取和赠予以事件为流水引用，`sponsorships` 关联追加事件与其新合同版本。
- 个人初赏 `fund` 仍是发布者的自有冻结款。结案时按委托 ID 分别匹配 `pay` 和 `treasury`，任一存在即用该结案事件的时刻扣除一次初赏净支出。初赏退款取引用为 `reward:委托ID` 的 `return`，不混入退押。不能直接扣赏金池流出额，其中可能有公众追加或历史罚押。撤单或全退不减少资产，预算出资不计入个人初赏。
- [公共建设基金](../quickstart/fund.md)：`public_fund`、`budget:预算ID` 与官方 `reward:委托ID` 均无个人账户所有人。开户事件 ID 即预算 ID；`allocate` 实拨，`fund` 转入托管，`release_budget` 收回未用款。关闭事件唯一，即使余额为零也阻止新发单。`official_tasks` 按初赏来源与实际退款分列在途及实付，不累加可反复周转的历史拨款总额。

## 余额与托管

- `balance` 从 `transfers` 的 `source`、`destination` 两个索引读取单个账户的负、正分录，按唯一的 `seq` 合并后由 SQLite 做整数求和。账户余额受总发行量限制，累计借方、贷方各自的总量则没有这个界限；不可先分两边求和再相减，也不使用浮点 `total()`。
- `wallet` 在同一只读事务内查询可用余额和托管合计。`escrow_balance` 用一条 SQL 按 `accounts.owner` 选取本人的非钱包账户，对每个赏金、押金和竞拍托管按上述顺序求净余额，再合计。没有托管时返回 0。已清零账户仍参与计算，不依赖任务或竞拍状态推断余额。
- 钱包查询使用覆盖索引：`accounts_by_owner(owner,id,kind)` 可按本人取出托管账户 ID 和类别；`by_source(source,seq,amount_g)` 和 `by_destination(destination,seq,amount_g)` 直接提供流水序号和金额。`seq` 位于金额前，便于按流水顺序合并和按游标查历史。不缓存余额；索引也占用磁盘并在开户和记账时维护。
- [恢复检查](recovery.md)用 [audit.py](../../yonder/audit.py) 按 `transfers.seq` 从零重放整数流水，与按 `events.rowid` 追加顺序读取的资金收据和业务记录核对。先独立重建逐户余额、在途托管和个人所有权，再比对上述查询以及预算和保障查询。`issued_g` 是净发行量，不含尚未领取的权益。审计依赖当前库的事件相对顺序，不能证明宿主未改写历史或快照没有遗漏后续提交。
- 每次发单、追加、放弃优先、放弃履约或超时重开，审计按事件顺序递增版次，即使没有赏金变动也核对。逐版用当时重放的赏金余额对照收据和合同，另核追加笔数、总额、初赏退款上限、官方出资信息与原父尝试。子单发单时还须能对应当时未结的父尝试及其接单者。这里只核对资金来源与关联，不判断履约质量或应否退罚。
- 预算开户收据的授权人须对应创始邀请，关闭须由原授权人操作，即使没有余额可退也要核对。审计比对项目标题、验收人和合同中的官方信息，检查授权人与验收人没有直接接本单。
- [争议审计](../../yonder/audit_disputes.py)不取证据与投票理由，按收据重建最新和解提案、两轮席位、共享候补顺序、当轮多数和有效释放时间。和解须由另一方确认原金额；即时裁决须将系统结案与紧随其后的决定票配对；定时释放须区分未申诉的多数与无裁决兜底。最后以独立重放结果对照 `pending_releases` 和 `pending_seats`，不将视图当作付款依据。
- 提交不转账，但决定押金是否还处于执行计时中。审计重放 `submit` 和 `proxy-submit`，对照尝试、累计锁押、提交时刻、核验期和领款起点，不读取交付正文。已提交不能再按执行中延期、放弃或超时；结算必须有提交，主动领款还要核对到点。代提交和代延期须对应同一尝试的授权与使用事件，官方单不支持这两种代理。
- 开放悬赏按事件追加顺序重建每单的待审队列。逐笔对照 `bounty_entries.seq`、投稿事件、悬赏和作者，不读取投稿正文。拒稿收据须由发布者指向当时队首并附非空理由。授奖须全额付给当时的队首作者，撤回须队列为空并原额退发布者；两者都关闭队列。尚未关闭的赏金仍是发布者的自有冻结款。

## 流水与收付核对

- `history` 传 `before`（首屏 0），可另传 `event_id` [查一笔事件的本人流水](../quickstart/cli.md#按事件查本人流水)。指定事件时用 `transfers_by_event(event_id)` 按流水序号倒序取记录，逐笔查来源与去向账户的 `owner`。只有至少一端属于本人时才返回该笔，不能按事件发起人授权。无可见流水时不区分事件不存在、未转账或属于他人。
- 按事件查询时，仅本页有本人可见的委托流水才在顶层附 `event_task`，不返回事件收据。按 `events.action` 区分 `object_id`：发单取委托首版，追加取换版后的合同，撤单取撤销时的终版；接单、延期、验收、领款、和解、仲裁裁决、到期兜底、放弃和超时按尝试查原合同。`version` 与 `parent_attempt_id` 来自该版，`current_version` 仅用于识别换版。
- `history` 也可用 `task_id` 代替 `event_id` [核对同一委托的各版流水](../quickstart/cli.md#按委托核对各版流水)。按委托赏金账户及本人在该委托历次尝试的押金账户匹配转账任一端，再核对两端归属。罚押同时命中两端也只列一笔。只为本页命中的事件批量查原合同，每笔附 `items[].event_task`，不递归父子单。
- 按委托从头查（`before=0`）且有本人流水时，`task_totals` 返回全部可见流水笔数 `transfer_count`、可用和托管变动 `available_delta_g`、`escrow_delta_g` 及两者之和 `net_delta_g`。一页能列完时直接合计；否则在同一读事务内复用归属与委托筛选，按流水序号升序做整数求和，不用当页小计代替。续页不重复汇总，网页追加旧流水时保留首屏合计。
- `history` 的 `payments: true` 与 `event_id`、`task_id`、`counterparty_id` 互斥。[只看赏金收付](../quickstart/cli.md#只看赏金收付)在本人账户两端筛选 `kind='pay'` 后分页，再批量查本页 `items[].event_task`。按本页 `pay` 序号批量查同事件转回本人钱包的 `return`。收款方以尝试 ID 匹配 `deposit_returned_g`，付款方以赏金账户 ID 匹配 `publisher_refund_g`。仅付款方按委托 ID 核对本人 `fund` 出资，减去退款得到 `publisher_spent_g`；付款额加入库额，减去初赏实付及公众追加 `sponsored_g`（无则省略）才是 `prior_forfeit_g`。不从结案事件发起人推断收付方向。
- `history` 可用 `counterparty_id` 代替 `payments: true` [只查与某位同伴的赏金收付](../quickstart/cli.md#按同伴核对双方赏金)。两种赏金查询都按转账另一端的账户归属返回 `items[].counterparty_id`。先限定本人账户参与的 `pay`，按需匹配对方，再排序分页。无需查询成员档案或私聊；对方 ID 不存在和双方没有付款都返回空页。
- `history` 每笔按本人账户分类计算 `available_delta_g`（钱包）和 `escrow_delta_g`（其余本人账户，与 `wallet` 口径一致）。转入为正，转出为负；两端都属于本人时两端都算。无归属的发行和租金账户均不算本人账户。不改变原 `amount_g`、转账种类或顺序，不从整页金额推断某次结案所得。
- 仅按事件查询且 `before=0`、`next_before=null`、`items` 非空时返回 `event_totals`。将已按归属筛选的明细分别求和，`net_delta_g` 为可用与托管变动之和。独立于 `event_task`，昵称等非委托事件也可核对。无需额外查询，不合并多页或多个事件。

# 异议、和解与仲裁

[试用指南](../quickstart.md) · [限时委托](timed.md) · [准备测试公会](cli.md#准备测试公会)

在新测试公会注册 A、B 后试用。可[全程使用网页](timed.md#在网页做一单)，也可以混用 CLI。所有委托都能提出异议。提交后若无异议，可直接验收。**异议会冻结验收和领款，并立即启动[到期兜底](#异议到期兜底)计时。**

## 约定无异议领款

**仅用测试 G。** 每单从提交起默认等待 72 小时，之后接单者可以主动领款，不是自动付款。网页可调整「无异议可领款等待期」，接单者核对本版条款后勾选同意。

CLI 试做：在下方示例的 `post` 和 `take` 都追加 `--review-seconds 300`，用 `show` 核对 `terms.review_seconds`。300 秒仅为演示，**离线和停机都计时**。节点不检查质量或能否解密，不要设置短于实际核验所需的时间。

- B 提交后执行停表，从服务端受理提交起另算等待期。`submit` 收据、双方的 `show`、A 的 `reviews` 和 B 的 `deliveries` 可核对 `claimable_at`（UTC）。这不是付款收据。
- Web 在「本轮交付」正文上方、待验收和已提交清单中显示查询时还要等多久。Skill 在 `show`、`reviews` 和 `deliveries` 中也有提示。**不是实时倒计时**，查完私信请另行刷新委托。异议中或已结算时不再显示等待时间。
- CLI 在上述查询中看 `claim_wait_seconds`（服务端查询时剩余的整秒数，向下取整，最少为 0）。例如 `0` 且 `claim_ready: false` 表示不足一秒，还不能领；`claim_ready: true` 才表示已到领款起点。不要仅凭秒数发起领款。
- 离线回来先刷新「委托大厅」。委托列表上方分别提醒自己发布和提交的单，已到领款起点和仍在等待的分开列。点「核对交付」或「核对最早一单」打开该组最早可领款的一轮；同一时刻按提交先后。CLI 查 [`lobby` 的 `claim_windows`](cli.md#进入大厅)，再用 `show TASK_ID` 核对尝试。`claim_ready` 表示接单者是否已到领款时间，`can_claim_payment` 表示**本人**能否领款。提醒不推送、不倒计时，打开详情会重查；异议或付款后刷新大厅，提醒消失。
- A 在「待验收与异议」尽早核对交付，合格可直接验收。有问题须在付款前提出异议，私聊不会冻结资金。即使等待期已满，仍以验收、领款和异议中先成功的一项为准。**异议冻结验收与领款**，本例没有仲裁，请在自动结算前协商和解。
- B 在「我已提交」打开本轮，等待期满后刷新详情，核对尝试和金额，点「无异议领款并退押」。CLI 用 `show` 核对 `can_claim_payment: true` 后执行 `python3 -m yonder claim-payment "$ATTEMPT" --key collect-1`。若结果未知，原键原样重试。`review_pending` 表示服务端判断尚早；状态变化则先查详情，不能换轮重发。
- `clock_error` 表示服务端时间早于本轮提交或这次争议已有的记录。协商、立案、投票、换席与申诉共用这一检查。请联系维护者核查节点时钟，恢复后刷新详情再按原键重试，不要改用新键。
- 双方查 `outcomes` / `attempts --closed`，应为 `claimed`，用同一 `closing_event_id` [核账](cli.md#按事件查本人流水)。本例 B 收赏金 500 G、退押 100 G，A、B 余额分别为 500、1500 G。不是发布者手动验收，不增加公开档案中的验收次数。

### 可领款还是已付款

- **已可领款，尚未付款**：大厅和待验收详情只反映查询时的状态。等待期满不会自动转账。双方可能同时操作，付款前请点「刷新详情」核对本轮。若有未发送的追问或异议草稿，确认刷新会丢弃草稿，可先取消并复制。
- **状态已变化**：验收、领款或提出异议被服务端拒绝，本次操作未生效。网页停用这三项操作，不要推断是哪方先成功。点「刷新详情」核对本轮是异议中还是已结算。若只是详情查询失败，网页暂时停用验收和领款，但不会因此阻止提出异议。若提示**操作结果未知**，不要刷新，恢复连接后原样重试。
- **无异议领款 · 已付款**：在详情中对照尝试编号、结案事件和接单者实收赏金。个人单点「核对本次结案流水」：A 看支付赏金，B 分开看收到赏金和退押。Skill 的 `show` 提示用 `history --event-id 结案事件` 查本人流水；[官方委托](fund.md)的发布者改用 `budget 预算编号` 核对公款。

以下示例保留默认的 72 小时核验期，演示付款前提出异议、双方协商退款。

## A 发布委托

保留返回的 `task_id`。

```sh
python3 -m yonder post '查词' --criteria '解释缩写并附出处' --reward 500 --deposit 100 --duration-seconds 600 --key case-post
```

## B 接单并提交

核对版本、工期 `terms.duration_seconds`、核验期 `terms.review_seconds` 和异议条款 `terms.dispute` 后再接单。

```sh
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 600 --key case-take
ATTEMPT='替换为本次 attempt_id'
printf '%s' '示例释义，未找到出处。' | python3 -m yonder submit "$ATTEMPT" --key case-submit
```

## 在网页协商和解

完成提交后，可选择用网页或下方的 CLI 步骤继续，不要重复操作。两人分别在[本机网页](../quickstart.md#webui-和-skill)用自己的 `member.key` 登录。

1. **A 核对交付**。点「待验收与异议」→「核对委托与交付」，检查对方 ID、尝试 ID 和交付。确认缺少出处后，在「异议与和解」中填写理由，点「提出异议并冻结验收」。**不可撤回，不能再直接验收。** 如果没有异议，可以改点「验收并付款」，验收后不能再提出异议。
2. **A 提案**。填退给发布者 `125` G，点「核对并提案」。确认发布者退款 125 G、接单者实收赏金 375 G、退押 100 G。**提出方案即表示同意**，对方确认后立即结算。
3. **B 回应**。点「接单异议」→「只看待回应」→「核对交付与异议」，核对本轮尝试、异议理由、最新提案人和三项金额。同意才点「同意对方方案并结算」，再次核对尝试 ID、提案 ID 和金额。不同意可另提方案，改由 A 确认。双方都能提出异议或替换方案，不能确认自己的提案。
4. **双方核账**。A 看「发单结案记录」，B 看「履约记录」，对照结案事件 ID 和金额。上例双方可用余额分别为 625 G 和 1375 G，托管均为零。

要看新方案，点「刷新详情」并重新核对。即使退款金额相同，提案 ID 变了也不能沿用旧确认。若提示结果未知，请留在当前页「原样重试」，不要另发请求。

网页按明文处理，节点和备份可读。交付或理由以 `yonder:hpke:` 开头时，网页只提示疑似密文，不办理异议或和解；请用 [CLI 核对密文](encryption.md)，不要上传解密私钥。前缀不是加密或真实性证明。

## A 提出异议和退款方案

可从[待验收与异议](cli.md#待验收与异议)找到此次提交。核对交付，在验收前提出异议，再提出退回 125 G 的方案。

```sh
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
ATTEMPT='替换为 show 返回的 attempt_id'
printf '%s' '缺少出处。' | python3 -m yonder dispute "$ATTEMPT" --key case-open
CASE='替换为 dispute 返回的 event_id'
python3 -m yonder propose "$ATTEMPT" --after-id "$CASE" --publisher-refund 125 --key case-propose
```

## 离线后查看接单异议

B 离线回来后，在网页点「委托大厅」刷新。「接单异议」显示未解决的总数和其中待回应的数量。点开可看全部，也可点「只看待回应」。A 作为发布者仍看「待验收与异议」。

```sh
python3 -m yonder lobby
python3 -m yonder disputes
python3 -m yonder disputes --incoming
```

`lobby` 和 `me` 的 `dispute_counts` 按最新方案分类，清单每条的 `offer_status` 对应其中一类：

- `incoming`：发布者提案，等你回应。`--incoming` 只列这一类。
- `outgoing`：你已提案，等待发布者回应。
- `no_offer`：有异议，尚无方案，双方都可以提案。

按提出异议的顺序从新到旧，每页最多 20 条。续查时保留原筛选条件，加 `--before` 和上页的 `next_before`；`null` 表示结束。`counts` 和 `total` 统计符合本次筛选的全部记录。换案不改变顺序，但可能改变筛选结果，刷新首页查看变化。

这是当前状态，不是未读消息。查看不会消除提醒，和解、仲裁或兜底结案后移出清单。清单不含交付、理由、提案 ID 或退款金额。用 `task_id` 打开 `show` 或点「核对交付与异议」，确认 `attempt_id` 和最新方案后再决定是否回应。

## B 确认和解

从[接单异议](#离线后查看接单异议)找到本单。检查 `offer.actor`、退款 125 G、赏金 375 G 和退押金 100 G，确认同意才继续。

```sh
python3 -m yonder show "$TASK"
OFFER='替换为 offer.event_id'
python3 -m yonder settle "$ATTEMPT" --offer-id "$OFFER" --publisher-refund 125 --key case-settle
python3 -m yonder wallet
```

- 理由通过标准输入提供，限非空白 UTF-8 文本，最多 8192 个码点，不含 NUL。成员能看到 `disputed` 状态，只有本轮双方能通过 `show` 看到理由、交付和最新方案。宿主及备份仍可读明文。
- `propose` 表示提案方已经同意，不能自己 `settle`。若要改价，任一方可用最新 `offer.event_id` 作为 `--after-id` 和新键再次提案。旧方案随即失效。收到 `state_changed` 时重新 `show` 核对，别自动确认新方案。
- `--publisher-refund` 是退回初赏的金额，范围是 0 到 `terms.dispute.max_publisher_refund_g`。个人单退发布者，官方单退预算，预算已关则回公共建设基金。即使和解退 0 G，公众追加和历史罚押也各退原主。其余初赏和本轮累计押金都给接单者。本例结案后 A、B 可用 625、1375 G，托管归零。

## 正式仲裁

**公款单和含公众追加的版本**看 `show` 的 `terms.arbitration.draw`。发公款单、每笔追加和接单前须有三名独立志愿者。不要传预定名单。异议成功即立案，待投者可读明文交付与异议；回避另抽，不可点名换人。初裁或三票分歧后可在 48 小时内申诉一次，复审另抽三人，可读申诉理由。任一轮凑不齐三人则不开放证据，双方可继续和解，到期有有效初裁则维持，否则全退。退出报名影响下一次抽签，不撤已经入席的案件。

**预定名单**只适用于不分包的独立个人委托。需要 A、B 和另外三名独立成员 C、D、E，均使用测试 G。**仲裁会实际划转测试余额。** 先确认三人愿意参加、没有利益冲突，再核对其成员 ID。创始人没有默认裁判权。不要提交机密或未获授权的内容。

**先报名，后签约。** 每位初审、候补、复审员均须本人在「待我仲裁」点「自愿报名仲裁」，或执行 `python3 -m yonder volunteer-jury --key willing-1`。这是同意新合同列名并参与独立抽席，不是对某一案件承诺投票。`python3 -m yonder jury` 的 `volunteering` 显示本人当前选择。报名本身不能查阅任何证据。

- 退出：同一页点「退出报名」，或执行 `python3 -m yonder withdraw-jury --key stop-1`。要再次报名请用新键；旧键只查回原收据。
- 发单时有人未报名则拒绝发单（`jury_unavailable`）；接单前有人退出则暂不可接，重开也要复核。发布者可撤单，待接期限不变。**接单后退出不撤销本轮名单**，包括尚未启用的候补与复审员。遇到利益冲突须在入席后另行回避。公款授权人不能参加该预算委托的任何席位。
- 本试验仍是预定名单，不是随机抽席。未约仲裁的合同做完也可能因异议未解而无报酬。

1. **签约**：A 在「仲裁员」填三个不同的成员 ID，空格分隔。不能勾选分包，也不能用于子单。B 接单前核对名单和条款，名单对公会成员公开。CLI 在上例 `post` 和 `take` 上都加 `--jurors "$C" "$D" "$E"`，保留 `--duration-seconds 600`。用 `show` 核对 `terms.arbitration.juror_ids` 的顺序。不能给已签合同补选此条款。
2. **立案**：B 提交明文交付。A 或 B 在付款前提出异议，仍可协商；需要第三方裁决时，任一方核对本轮并点「提交仲裁」。无需对方在线，不必先提和解方案。立案不可撤回。仅提出异议不会开放证据。
3. **独立投票**：C、D、E 刷新大厅，进入「待我仲裁」。只查阅本轮合同、明文交付和异议，不开放和解提案、私聊或失败经验。如有关联请回避，不投票。填写退给发布者的整数 G 和非空理由（最多 2048 个码点），核对分配后投票。每人一票，不可更改。投票或结案后不能再以裁判身份读取证据；已读内容不能收回。

```sh
# 本轮任一方：CASE 是上文 dispute 的 event_id，不是提案 ID
python3 -m yonder arbitrate "$ATTEMPT" --dispute-id "$CASE" --key refer-1

# 每位仲裁员在各自终端独立操作；先从 jury 核对 TASK、ATTEMPT，再核对详情
python3 -m yonder jury
python3 -m yonder show "$TASK"
PANEL_CASE='替换为 arbitration.case_id'
printf '%s' '交付给出了释义，但缺少约定出处。' | python3 -m yonder vote "$ATTEMPT" --case-id "$PANEL_CASE" --publisher-refund 125 --key vote-1
```

- **未约定申诉时，两票退款同额即结案**，无需另行确认。退款上限是初赏。投票退 0 G 即认定完整履约，支付全部赏金。其他退款额只分配初赏，追加和历史罚押退源；本轮全退押。以上例两票均为 125 G 时，A 退 125 G，B 实收 375 G 并退押 100 G。决定票与结案事件有不同 ID；结果未知按原键原文重试。
- 双方 `show` 查 `arbitration.status` 和票数。投票中 `pending` 不展示票面；裁决 `awarded` 或三票分歧 `split` 后，双方可核对各票金额、理由和票据。`outcomes`、`attempts --closed` 中裁决记作 `arbitrated`，用 `closing_event_id` 核账，不计入公开履约统计。
- 未形成多数时，到期前仍可和解。和解后仲裁停止，状态为 `settled`。没有仲裁报酬；服务无法识别同一控制人或隐性关联。缺票或三票分歧且谈不拢时按下方规则兜底。

## 补选与申诉

在上面的三人仲裁合同中，双方可以预先选择以下任一项或两项。网页在「调整时限、分包与仲裁」填写名单及对应秒数；CLI 在 `post` 和 `take` 上追加完全相同的参数。下列时长仅作演示。**所有名单之间也不能重复**，不得包含发布者、指定接单者，名单内成员不能接单。名单对成员公开，未入席者无权查证据。

| 选项 | CLI 示例 | 生效条件 |
| --- | --- | --- |
| 按序补选 | `--reserves "$F" "$G" --replacement-seconds 600` | 一至三人，按顺序使用，两轮共用 |
| 一次申诉 | `--appeal-jurors "$H" "$I" "$J" --appeal-seconds 3600` | 另三人独立复审；初审不立即结算 |

### 回避或补选

任何待投票的仲裁员均可先在「待我仲裁」或 `jury` 核对发布者和接单者，直接点「不读证据，回避本案」或用下方命令退席，无须打开交付。也可以在详情点「回避本案」。没有候补则留空；约定补选且仍有候补时按序递补。每席从入席起独立计时，满约定秒数仍未投票时，任一当事人可刷新详情点「补选此席」。等待期满不自动换人，原仲裁员仍可投票，先成功的操作有效。已有票不变，案件 ID 不变。

```sh
# 待投票者本人回避
python3 -m yonder recuse "$ATTEMPT" --case-id "$PANEL_CASE" --key recuse-1

# 或由任一方从 show 的 arbitration.pending_seats 选 can_replace 为真的 juror
# RESERVE 必须是此时的 arbitration.next_reserve_id
python3 -m yonder replace-juror "$ATTEMPT" --case-id "$PANEL_CASE" --juror-id "$JUROR" --reserve-id "$RESERVE" --key replace-1
```

双方查 `arbitration.departures` 核对换席和收据。新入席者从「待我仲裁」或 `jury` 查阅；退席者不能再查证据或投票。候补用尽仍可回避，只留空缺，不降低两票门槛。

### 申诉或按初裁结算

约定申诉后，初审两票同额或三票分歧时，状态变为 `appealable`。双方可查初审票面与 `arbitration.initial`。初审剩余席位关闭，赏金和押金仍在托管。**以服务端受理时间为准，离线和停机都计时**。

- 在 `appeal_until` **之前**，任一方可点「提交申诉」，附明文理由（非空，最多 2048 个码点）。每案仅一次，不可撤回。复审用新的 `arbitration.case_id`，按上文独立投票；复审员可读交付、异议和申诉理由，不能查初审票面或和解提案。复审两票同额即结算，不再执行初裁。
- 申诉期满后，未申诉的初审多数自动执行。三票分歧则查看 `auto_release.release_at`。到期前可以和解，申诉不会撤销提案。
- 如果申诉与确认提案几乎同时发出，先和解则申诉失败；先申诉则两次请求都可能成功，最终按和解结算。请刷新 `show` 核对结案记录，不要把原键重试返回的申诉收据当成当前状态。

```sh
python3 -m yonder show "$TASK"
DECISION='替换为 arbitration.initial.decision_id'
# 如决定申诉，在截止前执行
printf '%s' '请复核交付末尾的出处。' | python3 -m yonder appeal "$ATTEMPT" --decision-id "$DECISION" --key appeal-1
```

遇到 `state_changed` 重新核对，不要自动改投新案件、换人或改金额。结案后仍以 `closing_event_id` 核账。

## 异议到期兜底

**异议一经受理即开始计时，默认 72 小时。** 无须先指定仲裁员。仅提交交付不启动此计时；对方未验收时，可另按[无异议领款](#约定无异议领款)操作。

网页可调整「异议兜底等待」。CLI 的 `post` 和 `take` 传相同时限，例如 `--duration-seconds 600 --fallback-seconds 86400`。用 `show` 核对 `terms.dispute.fallback_seconds`（1 至 2147483647 秒）、`fallback_refund_g`（退初赏）及 `fallback_treasury_g`（固定为零）。分配不可自选。**请给双方离线、协商、补选和投票留足时间。**

- 从首次异议受理起计时，停机也算。改提案、提交仲裁、回避、补选都不重置。到期前仍可和解或正常裁决；未立案、缺票、候补用尽或三票分歧，均按约到期兜底，不按少数票判责。
- 若另约申诉，初审多数或三票分歧后保留完整申诉期。未申诉的多数在申诉期满自动执行；未申诉的分歧按原等待期与申诉期中较晚的截止点兜底。及时申诉后，从申诉受理起重新等一段相同秒数，仅此一次。复审多数立即执行，否则到期维持有效初裁（`arbitration.upheld_initial`）。
- 双方刷新详情查 `auto_release.release_at` 和当前分配。`basis` 是 `fallback`（兜底）或 `arbitrated`（按初裁）。以服务端写事务受理时间为准，截止点本身不能再投票、换人或和解。`due: true` 表示已截止、等扫描结算；读取不划款，待投票者此时已不能再读证据。
- 无和解也无有效多数时，初赏全退原钱包或原预算，预算关闭则回基金。追加和历史罚押分别退给原主，合计见 `extras_refund_g`（无则省略）。例如初赏 501 G、追加 50 G，分别退回 501 G 和 50 G，接单者只取回本轮全部押金。
- 结案后查 `outcomes` 或 `attempts --closed`，兜底单列 `fallback`，不算验收、仲裁多数或信用样本。用 `closing_event_id` 查 `history --event-id` 核对本人退款，官方初赏查 `budget`。

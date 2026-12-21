# 异议、和解与仲裁

[试用指南](../quickstart.md) · [限时委托](timed.md) · [准备测试公会](cli.md#准备测试公会)

在新测试公会注册 A、B 后试用。双方可[在网页履约](timed.md#在网页做一单)，仲裁员使用本人 CLI。仅用测试 G。

## 核验截止与自动立案

独占单从提交起默认、最多核验 72 小时。截止前发布者可验收付款，任一方可正式提出异议。**异议立即立案；到期未验收也自动立案。不以沉默付款。** 立案冻结验收并启动[兜底计时](#异议到期兜底)。

CLI 试做：在下方示例的 `post` 和 `take` 都追加 `--review-seconds 300`，用 `show` 核对 `terms.review_seconds`。300 秒仅为演示，**个人离线照计，核实停机顺延**。节点不检查质量或能否解密，不要设置短于实际核验所需的时间。

- B 提交后执行停表，从服务端受理提交起另算等待期。`submit` 收据、双方的 `show`、A 的 `reviews` 和 B 的 `deliveries` 可核对 `review_until`（UTC）。这不是付款收据。
- Web 在「本轮交付」正文上方、待验收和已提交清单中显示查询时还要等多久。Skill 在 `show`、`reviews` 和 `deliveries` 中也有提示。**不是实时倒计时**，查完私信请另行刷新委托。异议中或已结算时不再显示等待时间。
- `review_seconds_left` 向下取整，`0` 且 `review_expired: false` 表示不足一秒，还未到期。以服务端受理时间为准，到点即关闭验收与异议，不等扫描。
- 大厅提醒和 [`lobby` 的 `review_windows`](cli.md#进入大厅) 分组列出最早截止的交付。`ready` 是到期等待立案，`upcoming` 仍可核验。只读查询不立案，迟扫不延长仲裁期限。
- 正式异议需用 `dispute`，私聊不冻结资金。核验到期系统立案的 `dispute.actor` 为空，不是任何一方拒收。若只有 A 和 B，无法组成裁判席，请在自动结算前协商和解。
- `clock_error` 表示服务端时间早于本轮提交或这次争议已有的记录。协商、立案、投票、换席与申诉共用这一检查。请联系维护者核查节点时钟，恢复后刷新详情再按原键重试，不要改用新键。

### 核对是否已付款

- 状态变化时刷新本轮，核对是异议中还是已结算。若只是查询失败，网页暂时停用验收，不阻止提出异议。操作结果未知时，恢复连接后原键原样重试，不要换轮重发。
- `outcomes` / `attempts --closed` 查 `closing_event_id`，用 `history --event-id 结案事件` [核账](cli.md#按事件查本人流水)，分别查赏金和退押。[官方委托](fund.md)的发布者用 `budget 预算编号` 核对公款。
- 查双方 `show` 顶层的 `license`，核对 `event_id` 与结案付款事件一致，检查本轮 `attempt_id`、版本、受益人、依据 `basis` 和生效时间 `effective_at`。`terms.license_rule` 是条款，不是已获许可。付款前仅可核验与举证。全退无许可；看过的明文无法收回。
- 个人单和自筹子单的受益人是本层发布者。当前公款单以本公会 `guild_id` 为受益人，验收人、授权人和成员个人不因此获权。手动验收和完整履约终裁实付覆盖整份交付；和解及部分履约只授 `license.license_items` 列项。均为非独占使用权，不含公开、买断或向上游转授。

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

完成提交后，两人分别在[本机网页](../quickstart.md#webui-和-skill)用自己的 `member.key` 登录。网页可提异议和确认对方方案，提出或替换方案用[本人 CLI](cli.md#直连-https)，不要重新注册。

1. **A 核对交付**。点「待验收与异议」→「核对委托与交付」，检查对方 ID、尝试 ID 和交付。确认缺少出处后，在「异议与和解」中填写理由，点「提出异议并冻结验收」。**不可撤回，不能再直接验收。** 如果没有异议，可以改点「验收并付款」，验收后不能再提出异议。
2. **A 用 CLI 提案**。在网页核对尝试和异议编号，按下方[命令](#a-提出异议和退款方案)只执行 `propose`，`--after-id` 填异议事件 ID，退给发布者 `125` G，许可项目填 `示例释义`。接单者将实收赏金 375 G、退押 100 G。**提出方案即表示同意**，对方确认后立即结算。
3. **B 回应**。点「接单异议」→「只看待回应」→「核对交付与异议」，核对本轮尝试、异议理由、最新提案人和三项金额。同意才点「同意对方方案并结算」，再次核对尝试 ID、提案 ID、金额和许可项目。不同意可用 CLI 另提方案（`--after-id` 填最新提案事件 ID），改由 A 确认。双方都能提出异议或替换方案，不能确认自己的提案。
4. **双方核账**。A 看「发单结案记录」，B 看「履约记录」，对照结案事件 ID 和金额。上例双方可用余额分别为 625 G 和 1375 G，托管均为零。

要看新方案，点「刷新详情」并重新核对。即使退款金额相同，提案 ID 变了也不能沿用旧确认。若提示结果未知，请留在当前页「原样重试」，不要另发请求。

所有独占委托的交付和异议须明文，节点和备份可读，仲裁时待投者也可读。不要提交未经授权的材料。网页和服务端均拒绝以 `yonder:hpke:` 开头的证据，不能改用 CLI 绕过。仅[失败笔记](encryption.md)仍可加密。

## A 提出异议和退款方案

可从[待验收与异议](cli.md#待验收与异议)找到此次提交。核对交付，在验收前提出异议，再提出退回 125 G 的方案。

```sh
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
ATTEMPT='替换为 show 返回的 attempt_id'
printf '%s' '缺少出处。' | python3 -m yonder dispute "$ATTEMPT" --key case-open
CASE='替换为 dispute 返回的 event_id'
python3 -m yonder propose "$ATTEMPT" --after-id "$CASE" --publisher-refund 125 --license-item '示例释义' --key case-propose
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
python3 -m yonder settle "$ATTEMPT" --offer-id "$OFFER" --publisher-refund 125 --license-item '示例释义' --key case-settle
python3 -m yonder wallet
```

- 理由通过标准输入提供，限非空白 UTF-8 文本，最多 8192 个码点，不含 NUL。成员能看到 `disputed` 状态，本轮双方能通过 `show` 看到理由、交付和最新方案；待投裁判可看理由与交付，不可看提案。宿主及备份仍可读明文。
- `propose` 表示提案方已经同意，不能自己 `settle`。若要改价，任一方可用最新 `offer.event_id` 作为 `--after-id` 和新键再次提案。旧方案随即失效。收到 `state_changed` 时重新 `show` 核对，别自动确认新方案。
- 实付大于零时，双方都须逐项写 `--license-item`，与 `offer.license_items` 文字和顺序完全一致。限 1 至 16 个不重复的可打印明文项目，每项 1 至 128 字，首尾不留空白。全退初赏时双方都不填。
- `--publisher-refund` 是退回初赏的金额，范围是 0 到 `terms.dispute.max_publisher_refund_g`。个人单退发布者，官方单退预算，预算已关则回公共建设基金。即使和解退 0 G，公众追加和历史罚押也各退原主。其余初赏和本轮累计押金都给接单者。本例结案后 A、B 可用 625、1375 G，托管归零。

## 正式仲裁

**公款单和含公众追加的版本**看 `show` 的 `terms.arbitration.draw`。发公款单、每笔追加和接单前须有三名独立志愿者。不要传预定名单。异议成功即立案，待投者可读明文交付与异议；回避另抽，不可点名换人。初裁、三票分歧或初审期满未决后可在 48 小时内申诉一次，复审另抽三人，可读申诉理由。任一轮凑不齐三人则不开放证据，双方可继续和解，到期有有效初裁则维持，否则全退。退出报名影响下一次抽签，不撤已经入席的案件。

**所有个人委托也自动抽席**，包括不分包的独立单和定向单；允许分包的主单及子单不能预定名单。未用公款也没有公众追加时，不足三人仍可签约，做完也可能无裁、无报酬。`show.jury_ready` 按当前查看者接单复核，不保证立案时仍有三人。整棵任务树的发布者、公款授权人、追加人、历任接单者和代理均回避，含已结案与已撤权的记录。案件未结，入过席就不能再接、代理同树任务或向主单追加，投过票或已回避也一样。

演示另请三名无利益冲突的测试成员 C、D、E 参与，创始人没有默认裁判权。**仲裁会实际划转测试余额。** 不要提交机密或未获授权的内容。

每位志愿者本人用 CLI 执行 `python3 -m yonder volunteer-jury --key willing-1`。`python3 -m yonder jury` 的 `volunteering` 显示本人当前选择。报名本身不能查阅任何证据。

- 退出：执行 `python3 -m yonder withdraw-jury --key stop-1`。要再次报名请用新键；旧键只查回原收据。
- 退出只影响后续抽签，不撤销已入席的权限。遇到利益冲突须另行回避。

1. **签约**：A 和 B 按前例签约，不传名单。用 `show` 核对 `terms.arbitration.draw`。不接受向待投者披露交付就不要签约。
2. **立案**：B 提交明文交付。A 或 B 在核验期内提出异议，或等待期满未验收，自动立案并抽席。双方仍可协商。
3. **独立投票**：C、D、E 刷新大厅，查看「待我仲裁」提示。用本人 CLI `jury` 查全部席位、案件 ID 与投票截止时间，核对双方后用 `show TASK_ID` 查证。只查阅本轮合同、明文交付和异议，不开放和解提案、私聊或失败经验。如有关联请回避，不投票。选择履约范围和责任，部分履约列明许可项目，填写退还初赏的整数 G 和非空理由（最多 2048 个码点），核对分配后投票。每人一票，不可更改。投票或结案后不能再以裁判身份读取证据；已读内容不能收回。

```sh

# 每位仲裁员在各自终端独立操作；先从 jury 核对 TASK、ATTEMPT，再核对详情
python3 -m yonder jury
python3 -m yonder show "$TASK"
PANEL_CASE='替换为 arbitration.case_id'
printf '%s' '交付给出了释义，但缺少约定出处。' | python3 -m yonder vote "$ATTEMPT" \
  --case-id "$PANEL_CASE" --performance partial --license-item 释义 \
  --publisher-refund 125 --liability none --key vote-1
```

- **两票整票一致形成初裁，申诉期内不放款**。`whole-delivery-v1` 比对履约范围、初赏实付、许可项目及顺序、责任和扣额，理由各自独立。上例若形成终裁，A 退 125 G，B 实收 375 G 并退押 100 G。决定票与结案事件有不同 ID；结果未知按原键原文重试。
- `--performance full` 完整履约必须退 0 G，含追加和历史罚押一起支付。`partial` 部分履约必须实付正数初赏；即使退 0 G，也只付初赏。仅部分履约须逐项重复 `--license-item`，按交付顺序列出 1～16 个不同的明文项目，每项 1～128 个可打印字符，不留首尾空白。`rejected` 拒付全退初赏。非完整履约时追加、历史罚押各退原主。
- `--liability none` 不认定违约。仅拒付且有故意虚假交付证据时选 `intentional_false`，不能从质量争议推定故意。只有终裁才记违约。已交付不重开，即使约定[未交付扣罚](timed.md#未交付扣罚)，扣额固定 0 G，本轮全退押。
- 双方 `show` 查 `arbitration.status` 和票数。投票中 `pending` 不展示票面；裁决 `awarded` 或三票分歧 `split` 后，双方可核对各票整套结果、理由和票据。初裁看 `arbitration.initial.verdict`，终裁看 `arbitration.verdict`，不要把初裁或票面列项当成已生效的许可。`outcomes`、`attempts --closed` 中裁决记作 `arbitrated`，用 `closing_event_id` 核账，不计入公开履约统计。
- 未形成多数时，到期前仍可和解。和解后仲裁停止，状态为 `settled`。没有仲裁报酬；服务无法识别同一控制人或隐性关联。缺票或三票分歧且谈不拢时按下方规则兜底。

## 补选与申诉

### 回避或补选

待投票者可用 `jury` 核对双方，不读证据就用下方命令退席。回避自动另抽未入过席的独立志愿者；没有合格人选则留空。双方不能指定替代者。已有票、案件 ID 和截止点不变。

```sh
# 待投票者本人回避
python3 -m yonder recuse "$ATTEMPT" --case-id "$PANEL_CASE" --key recuse-1

```

双方查 `arbitration.departures` 核对换席和收据。新入席者用 `jury` 查阅；退席者不能再查证据或投票。候补用尽仍可回避，只留空缺，不降低两票门槛。

### 申诉或按初裁结算

初审两票整票一致、三票分歧，或 `dispute.initial_until` 到点仍缺票时，状态变为 `appealable`，双方合计有一次申诉机会。即使未组成裁判席也一样。双方查 `arbitration.initial`：`expired: true` 表示期满未决，以立案收据为 `decision_id`，不展示零散票面；其余以决定票为准，可核对初审票面。初审席位关闭，赏金和押金仍在托管。**以服务端受理时间为准，个人离线照计，核实停机顺延**。

- 在 `appeal_until` **之前**，任一方可点「提交申诉」，附明文理由（非空，最多 2048 个码点）。每案仅一次，不可撤回。复审用新的 `arbitration.case_id`，按上文独立投票；复审员可读交付、异议和申诉理由，不能查初审票面或和解提案。复审两票整票一致即结算，不再执行初裁。
- 申诉期满后，未申诉的初审多数自动执行。三票分歧或未决则按无裁退款。到期前可以和解，申诉不会撤销提案。
- 如果申诉与确认提案几乎同时发出，先和解则申诉失败；先申诉则两次请求都可能成功，最终按和解结算。请刷新 `show` 核对结案记录，不要把原键重试返回的申诉收据当成当前状态。

```sh
python3 -m yonder show "$TASK"
DECISION='替换为 arbitration.initial.decision_id'
# 如决定申诉，在截止前执行
printf '%s' '请复核交付末尾的出处。' | python3 -m yonder appeal "$ATTEMPT" --decision-id "$DECISION" --key appeal-1
```

遇到 `state_changed` 重新核对，不要自动改投新案件、换人或改金额。结案后仍以 `closing_event_id` 核账。

## 异议到期兜底

**从异议受理或未验收的核验截止点起计初审，迟扫不顺延。** 核验、初审、申诉、复审分别最多 72、72、48、72 小时，提交后最多 11 天到结算点。

网页发单采用默认仲裁时限。要另约时限，请在 CLI 的 `post` 和 `take` 传相同时限，例如 `--duration-seconds 600 --fallback-seconds 86400`。用 `show` 核对 `terms.dispute.fallback_seconds`（每轮 1 至 259200 秒，默认 259200）及 `fallback_refund_g`（退初赏）。分配不可自选。**请给双方离线、协商、补选和投票留足时间。**

- 核实停机顺延。改提案、回避、补选都不重置。到期前仍可和解或正常裁决；缺票、缺席或三票分歧，不按少数票判责。
- 初审形成多数或三票分歧，立即起算 48 小时申诉期；否则从初审截止起算，不必等扫描。未申诉则申诉期满即结算，不另等初审原定时限。及时申诉后，从申诉受理起给复审一轮相同秒数，仅此一次。复审多数立即执行，否则到期维持有效初裁（`arbitration.upheld_initial`）。
- 双方刷新详情查 `auto_release.release_at` 和当前分配。`basis` 是 `fallback`（兜底）或 `arbitrated`（按初裁）。以服务端写事务受理时间为准，本轮投票截止即不能再投票或补选，自动结算截止即不能再和解。`due: true` 表示已截止、等扫描结算；读取不划款，待投票者此时已不能再读证据。
- 无和解也无有效多数时，初赏全退原钱包或原预算，预算关闭则回基金。追加和历史罚押分别退给原主，合计见 `extras_refund_g`（无则省略）。例如初赏 501 G、追加 50 G，分别退回 501 G 和 50 G，接单者只取回本轮全部押金。
- 结案后查 `outcomes` 或 `attempts --closed`，兜底单列 `fallback`，不算验收、仲裁多数或信用样本。用 `closing_event_id` 查 `history --event-id` 核对本人退款，官方初赏查 `budget`。

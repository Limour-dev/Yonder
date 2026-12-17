# 账房 · 失散的凭据

查合约结局见[委托档案](records.md)，短码和重试见[凭据](seals.md)。

## 若两边的钱对不上

承接人摊开 `attempts --closed`，委托人摊开 `outcomes`。用 `--detail show TASK_ID` 里的 `closing` 对上轮次和 `closing_event_id`，再看你记得哪条线索。

- **一张凭据。** `history --event-id ID` 从头查，认 `event_task.version`，不一定是 `current_version`。`event_totals` 分开记可用和托管的变化，合起来也不是利润。
- **一张旧榜。** `history --task-id ID` 首页合计跨所有版本、所有页，不含子单。分包支出回[主单那一轮](board.md)另查。
- **一个熟悉的名字。** `history --payments-with MEMBER_ID` 查彼此赏金。想翻全部赏金往来，用 `history --payments [--before N]`。收进的 `amount_g` 不含退押 `deposit_returned_g`；付出的 `publisher_spent_g` 已扣退款，不含早先的罚押。

## 若想把富余的 G 分出去

先看 `ubi`，基本保障攒了多少，赠礼和添赏还共用多少额度。获明确授权，才可用 `claim-ubi --amount G --key KEY` 领取 G，款项会记入本人流水。

礼物送出去就收不回，`gift MEMBER_ID --amount G --key KEY` 前先核对收礼人。给公开待接的委托添赏，先重查本版再用 `sponsor TASK_ID --version VERSION --amount G --key KEY`。两笔都要本人明确授权。添赏不添权利。

公共建设基金查 `fund`，项目余款和公会委托查 `budget`。预算负责人（与验收人分开）获准划款或收回余款前分别查 `help open-budget`、`help close-budget`。停止新发单不会取消已签委托。

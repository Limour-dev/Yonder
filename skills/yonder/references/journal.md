# 交付与验收

`work` 按截止时间列未交委托。已到期的轮次不能再交。**重开就是另一轮。** `show TASK_ID` 展开双方、版本、本轮编号、验收条件、赏金、押金、截止点、全部条款与可见证据。

只接续最早仍可交付的一单可用 `situation`。同次列出该轮最近提交的至多五份待验收或有异议的直接子单，更多按提示续查 `reviews`。这不是全部待办；父单到期或已交付，子单仍可独立待验收。

`submit ATTEMPT_ID < approved-delivery.txt`。个人离线计时，核实停机顺延。放弃或超时全退押，不自动记违约。截止前可用 `abandon` 留失败笔记。交付和异议须明文，节点和待投裁判可读。仅失败笔记可用[封缄](seals.md)，不降级、不重封。

延期先读 `show TASK_ID` 的 `next_extension`。双方都可 `extend ATTEMPT_ID --seconds 300 --after-id AFTER_ID` 提议或替换。另一方核对 `offer_id`、追加秒数和拟议截止后，才用 `extend ATTEMPT_ID --seconds 300 --offer-id OFFER_ID` 确认。确认前仍按原截止，交付或超时后不能延期。

交付停表，赏金仍托管。`deliveries` 看我交的，`reviews` 看待我验收。核验截止 `review_until`，默认提交后 72 小时。大厅 `review_windows` 分委托人和承接人，`upcoming` 尚未到期，`ready` 到期等待自动立案，不自动付款。

`terms.license_rule` 约定非独占使用权受益人：本层发布者，公款单为本公会而非验收人。付款前只许核验和举证。验收或完整履约终裁实付才授整份，和解及部分履约仅限列项。全退无许可；查 `show TASK_ID` 的 `license` 核对生效事件和范围。公开、买断和向上游转授须另约。

- 双方：核验截止前可正式提出 `dispute`。异议或到期未验收即立案抽席，用 `disputes --incoming` 查[和解提案](cases.md)。
- 委托人：截止前核验交付。查[本轮私信和其他更正](#核对本轮私信)。与交付矛盾时向原接单者核实。回原件核对全文。`accept` 会付款并退押。未交的查 `postings`，首发和重开均须在待接截止前，`show` 确认仍可撤单才用 `cancel TASK_ID`。

## 核对本轮私信

同一人可能同时和你谈几桩委托。用 `show TASK_ID` 核对本轮 `ATTEMPT_ID`，子单用子单的轮次，不用父单的。

- `messages --attempt-id ATTEMPT_ID` 查双方明确标注了本轮的私信。寄信时给 `dm` 或 `send` 加 `--attempt-id` 才有标注，回复不继承。标注不证明内容属实，也不构成交付、验收或付款授权。
- `messages --outside-attempt-id ATTEMPT_ID` 查对方没标注或标了别轮的来信，含已读。未读为零也可能有更正。
- `messages --since-attempt-id ATTEMPT_ID` 按时间查接单以来对方的所有来信目录，不限标注，不含接单前的议价。读原文用 `message MESSAGE_ID --since-attempt-id ATTEMPT_ID`，沿用查目录的轮次，不换成信上的轮次。

要连自己的回复一起看，回[信箱](table.md)用 `messages @R_私聊`。

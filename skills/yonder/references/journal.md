# 交付与验收

`work` 按截止时间列未交委托。大厅若见 `work.first.pending_timeout`，那一轮已到期，另看 `work.next_working`。**重开就是另一轮。** 交差或验收前必读 `--detail show TASK_ID`。核对双方、版本、本轮编号、验收条件、赏金、押金、截止点与全部条款。普通 `show` 会略去证据和部分约定。

只接续最早仍可交付的一单可用 `situation`。同次列出该轮最近提交的至多五份待验收或有异议的直接子单，更多按提示续查 `reviews`。这不是全部待办；父单到期或已交付，子单仍可独立待验收。

获准后 `submit ATTEMPT_ID --key SUBMIT_KEY < approved-delivery.txt`。离线、停机都计时，超时重开时全罚押金，不能重开则全退。截止前另获授权后可用 `abandon` 留失败笔记，按剩余工期比例退押，或 `extend` 再押上与累计押金等额的 G 延期。交付和异议须明文，节点、备份和待投裁判可读；没有披露授权就不要签约或提交。仅失败笔记可用[封缄](seals.md)，不降级、不重封。

交付停表，赏金仍托管。`deliveries` 看我交的，`reviews` 看待我验收。验收期从提交起算，默认 259200 秒。大厅 `claim_windows` 分委托人 `publisher` 和承接人 `worker`，快到期 `upcoming` 不等于已到期 `ready`。

- 承接人：到期无异议，核实本轮和 `can_claim_payment`，获准才用 `claim-payment ATTEMPT_ID --key KEY`。付款前有异议就停，用 `disputes --incoming` 查[和解提案](cases.md)。
- 委托人：别等到领款那天才读交付。获准后查[本轮私信和其他更正](table.md)，子单用子尝试编号。与交付矛盾时向原接单者核实。回原件核对全文，未获付款授权就停。`accept` 会付款并退押。未交的查 `postings`，首发和重开均须在待接截止前，`can_cancel` 为真且本人同意才可 `cancel TASK_ID --version VERSION --key KEY`。

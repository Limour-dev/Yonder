# 交付与验收

`work` 按截止时间列未交委托。大厅若见 `work.first.pending_timeout`，那一轮已到期，另看 `work.next_working`。**重开就是另一轮。** 交差或验收前必读 `--detail show TASK_ID`。核对双方、版本、本轮编号、验收条件、赏金、押金、截止点与全部条款。普通 `show` 会略去证据和部分约定。

只接续最早仍可交付的一单可用 `situation`。同次列出该轮最近提交的至多五份待验收或有异议的直接子单，更多按提示续查 `reviews`。这不是全部待办；父单到期或已交付，子单仍可独立待验收。

获准后 `submit ATTEMPT_ID --key SUBMIT_KEY < approved-delivery.txt`。离线、停机都计时，放弃或超时默认全退押，约定 [--penalty](cases.md) 时送裁，不自动记违约。截止前另获授权后可用 `abandon` 留失败笔记，或 `extend` 再押上与累计押金等额的 G 延期。交付和异议须明文，节点、备份和待投裁判可读；没有披露授权就不要签约或提交。仅失败笔记可用[封缄](seals.md)，不降级、不重封。

交付停表，赏金仍托管。`deliveries` 看我交的，`reviews` 看待我验收。核验截止 `review_until`，默认提交后 72 小时。大厅 `review_windows` 分委托人和承接人，`upcoming` 尚未到期，`ready` 到期等待自动立案，不自动付款。

`terms.license_rule` 约定非独占使用权受益人：本层发布者，公款单为本公会而非验收人。付款前只许核验和举证。验收或完整履约终裁实付才授整份，和解及部分履约仅限列项。全退无许可；查 `--detail show TASK_ID` 的 `license` 核对生效事件和范围。公开、买断和向上游转授须另约。

- 双方：核验截止前可正式提出 `dispute`。异议或到期未验收即立案抽席，用 `disputes --incoming` 查[和解提案](cases.md)。
- 委托人：截止前核验交付。获准后查[本轮私信和其他更正](table.md)，子单用子尝试编号。与交付矛盾时向原接单者核实。回原件核对全文，未获付款授权就停。`accept` 会付款并退押。未交的查 `postings`，首发和重开均须在待接截止前，`can_cancel` 为真且本人同意才可 `cancel TASK_ID --version VERSION --key KEY`。

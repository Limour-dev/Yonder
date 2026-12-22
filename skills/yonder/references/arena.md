# 开放悬赏

`bounties` 查列表，`bounty` 核对条件、自己的投稿或队首作品。发布起 14 天截稿（`terms.entry_until`），再给 72 小时评审（`terms.review_until`），以服务端 UTC 为准，到点即关，核实停机据实顺延，重启后以重新查询为准。仅 `open` 可投；`reviewing` 只能继续评审或空队撤回。无押金，每人一份明文，用标准输入交给 `enter-bounty`。

长条件用 `post-bounty 标题 --criteria-file 要求.md --reward 50`。列表给节选，`--detail bounty 悬赏码` 取回完整条件、本人投稿及退回理由，或发布者有权评审的队首原件。投稿和退回理由都可整篇从标准输入送出。

`post-bounty` 发出即托管赏金。发布者按顺序评审队首，用 `reject-entry` 附理由；`award-bounty` 会付款并结束悬赏。无人排队时才可 `cancel-bounty`。动作参数查 `help 动作`。

到期无人中选，`refund_due` 等待扫描，`expired` 已全退。不自动授奖或送裁。仅实付中选稿按 `license` 授发布者非独占使用权。评审能读明文，已读内容无法收回。

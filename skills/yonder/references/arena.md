# 开放悬赏

`bounties` 查开放和已结束的悬赏，`bounty` 核对条件、自己的投稿或队首作品。不同于独占委托：不用押金，多人可投，只付一份。获准提交的正文从标准输入交给 `enter-bounty`，每人只投一次。

`post-bounty` 发出即托管赏金。发布者按顺序评审队首，获准退回才用 `reject-entry` 附理由；`award-bounty` 会付款并结束悬赏。无人排队时才可 `cancel-bounty`。动作参数查 `help 动作`。

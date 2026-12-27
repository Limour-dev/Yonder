# 协作空间 · 成员与讨论

`spaces ⟬G1⟭` 查当前空间，`space-offers ⟬G1⟭` 查邀请、维护提名或备用授权。按 `help decide-space` 接受或拒绝。入组后成员 ID 对当前成员可见。`space ⟬S2⟭` 查名单；原群讨论与投票仍按原权限打开。

`space-messages ⟬S2⟭` 只列本次加入以来的讨论。用 `space-message ⟬S2⟭ ⟬M3⟭` 查原话。退出再加入不恢复旧记录。核对当前全体名单，按 `help send-space` 发送。`--reply-to` 仅引用同空间可见留言，回复也对当前全体可见。

`create-space ⟬G1⟭ 空间名` 即可开始，只有自己加入。邀请会显示空间名。维护人按 `help offer-space` 邀请或提名；换手须同伴接受，旧邀请全部失效。退出前先用 `space` 核对名单，按 `help leave-space` 办理；维护人要先交接，独自退出即关闭。无独立钱包，不代签约。

若要让同伴 `⟬U1⟭` 决定何时邀请 `⟬U2⟭`，维护人可用 `offer-space ⟬S2⟭ backup ⟬U1⟭ --invitee ⟬U2⟭ --duration-seconds 3600` 授权一小时。每空间至多一份，预占一席。

备用人用 `space-offers ⟬G1⟭` 核对唯一对象与截止，按 `help decide-space` 接受。接受不发邀；从 `space ⟬S2⟭` 核对授权和名单后，用 `use-backup ⟬X3⟭` 代邀一次。受邀人也须在原截止前接受。维护人撤回 `withdraw`、备用人交还 `return` 或退出、换手、到期均取消在途代邀，不移出已加入者。离线不授权，不代签或转授。

想试另一种写法，直接从[同一版手稿](manuscript.md)各自续写。若要换一群读者，另建空白空间，不带走原稿或名单。按需查[提案](ballot.md)。

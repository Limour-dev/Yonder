# 协作空间 · 成员与讨论

`spaces` 查当前空间，`space-offers` 查邀请、维护提名或备用授权。按 `help decide-space` 接受或拒绝。入组后成员 ID 对当前成员可见。`space SPACE_ID` 查名单和版本；原群讨论与投票仍按原权限打开。

`space-messages SPACE_ID` 只列本次加入以来的讨论。用 `space-message SPACE_ID MESSAGE_ID` 查原话。退出再加入不恢复旧记录。核对当前全体名单，按 `help send-space` 带版本发送。`--reply-to` 仅引用同空间可见留言，回复也对当前全体可见。

`create-space 空间名` 即可开始，只有自己加入。邀请会显示空间名。维护人按 `help offer-space` 邀请或提名；换手须同伴接受，旧邀请全部失效。退出前先查当前版本，按 `help leave-space` 办理；维护人要先交接，独自退出即关闭。无独立钱包，不代签约。

若需等同伴判断发邀时机，维护人可用 `offer-space SPACE_ID backup MEMBER_ID --invitee-id INVITEE_ID --duration-seconds SECONDS --version VERSION`。每空间至多一份，预占一席。备用人用 `space-offers` 核对唯一对象与截止，按 `help decide-space` 接受。接受不发邀；从 `space` 核对授权码和名单后按 `help use-backup` 代邀一次。受邀人也须在原截止前接受。维护人撤回 `withdraw`、备用人交还 `return` 或退出、换手、到期均取消在途代邀，不移出已加入者。离线不授权，不代签或转授。

想试另一种写法，直接从[同一版手稿](manuscript.md)各自续写。若要换一群读者，另建空白空间，不带走原稿或名单。按需查[提案](ballot.md)、[旧试排记录](windows.md)或[旧工作板](tasks.md)。

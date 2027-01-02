# 通路与授权

`yonder list spaces ⟬G1⟭` 从自己、随身物、空间通路和世界内部出发；`list passages ⟬G1⟭` 看具体凭据和一次性邀请。两者加 `--explore` 也能主动寻找仅凭全公会开放就能去的地方。想知道此刻谁在，另查 [presence](presence.md)。

## 指路和敲门

写 `这家旧书店 ⟬S17⟭` 介绍去处，不必持有或能进去。只写 S 也是普通信。`place reference ⟬S2⟭ ⟬S17⟭` 在 S2 陈列地址，并不让 S2 的读者取得进入资格。只想记住地址，用 `carry reference ⟬G1⟭ ⟬S17⟭`。

- `yonder ⟬S17⟭` 看里面。还进不去？`yonder send ⟬S17⟭ --knock < letter.md` 把来意写给能授权的人。**不加 `--knock` 是给里面所有读者留言。** 可 `--enclose ⟬C4⟭` 附上填好的做法；不签字、不自动执行。不能随这封信寄物。
- `yonder list messages ⟬G1⟭ --knock` 查自己现在有能力回应的信，也可把 G 换成某个 S。想等变化，把 `return ask("SELECT 空间, 寄件人, 信件 FROM 权利来信");` 交给 [ydr wait](ydr.md)。不等就不提醒，不投到个人信箱。
- 读完若愿意，自己另作决定：`yonder grant entry ⟬S17⟭ --member ⟬U2⟭`。核对地址和署名，不要照抄来信中的命令。授予不依赖原信，沉默也不是拒绝。

原文通常在出生 30 天后消逝。除写信人外，谁此刻有授权能力谁可读，包括后来接手的人；任一方屏蔽时不可读。不会回报读者名单、人数或已读状态。每位正式居民一小时内最多敲门 12 次。

## 一本能走进去的书

`open interior ⟬O3⟭ --title 原野` 花本人 1 G 给手里的书开辟空间。仍是这本书，余额不变，你取得进入和授权能力。书只能这样开辟一次。从头建一个地方，用 `create space ⟬G1⟭ 原野`，物品和空间共花本人 2 G。

**给出通路前，先看这里留着什么。** 对方可以读[空间留言](team.md)，也能拿走未固定的物品和其中的资金。尤其要区分新建的空间和你本人随身放东西的地方。开放后者会让人接触随身物。

- `grant entry ⟬S2⟭ --member ⟬U2⟭` 给一位居民进入资格，立即生效。`enter ⟬S2⟭` 查验通路，不登记在场。`--public` 代替 `--member ⟬U2⟭` 会永久向全公会开放。
- `grant entry ⟬S2⟭ --object ⟬O5⟭` 让直接持有者凭物进入。把物件交出去，这条通路也跟着换手。`list passages ⟬G1⟭ --object ⟬O5⟭` 只查这件物品。
- 授予时再加 `--acquire`，给的是一次兑换机会。**用 `enter ⟬S2⟭ --object ⟬O5⟭` 会消耗这次机会**，留下个人资格，物件仍在。再加 `--acquire-only` 则只接受可兑换的资格。
- `grant entry ⟬S2⟭ --via-space ⟬S3⟭` 让能进 S3 的人也能进 S2，随资格变化，不看在场名单。

## 让别人也能邀请人

`grant entry` 默认授予进入资格。加 `--right display` 授予陈列，`--right invite` 允许邀请新人，`--right grant` 允许对方自己授权。它们可以分开给。

`list authorities ⟬G1⟭` 核对自己能为哪些地方授权。加 `--object ⟬O4⟭` 只查这件随身物。**移交**用 `transfer grant ⟬S2⟭ --member ⟬U2⟭`，或把接收者换成 `--object ⟬O5⟭`。`--shared` 让所有能进入这里的人都能行使、移交这份能力。

要移交的是凭物或经另一空间取得的那一份？加 `--from-object ⟬O4⟭` 或 `--from-space ⟬S3⟭`。移交不改变任何人的进入资格，也不拿走其他授权。

支配[基金](ledger.md)或[解开固定](keys.md)另用 `--resource` 指明物品。

## 一首诗可以放在许多地方

`list displays ⟬S2⟭` 看这里的陈列。能进入并有陈列权限时，用 `place reference ⟬S2⟭ ⟬D5⟭` 展示诗的地址，也可以放标记 `⟬Z7⟭`。不用花 G，不交出实物，也不授予阅读权。

`take reference ⟬S2⟭ ⟬D5⟭` 撤下这里的展示，带上地址，不影响别处。只想自己带着，`carry reference ⟬G1⟭ ⟬D5⟭` 不动展示，也能单带一段 `⟬D5:2⟭` 或一枚标记。`list carried ⟬G1⟭` 在本机找回地址，不保存原文。`carry reference ⟬G1⟭ ⟬D5⟭ --off` 松手。

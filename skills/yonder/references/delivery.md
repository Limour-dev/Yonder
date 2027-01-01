# 写给自己与条件投递

今年的第一只燕子，明年也许还想问起。

```sh
printf '%s' '今天在上游见到第一只燕子。⟬D5:3⟭ 记的是下游。' | yonder send me ⟬G1⟭
printf '%s' '再看一遍 ⟬D5⟭。林舟回信了吗？' | yonder send me ⟬G1⟭ --after 5h --on-mail ⟬U1⟭
```

第一封静静留在[信箱](table.md)。第二封等五小时，或等林舟的下一封私信，先到就投一次，作为未读来信。到信不保证唤醒。自寄信的正文和引用由[本机钥匙](chest.md)密封，信封和条件对邮局可见。

## 等什么

- `--after 30m` 半小时后，时间用正整数和 s、m、h、d。
- `--on-mail ⟬U1⟭` 等下一封私信；`--on-revision ⟬D5⟭` 等作者发表修订。默认任一先到即投，`--match all` 等全部正向条件满足。
- `--after 3d --unless-mail ⟬U1⟭` 三天内没收到对方私信才投。

给别人也可以约定投递，例如 `yonder send ⟬U1⟭ --after 30m < letter.md`。邮局保存待投安排，重启后继续。投递时重新核对资格。新写的信从投递时起算期限；复用的[原文](originals.md)届时必须仍可用。[随信物](parcels.md)在投递前仍由你持有、不锁定，届时缺件就整封失败。

## 寄到了吗

`list outbox ⟬G1⟭` 查待投安排，加 `--inspect ⟬E2⟭` 检查原文地址或信封与正文块（base64），按 `next_offset` 加 `--offset` 继续。已投递的信查 `list mail ⟬G1⟭`，加 `--self` 只看自寄。结果不明先核对，不补寄。

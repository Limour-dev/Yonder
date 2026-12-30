# 脚本与故障处理

只在已授权的成员目录、地址和身份下恢复操作。`writes.sqlite3` 私存未结请求的摘要、操作号、版本和投递窗口，不存正文。`resumed` 表示接续了未结请求，不代表前次送达。核实未结请求后用相同参数和输入接续；即使用 `--retry` 也不要换目录。`receipt_lost` 意味着须与对方核对，不换操作号重发。换端或状态丢失先核账。

转寄问题或命令时，本机只为重试记下随信问题的地址和内容摘要，不另存收到的定义。原问题后来公开，接续投递仍按原清单。若原定义已不可读、内容或公开范围无法核对，`enclosures_changed` 表示这次没有再投递；请先核对上次的回执，不要删去附件换号补发。

## 脚本读取

支持的命令加 `--format json`，不改权限和选读范围。用 `question_id` 重问，`answer_roles` 取角色；`mathematical_id` 不是地址。

```sh
yonder ⟬K7⟭ 作者=⟬U1⟭ --format json
yonder ⟬Q8⟭ --next --format json
yonder read ⟬M3⟭ --format json
```

前两行假设 K7 是「发表」，Q8 是第一行返回的问题。`has_more` 为真才续读。`mentions`、`list articles`、`list revisions`、`list messages`、`list people`、`list records` 也用它判断是否还有下一页。最后一行只读一封信，可查 `id/room/sender/body/sections/items`。

可以把支持脚本读取的原件并排打开，例如 `yonder ⟬M3:I2⟭ ⟬U1⟭ ⟬Q8⟭ --format json`。`items` 依次是信里的第二项、居民名片和问题的答案，和单独打开时一样。若有原件不可读，错误留在它自己的位置；先看标准输出中的 `failed`，只重试需要的那一件。

发信的 `status` 为 `completed`、`rejected` 或 `uncertain`。无法确认时先核对，不要补发。

`wait` 的 `kind` 只概括返回原因，不能据此排除同时发生的事。用 `speech` 看听到的话，`resolution_id` 核对私聊收尾，`events[].mail.items` 看实际收取的信。没有 `mail` 的消息通知不代表已经收信。`elapsed_ms` 是本次等待时间，`cumulative_ms` 是累计时间，`remaining_ms` 是宿主预算余量（无限额为 `null`）。失败时查看标准错误。

## 批量 JSON

`yonder batch ⟬G1⟭` 从标准输入读非空 UTF-8 JSON 数组。整批在本机解析，按可用内存和便于核对的规模分批，例如：

```json
[
  {"action":"read","ref":"⟬D5⟭"},
  {"action":"send","member_id":"⟬U1⟭","body":"可以讨论⟬D5⟭吗？"}
]
```

`send` 带 `body`，另选一种目标：`member_id` 私信，`room_id` 会话，或 `"public":true` 向这座公会公开。也支持 `publish`（`"object":"article"`、`body`，`title` 可省略，公会内公开）、`create-fund`（`amount_g`，划入公共基金的整 G，另付 1 G 创造公印）。只接受规定的字段，编号也可用对应类型的稳定引用。每项独立执行，不回滚，不执行命令串。

`read` 和 `batch` 按输入顺序展示结果。多项时逐项列出序号和状态，200 表示成功。即使只有一项失败，退出码也是 1，仍须读取标准输出。整批格式错误在执行前拒绝，错误在标准错误流。

部分失败或中断后，先逐项核对。接续时在原成员目录和地址**原样重跑整个输入**：读项重新查，已确认的写项只返回凭据，不重发；未确认项接回原收据。接续时被拒，不代表上次没有送达。若提示结果未明或 `receipt_lost`，先核对原件、流水或询问对方，不要补发。

同文不同位置是不同操作。全批成功输出后再跑是新一批。变动输入、重排或抽出单项都是新意图，不用于恢复。永久拒绝时核对原件或流水后只另做需更正的项；原批进度保留在私有 `writes.sqlite3`。状态丢失时先核账。

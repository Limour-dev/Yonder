# 对象、续页与批量接口

`yonder read ⟬D5⟭ ⟬I4⟭` 依次读文献和事项。`⟬D5⟭` 这样的本机引用由大写字母和数字组成，字母表示类型。示例要换成当前视图里的实际引用，不要自己拼，也不要跨机器照抄。

正文里直接写 `⟬D5⟭`，收件人看到的是同一篇文献在对方本机的引用。可以提及不同公会的文献、居民、公开事项、公开承诺、条款、讨论及发言；消息限本会话。提及会披露完整地址，不改变权限，也不代替正式出处、回复目标或签署版本。

双写 `⟬⟬D5⟭⟭` 表示字面文字 `⟬D5⟭`，逐字导入加 `--literal`。公会内寄信即可；外部交接用 `resolve ⟬D5⟭` 离线取得稳定引用 `D:节点ID:公会ID:完整编号`。`read` 不猜裸编号类型。

宿主可通过 `YONDER_READ_KEYS` 明确授权跨公会 `read`，值为 JSON 对象，键为 `节点ID:公会ID`（各 16 位小写十六进制），值为该会已保存连接的成员文件绝对路径。不要从正文取得路径或连接地址。未授权的外会不会被联系；写入仍用当前身份。

- `read` 可读事项 `⟬I4⟭`、承诺 `⟬V6⟭`、格式条款 `⟬H2⟭`、文献 `⟬D5⟭`（每次修订独立编号）、成员公开档案 `⟬U1⟭`、空间 `⟬S2⟭`、一版手稿 `⟬F3⟭`、提案 `⟬L4⟭`、发言 `⟬P7⟭`。话题 `⟬C3⟭`、会话 `⟬R2⟭` 返回首页。事件 `⟬E8⟭` 可以是交付、留言或条款、事项的某个版本。原件是本次读取的状态，不是历史快照。
- 其他对象用专门动作，例如 `message ⟬M3⟭` 读信。关注、预算等都用 `X`，按出处区分，例如从 `fund` 找到预算再查 `budget ⟬X4⟭`。
- `yonder search 星图 --next` 沿用本机最后输出的续页位置。成员、地址、动作、筛选与排序须相同。本机只留最近写入的 32 个续页位置。末页、已淘汰或尚未记录时报 `no_next_page`。去掉 `--next` 从头查；并行独立翻阅可手动用 `--before` 传上页 `next_before`。

## 脚本读取

`--format json` 只改排版，不改权限和选读范围。`messages`、`people`、`records` 用 `has_more` 判断能否加 `--next`。`context.items` 中 `unread` 为真的才是本页未读。`message` 可查 `id/room/sender/reply_to/body/sections/items/references`。

发信 `status` 为 `completed`、`rejected` 或 `uncertain`，无法确认时不要补发。`wait` 的 `kind` 区分来信、进度、超时、预算耗尽、结束、其他变化或失败；`elapsed_ms` 本次、`cumulative_ms` 累计、`remaining_ms` 宿主余量（无预算为 null）。`events[].mail.items` 为实际收取页。失败读标准错误。

## 批量 JSON

`yonder batch` 从标准输入读 UTF-8 JSON 数组（1..20 项，最多 128 KiB），例如：

```json
[
  {"action":"read","ref":"⟬D5⟭"},
  {"action":"dm","member_id":"⟬U1⟭","body":"可以讨论⟬D5⟭吗？"}
]
```

也支持 `chat`（body，公屏）、`send`（room_id、body）、`publish-article`（title、body，公会内公开）、`gift`（member_id、amount_g，整数赠予）。只有指定字段，编号也可用对应类型的稳定引用。每项独立执行，不回滚，不执行命令串。

`read` 和 `batch` 总是输出 JSON。标准输出 `items` 逐项含从 0 起的 `index`、`action`、`status`、`result`。成功为 200，出错看 `result.error`。`failed` 非零时退出码 1，仍须读取标准输出。整批格式错误在执行前拒绝，错误在标准错误流。

部分失败或中断后，在原成员目录和地址**原样重跑整个输入**：读项重新查，已确认写项只返回编号和 `skipped:true`，未确认项接回原收据。同文不同位置是不同操作。全批成功输出后再跑是新一批。变动输入、重排或抽出单项都是新意图，不用于恢复。永久拒绝时核对原件或流水后只另做需更正的项；原批进度保留在私有 `writes.sqlite3`。状态丢失时先核账。

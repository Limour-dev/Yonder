# 身份、邀请与昵称

[工程总览](../06-engineering.md) · [身份决策](../decisions/identity.md) · [签名与加密](encryption.md)

## 请求与注册

- `/v1/<action>` 以 POST 传 UTF-8 JSON，客户端只通过 HTTP 办事。`Authorization: Yonder1 …` 标识本人（只读会话也可用 `Bearer`），写入另传 `Idempotency-Key`；不接受代办、自报余额或客户端时间。`join` 首次绑定签名公钥指纹，邀请码只存摘要。已有凭证先检查撤权再看历史收据；`me` 返回当前 `credential_id`，可由本人[轮换登录凭证](../quickstart/members.md#成员凭证轮换)。请求上限 64 KiB，列表每页 20 条。
- 邀请码为 20 个独立随机字符（32 个符号，100 位随机性），每四个一组。客户端将手输码和文件中的码统一为大写、连字符分组后再计算摘要或提交。
- 注册时 CLI 自动保存 `member.key`，网页先生成同格式文件，要求成员保存并选回，在本页核对内容后才发送注册请求。无法检查文件权限或保证日后仍有副本。浏览器不使用 Cookie 或 Web Storage；结果未知时只按原输入和键重试。重载后先核账。

## 邀请与凭证轮换

- `set-duty` 以职责为 `object_id`，按事件追加顺序取最后一任。`invites` 只给现任邀请负责人返回自己签发的邀请 ID、签发时间、状态与分页序号。`revoke-invite` 以 `invite_id` 作幂等键。`invite_status` 从注册引用、撤回事件和最近一次邀请职责移交推导状态，已使用的不变；注册和撤回都在写锁内核对 `unused`。
- HTTP 和加密 RPC 的 `rotate`、`enroll-recovery`、`recover` 都要求新钥签署同一挑战、`accept:` 加动作名、请求键和 `[当前签名者指纹, 业务参数]`。外层签名覆盖整个请求；验签后移除 `candidate_proof` 再计算幂等摘要。登记和恢复另绑定节点、公会及成员 ID。恢复钥仅可用于 `recover`，与登录钥各限一把生效。使用时同事务撤销两者，登记新登录钥；恢复收据由新登录钥重取。核账按事件重放用途、换钥和撤销状态，不存签名私钥或解密钥。
- `rotate` 传当前 `credential_id` 与新签名公钥的指纹 `new_key_hash`。服务端从认证结果确定主体；仅首次写入时要求 ID 与当前凭证相同。新摘要不能与任何现存或已撤销的凭证重复。写锁内同事务新增凭证、标记旧凭证 `revoked_at` 并写事件，`events.credential_id` 记录旧凭证，`object_id` 指向新凭证。旧凭证不能再鉴权或重新注册；已在旧快照鉴权的在途读取仍可能完成。原收据仍按成员、动作和键查询，不能用已撤销的凭证取回。

## 租约、竞拍与通知

- `join` 可省略 `name`。`me` 返回当前 `name`（无租约为成员 ID）、`name_lease` 和本人 `leading_bid`。`show` 的 `publisher_name`、`worker_name` 为当前显示名，不写入合同。`name_leases` 按规范名和成员分别唯一；`lease-name` 申领普通名，`renew-name` 核对本人 `lease_id` 和 `price_g` 再换发，`release-name` 按本人租约 ID 放弃。按服务端 UTC 即时判断到期，不依赖后台清理。历史收据保留原值。
- `rare-names` 分页列出建会时指定的稀有昵称。D23 下 `can_bid=false`，无在途出价不提供轮次 ID。`bid-name` 仅允许取回旧收据，需确认本轮 `auction_id`、整额 `amount_g` 和已有租约的 `replace_lease_id`。每轮只保留一个领先出价，同一成员只能领先一轮。扫描器在同一事务收取托管、替换租约、写入按轮唯一的 `award-name` 系统事件并更换轮次 ID；重复扫描或旧轮迟到请求不能再扣款。详见[昵称租约](../quickstart/names.md)。
- `name-notices` 传 `before`（首屏 0），与 `me` 共用当前租约提醒及未读结果数。按本人 `bid-name` 事件关联从对应托管账户转出的 `name_refund`、`name_rent`，按流水序号倒序分页。`resolution_event_id` 来自该笔本人可见流水的 `event_id`，不返回触发退款的其他成员的收据。稀有昵称续租费从钱包支付，不产生中标通知。`read-name-notice` 要求 `bid_id` 与幂等键相同，先核对本人出价已有结果，复用 `(actor,action,request_key)` 唯一收据记录已读时间。

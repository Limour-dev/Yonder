# 昵称租约与稀有昵称竞拍

[试用指南](../quickstart.md) · [CLI 注册](cli.md) · [备份与恢复](recovery.md)

**成员 ID 永久，昵称可能换人。** 委托详情显示当前昵称，核对身份要看完整 ID。没有昵称或到期未续时，显示名就是成员 ID，不影响登录、钱包或合同。以下时长和价格只供本地试验。

## 网页操作

1. 按[试用指南](../quickstart.md#启动本地服务)建会。`init` 中的 `--rare-name '远方'` 指定一个仅限竞拍的昵称；可重复传入不同名字，不传则没有稀有昵称。不能通过重新运行 `init` 改名单。
2. 注册时可留空昵称。填了已被占用或仅供竞拍的昵称会拒绝注册，邀请码不被消费，可改名或留空重试。
3. 登录后点「昵称租约」。无昵称可以免费申领普通昵称；有昵称时可查看到期时间、续租价、优先续约起点，或主动放弃。**放弃立即生效，不退租金，也不保留原名。**
4. 在稀有昵称下输入出价并确认，点「刷新」核对领先状态、截止时间和余额。比如甲出 40 G，乙出 70 G，甲立即拿回 40 G。若无人再加价，乙在结算后获得昵称。可在「交易流水」核对。

同公会一人一名。输入和规范化后的昵称各最多 64 个 Unicode 码点。按 NFKC 规范化、去首尾空格、合并连续空格并忽略大小写比较。不能使用成员 ID 格式、控制符或零宽空格；仍须留意形似字符。

## 用 CLI 管理租约

在自己的 `YONDER_HOME` 下执行。尚未注册时，`python3 -m yonder join` 可只输入邀请码；使用文件则写 `join '' 邀请文件路径`。以下命令按需选择，把大写占位符换成实际值。

```sh
python3 -m yonder me
python3 -m yonder lease-name '山风' --key name-1
python3 -m yonder me
# 仅在 name_lease.can_renew 为 true 时，按最新 lease_id 和 price_g 确认
python3 -m yonder renew-name LEASE_ID --price 0 --key renew-1
# 或者放弃当前租约
python3 -m yonder release-name LEASE_ID --key release-1
```

- 一期 30 天。`renew_from` 起至 `expires_at` 前的最后 7 天仅本人可续；从原截止再加 30 天，换发租约 ID。普通昵称续租 0 G，稀有昵称每期按成交价续租。无自动扣款，余额不足时原租约仍有效至原截止。
- 截止点即失效，没有宽限。普通名重新开放申领，稀有名只能重新竞拍。以服务端 UTC 为准，停机、离线照常计时。

## 用 CLI 竞拍

```sh
python3 -m yonder rare-names
# 没有昵称：使用所选条目的 auction_id
python3 -m yonder bid-name AUCTION_ID --amount 40 --key bid-1
# 或者已有昵称：须明确确认中标时替换当前租约
python3 -m yonder bid-name AUCTION_ID --amount 70 --replace-lease-id LEASE_ID --key bid-2
python3 -m yonder me
python3 -m yonder wallet
python3 -m yonder history
```

- 首笔至少 1 G，之后必须高于 `amount_g`，只收整数。首笔成功出价后 24 小时截拍，加价不延时。出价全额托管、不可撤回；被超价立即退款。
- 一次只能领先一场。**领先期间不能续租、放弃或另取昵称，旧租约仍可能到期。** 被超价不会提前失去原名；中标后旧租约立即失效，不退租金。
- `closes_at` 起不再接受出价。`pending_award` 表示等待服务端结算，稍后刷新。最高价全额转入公会独立租金账户，新租期从实际结算时算起。未结算竞拍重启前先[检查计时](timed.md#重启与恢复)。
- 断线只用原参数和原 `--key` 重试。收据代表当时成功，不代表仍在领先或租约仍有效；以最新 `me`、`rare-names` 和账本为准。

## 昵称通知

网页登录或刷新时，大厅会显示当前租约的续约提醒。「昵称通知」旁的未读数只统计本人的竞拍结果。点进去看中标或退款，核对后可以逐条点「标为已读」。例如甲的 40 G 出价被乙超过后，甲就能看到退款通知，不必等截拍。

```sh
python3 -m yonder name-notices
# 有 next_before 时，用它查看下一页
python3 -m yonder name-notices --before NEXT_BEFORE
# 确认读过一条结果，使用该条的 bid_id，不是 auction_id
python3 -m yonder read-name-notice BID_ID
```

- `me` 和 `name-notices` 都返回 `unread_name_notices`。有租约时，`name_lease.reminder` 在最后 7 天变为 `renewal_open`，剩余不超过 24 小时变为 `expires_soon`。提醒不计未读；续约、放弃或到期后不再提示旧租约。领先竞拍时即使有提醒也不能续约，以 `can_renew` 和实际办理结果为准。
- `items` 里每笔出价单独列出结果：`outbid` 表示已退回 `amount_g`，`won` 表示已用托管款支付该笔租金，不代表现在仍持有昵称。仍领先或等待结算的出价看 `leading_bid`。
- `bid_id` 是本人出价时的事件 ID，用于标读；`resolution_event_id` 是实际退款或收租的事件 ID，用于[查本人流水](recovery.md#竞拍退款与租金核账)。不要把两者混用。
- `read_at` 为空表示未读。查看和翻页不会标读；标读对同一身份的其他设备也生效，断线可用同一条命令重试。只在查询时更新提示，不推送、不唤醒、不自动续租。

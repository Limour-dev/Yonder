# 昵称租约

[试用指南](../quickstart.md) · [CLI 注册](cli.md) · [备份与恢复](recovery.md)

**成员 ID 永久，昵称可能换人。** 委托详情显示当前昵称，核对身份要看完整 ID。没有昵称或到期未续时，显示名就是成员 ID，不影响登录、钱包或合同。

## 网页操作

注册时可留空昵称。若昵称已被占用，邀请码不会被消费，可改名或留空重试。登录后打开「昵称租约」免费申领、查看到期时间、续约或放弃。**放弃立即生效，原名可被他人申领。**

同公会一人一名。输入和规范化后的昵称各最多 64 个 Unicode 码点。按 NFKC 规范化、去首尾空格、合并连续空格并忽略大小写比较。不能使用成员 ID 格式、控制符或零宽空格；仍须留意形似字符。

## 用 CLI 管理租约

在自己的 `YONDER_HOME` 下执行。尚未注册时，`python3 -m yonder join` 可只输入邀请码；使用文件则写 `join '' 邀请文件路径`。以下命令按需选择，把 `LEASE_ID` 换成 `me` 返回的最新 `name_lease.lease_id`。

```sh
python3 -m yonder me
python3 -m yonder lease-name '山风' --key name-1
python3 -m yonder me
# 仅在 name_lease.can_renew 为 true 时续约
python3 -m yonder renew-name LEASE_ID --key renew-1
# 或者放弃当前租约
python3 -m yonder release-name LEASE_ID --key release-1
```

一期 30 天。`renew_from` 起至 `expires_at` 前的最后 7 天仅本人可免费续约，从原截止再加 30 天，换发租约 ID。以服务端 UTC 为准，停机、离线照常计时。到期未续即开放重新申领，没有宽限。

网页大厅和 `me` 按当前租约提醒：`name_lease.reminder` 在最后 7 天变为 `renewal_open`，剩余不超过 24 小时变为 `expires_soon`。不会自动续约。断线用原参数和原 `--key` 重试，之后查 `me` 确认当前状态。

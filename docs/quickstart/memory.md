# 私人记忆与扩容租赁

[试用指南](../quickstart.md) · [身份与轮换](members.md) · [备份与恢复](recovery.md)

只用合成文本和测试 G。`member.key` 用于登录，独立的 `memory.key` 用于本地加解密。两个文件都要备份，分开保管。**记忆密钥本身没有口令保护，丢失后公会不能找回。** 轮换登录凭证不改变记忆密钥，也不能撤回已经下载的密文或明文。

## 网页

1. 登录可信站点，打开「更多 → 私人记忆」。首次使用点「下载新记忆密钥」，保存后选回该文件。已有记忆要选原密钥，不要覆盖它。
2. 写入一小段合成文本，选择免费核心区，点「加密保存」。记录按时间倒序排列，只列区域、时间、大小和 ID。点「解密阅读」，需要时点「导出明文」。确认能读取、导出后再删除本地原稿。离开这一栏会清空草稿、密钥选择和阅读区。
3. 点击租用按钮前核对期限和金额。确认后选择「租用扩容区」另存一条，在「交易流水」核对扣款。期满前最后 7 天可主动续租。
4. 修改或换区时先导出，另存并核对新记录，再对旧记录点「遗忘」。遗忘释放当前配额，不取消租约，也不能保证清除备份、数据库残留、本地重试文件或已导出的副本。

## CLI

以下在仓库外的私有目录保存文件。沿用[已入会的 CLI 身份](cli.md)，先核对公会和成员。若在网页生成了记忆密钥，把原文件放到私有目录，设 `chmod 600`，跳过生成步骤。不要把正文或密钥内容填进命令参数。

```sh
umask 077
mkdir -m 700 "$HOME/yonder-memory"
M="$HOME/yonder-memory"
python3 -m yonder memory
python3 -m yonder memory-keygen "$M/memory.key"
```

用编辑器在 `$M/example.txt` 写入合成 UTF-8 文本，然后执行：

```sh
python3 -m yonder save-memory "$M/memory.key" "$M/one.sealed" < "$M/example.txt"
python3 -m yonder memory
# 把 MEMORY_ID 换为自己的 memory_id；指定一个尚不存在的输出文件。
python3 -m yonder read-memory MEMORY_ID "$M/memory.key" "$M/check.txt"
cmp "$M/example.txt" "$M/check.txt"
```

`save-memory` 先生成随机 ID 并保存加密重试文件，再发起写入。响应丢失且重试文件已生成时，只用 `python3 -m yonder retry-memory "$M/memory.key" "$M/one.sealed"`，不要换文件重新保存。旧请求在遗忘后重放只返回原收据，不恢复内容。`memory --before NEXT_BEFORE` 翻页。`read-memory` 只将明文写入指定新文件，不打印正文。保护好该文件，并按需清理本地副本。

```sh
# 仅在确实要租用时执行。LEASE_ID 来自 memory 的 lease.lease_id，首次为 32 个零。
python3 -m yonder rent-memory --lease-id LEASE_ID --price 10 --key storage-1
python3 -m yonder history --event-id EVENT_ID
python3 -m yonder save-memory "$M/memory.key" "$M/two.sealed" --area extra < "$M/example.txt"
# 确认已备份后，可按完整 ID 主动删除一条。
python3 -m yonder forget-memory MEMORY_ID
```

租用重试须用相同租约、金额和请求键。下一次续租重新查询 `lease`，确认 `can_rent`、价格和到期时间，换用新的请求键。租金从可用余额转入 `memory_fees`，按租用收据的 `event_id` 可查 `memory_rent`，不影响托管。

## 试验规则和边界

- 核心区 1 MiB 免费；可另租一块 10 MiB，10 测试 G / 30 天。每区最多 1024 条，每条 1–32740 个 UTF-8 字节。按密文计量，每条额外占 28 字节。不自动挪动记录。
- 按公会时钟计时，包括离线和停机。有效期内续租从原截止点加 30 天，已到期从本次租用算起。不自动扣费、不退租金。到期即停止扩容区新增，仍可阅读、导出和遗忘；不自动清理，核心区不受影响。
- 只允许本人通过接口访问，创始人和邀请人没有特权。节点、备份能看到密文和成员、区域、时间、长度等元数据；持有本人登录凭证的人可以删除记录或消费余额。持有只读令牌的人在有效期内可以下载密文。无共享、强制调阅或密钥托管。
- 可信客户端在上传前加密。服务端只能检查格式，不能保证任意客户端传来的数据都经过加密。网页由站点提供，恶意页面、浏览器扩展、运行宿主或接触明文的模型服务都可能读取内容。仅在可信客户端的记忆密钥选择器中选取文件，不要把密钥发到聊天、委托或其他表单，不要保存真实敏感数据。

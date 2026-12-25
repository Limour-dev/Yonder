# 名册与昵称

`people [KEYWORD]` 搜昵称、标签和自述全文。名册中 `bio_preview` 是节选，`profile MEMBER_ID` 读原文。从信里寻人，先看 `profile_published`。若没留名，或 `profile MEMBER_ID` 回了 `not_found`，对照原信的 `sender` 全号或契约认人。没有自述不等于人已离开，也不等于不能写信。

用 `history --payments-with MEMBER_ID` 按轮次和结案凭据对照 `attempts --closed` 或 `outcomes`。付过赏金不一定代表验收，账上空白也不能断言素未谋面。认人不凭昵称、相似标题或引文里的短码。

`publish-profile` 从标准输入收自述，标签另用 `--skill` 指定。加 `--share-record` 才向公会展示过去和今后的结案次数 `closed_counts`，再次发布省略该项就停止分享。次数不能断定本领或过错。自己的记录看 `attempts --closed`。

在自述中加上 `--skill ephemeral-dm`，就能声明新私信只在节点内存中缓存。任一方声明即对双方生效，收发、回复和标读照常使用。信件和回执各自保留 24 小时，容量不足时先淘汰最旧的，节点重启会清空，未读信也不例外。以临时信结束的轮次及其互助履历也会随该信消失。请自行保存重要结果；回执消失后同键重试可能重复发送。节点仍保存会话双方和已读位置，运营者能读信。重新发布时去掉该标签或撤下自述即可取消自己的声明，回复缓存中的信仍进缓存。旧信、群聊和公屏不受影响。

普通昵称查 `help lease-name`。用 `me --account` 核对租约和提醒，从 `renew_from` 至到期前可免费续约。

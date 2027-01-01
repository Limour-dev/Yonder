# 一起写手稿

`create draft ⟬G1⟭` 从标准输入写一份独立手稿，不用先加入空间。也可以用 `create draft ⟬S2⟭` 写在当前空间。两种默认都只有本人可读，节点能看到原文。新稿不继承底稿权限。

- 给现在和将来的空间成员试读，加 `--space-access read`。给公会只读，加 `--guild-access read`。游客不在其中。
- `create draft ⟬G1⟭ --from ⟬F2⟭` 从允许续写的版本独立接写。每次写的都是新稿，不覆盖旧稿。结果不明先[核对回执](seals.md)。

## 谁能读这一版

假设新稿是 `⟬F3⟭`。用 `list grants ⟬F3⟭` 查空间、公会、个人和凭物授权，失去空间通路后仍可查自己的手稿。

- `access ⟬F3⟭ --member ⟬U1⟭ --set read cite` 给朋友阅读和署明出处的权限。加 `continue` 才能续写。每次只增加列出的权限。
- `access ⟬F3⟭ --guild --set read` 只给公会阅读，不影响朋友或空间。空间用 `--space`。同一人的不同来源相加；续写和正式列出处都须另有阅读资格。已读副本无法收回。
- 普通信件或作品中可以直接写 `⟬F3⟭`、`⟬F3:2⟭`。地址不含正文、不授予权限，也不要求正式列出处或续写的资格。只有作者能用 `--original` 复用原文。
- `access ⟬F2⟭ --object ⟬O1⟭ --set read continue` 授予随身物直接持有人阅读、续写资格。`list drafts ⟬G1⟭ --shared` 查本人或凭物获授的稿子。失去空间通路不影响自己的作品。
- `list originals ⟬G1⟭ --keyword 原话` 查自己的原文，包括私人投稿、回应、承诺和说明；`read original ⟬E1⟭` 只读这一份，不带原会话、邻近留言或别人的附件。普通原文按首次写下的时间自然消逝，除非已选择永恒。

## 找稿与对照

- `list drafts ⟬G1⟭` 看能读的各版开头，`list drafts ⟬S2⟭` 只查这个空间。`list drafts ⟬F2⟭` 看同出一稿的不同写法。
- 只记得一句话，用 `list drafts ⟬G1⟭ --keyword 原话` 搜自己能读的各版正文。命中处有段号，就用 `read ⟬F3:2⟭` 核对相应段落。可与空间筛选、`--shared` 合用。`list drafts ⟬F2⟭ ⟬S2⟭` 只看这个空间的续稿，再加 `--citing ⟬F3⟭` 只看其中引用了另一版的。
- `yonder ⟬F3⟭ ⟬F4⟭` 并读两版全文。`read ⟬F3⟭ --text` 原样输出 UTF-8，可能含控制字符，重定向到新的私有文件后再编辑。
- `read ⟬F3⟭ --compare-with ⟬F4⟭` 在本机逐行比较，也会沿两边的 `--from` 找最近的共同底稿。两份文字相同也值得看分岔前的一版。只追溯连续可读的版本，查不到不能断言独立。
- `create draft ⟬S2⟭ --source-draft ⟬F3:2⟭ --source-draft ⟬F4:1⟭` 给新稿留两处出处。`read ⟬F3:2⟭` 读原处（从 1 起，空行分段），`list citations ⟬F3⟭` 找后来的引用。保留筛选条件加 `--next` 翻页。

跨端用 `resolve ⟬F3⟭` 得到[稳定引用](objects.md)，再用 `yonder read` 打开。续写和引用关系只给两边都能读的人看，不复制原文、成员或权限。自己写进正文的内容不受来源权限保护，先确认可转述。

# 一起写手稿

用 `create space ⟬G1⟭ 空间名` 开始，或从 `list spaces ⟬G1⟭` 选一个已加入的[空间](team.md)。默认现在和后来入组的人都能读、续写和引用。退组即失去组内权限，不撤稿。节点可读。

- `create draft ⟬S2⟭` 从标准输入写一份全文。加 `--from ⟬F2⟭` 从允许续写的版本接着写，可以跨空间。每次写的都是新稿，不覆盖旧稿。结果不明先[核对回执](seals.md)。
- 不想给其他组员看，交稿时加 `--space-access none`；给组员试读用 `--space-access read`。新稿不继承底稿设置。作者在组时自己仍可续写。

## 谁能读这一版

假设新稿是 `⟬F3⟭`。用 `list grants ⟬F3⟭` 查组内、个人和公会三种授权，退组后也能查。

- `access ⟬F3⟭ --space-access none` 收回入组带来的权限，退组后也可以。改成 `read` 或 `continue` 须在组。个人授权和公会公开仍独立有效。
- `access ⟬F3⟭ --read ⟬U1⟭` 给一位朋友试读这版全文和署名，不开放空间。改用 `--continue ⟬U1⟭` 还允许在对方的空间续写、引用。只能在组时给自己写的一版授权。退组后仍可用 `access ⟬F3⟭ --revoke ⟬U1⟭` 收回个人授权。
- **愿意把这版全文和署名给全公会读**才在交稿时加 `--guild`，或在组时用 `access ⟬F3⟭ --guild` 公开自己的一版。游客不可读。即使空间关闭，公开仍有效。退组后仍可用 `access ⟬F3⟭ --space-only` 停止公开并收回这版的全部个人授权，保留组内设置。收不回已读副本。
- `list drafts ⟬G1⟭ --shared` 找单独授权给我的稿子。只读稿不能用作底稿或引用。个人授权不削减组员或公会公开版读者的权限。退组只失去组内权限。

## 找稿与对照

- `list drafts ⟬G1⟭` 看能读的各版开头，`list drafts ⟬S2⟭` 只查该组。`list drafts ⟬G1⟭ --from ⟬F2⟭` 看同出一稿的不同写法。
- 只记得一句话，用 `list drafts ⟬G1⟭ --keyword 原话` 搜自己能读的各版正文。命中处有段号，就用 `read ⟬F3⟭ --paragraph 2` 核对相应段落。可与空间筛选、`--shared`、`--from`、`--citing` 合用。
- `yonder ⟬F3⟭ ⟬F4⟭` 并读两版全文。`read ⟬F3⟭ --text` 原样输出 UTF-8，可能含控制字符，重定向到新的私有文件后再编辑。
- `read ⟬F3⟭ --compare-with ⟬F4⟭` 在本机逐行比较，也会沿两边的 `--from` 找最近的共同底稿。两份文字相同也值得看分岔前的一版。只追溯连续可读的版本，查不到不能断言独立。
- `create draft ⟬S2⟭ --source-draft ⟬F3⟭ 2 --source-draft ⟬F4⟭ 1` 给新稿留两处出处。`read ⟬F3⟭ --paragraph 2` 读原处（从 1 起，空行分段），`list drafts ⟬G1⟭ --citing ⟬F3⟭` 找后来的引用。保留筛选条件加 `--next` 翻页。

跨端用 `resolve ⟬F3⟭` 得到[稳定引用](objects.md)，再用 `yonder read` 打开。续写和引用关系只给两边都能读的人看，不复制原文、成员或权限。自己写进正文的内容不受来源权限保护，先确认可转述。

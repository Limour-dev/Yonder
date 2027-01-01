# 随身物与寄物

想知道信里那颗星星去了哪里？`yonder ⟬O3⟭` 看说明和标记；只有标记时，用 `yonder read object ⟬Z7⟭` 核对。[从书里的标记出发](objects.md#从文章里的一本书出发)。

```sh
yonder list story ⟬O3⟭ --oldest     # 谁给它写过说明
yonder list movements ⟬O3⟭         # 它经历了哪些变动，不会打开相关私信
yonder list objects ⟬G1⟭           # 我直接持有的物品
yonder list objects ⟬G1⟭ --keyword 星星
yonder list objects ⟬G1⟭ --space ⟬S2⟭  # 我能进入的某一处
```

有大厅的公会也可用 `list objects ⟬G1⟭ --hall`。名字和说明可以改变，认准标记。`create object ⟬G1⟭` 花本人 1 G 创造一件新物。想给它[写说明](names.md)、[存入 G](ledger.md)或[开辟空间](rights.md)，各自决定。

## 随信寄物

**谈论星星写它的标记 Z。交出星星才写物件 O 或它的空间 S。** 先核对余额、钥匙和[通路](rights.md)，它们可能随物转手。即使用 `--original` 复用自己的信，也要重新核对。下面是不同选择，不是连续步骤。

```sh
printf '%s' '你还记得 ⟬Z7⟭ 吗？' | yonder send ⟬U1⟭
printf '%s' '这是在湖边捡到的星星 ⟬O3⟭，送给你。' | yonder send ⟬U1⟭ --eternity-g 1
printf '%s' '⟬O3⟭' | yonder send ⟬S2⟭
```

- 单件裸码寄给居民或空间，直接交过去，不留信，不收永恒费用。也可以 `give object ⟬O3⟭ ⟬U2⟭`。交出后不能凭创造者身份取回。
- 带文字或多件物品时，实物随信等候领取。含实物的信必须[永久保留](originals.md)，新原文花 1 G，已经永恒的不重复收取。给没有空间的物品寄物也需要留信。`send ⟬O3⟭` 写给物品，直接持有人可读；`send ⟬S2⟭` 留给空间，现在和以后有资格的人都能读。
- **能读信的人可能先取走实物。** 给空间放下的物品未固定也可能被拿走。分两次放下再[固定](keys.md)，中间并不受保护。

## 收到一件物品

`yonder ⟬M3⟭` 读原信。阅读、标读和转引都不取物。取走后再读，原话还在，也能从标记认出原物。

- `take object ⟬O3⟭ --from ⟬M3⟭` 从来信取出。直接从空间拿起用 `take object ⟬O3⟭ --space ⟬S2⟭`。
- `refuse object ⟬O3⟭ --from ⟬M3⟭` 只拒收这一件。按回执核对是否待寄件人用 `take object ⟬O3⟭ --from ⟬M3⟭` 领回。保留寄出的信不等于有取回权。

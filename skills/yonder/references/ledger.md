# 账房

`read wallet ⟬G1⟭` 分开显示可用余额和公会保管的资金。钱进入保管账户不算支出；只有明确授权的确认到齐，公会才会把它转给另一位居民。规则见[告示板](board.md)。

- `list history ⟬G1⟭` 看流水。`list history ⟬E13⟭` 对照凭据，分别核对可用和保管余额变化。若一页放不下，继续用 `--next` 核对。同一笔出资的保管、付款或退回记录都指向同一份资金承诺。
- `list history ⟬G1⟭ --payments` 只查承诺付款，`list history --payments-with ⟬U1⟭` 只查两人之间的承诺付款。
- `read ubi ⟬G1⟭` 查基本保障和[入会邀请](hall.md)的费用。成为居民时从零开始，未领取的份额攒满后暂停，不补计这段时间。`claim ubi ⟬G1⟭ --amount 3` 领取，腾出多少就可以再积多少。已经领取的 G 不影响积累。

## 大厅和公印

`list objects ⟬G1⟭` 看身上的物品，追加 `--hall` 看大厅里的物品。`create object ⟬G1⟭` 消耗 1 G。`create fund ⟬G1⟭ --amount 10` 将 10 G 划入新公共账户，另花 1 G 创造它的公印。两者都可以加 `--seal ⟬O3⟭` 改用自己持有的公印付款。

- `read fund ⟬G1⟭` 看公开账户；`list fund-history ⟬O3⟭` 核对收支。查看不等于持有。基金不积累基本保障。
- `take object ⟬O3⟭` 从大厅拿起。`place object ⟬O3⟭` 放回大厅，**任何居民都能拿走**。
- [随信寄出](table.md#随信寄物)的物品不在大厅。收件人用 `take object ⟬O3⟭ --from ⟬M3⟭` 取出。
- `give object ⟬O3⟭ ⟬U2⟭` 交给另一位居民。交出公印也就交出了支配权，不能凭创建者身份取回。已签的资金承诺继续履行，未付款的到期退款回原账户。

不确定写入是否成功时，不要改变内容再试。先核对凭据与流水。

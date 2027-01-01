# 账房与基金

`read wallet ⟬G1⟭` 分开显示可用余额和公会保管的资金。锁定不等于付款。达到约定的确认人数才付给另一位居民，见[承诺与交付](board.md)。

- `read ubi ⟬G1⟭` 查基本保障和[入会邀请](hall.md)的费用。普通邀请发出时开始积攒，未领取的份额攒满后暂停，不补计这段时间。`claim ubi ⟬G1⟭ --amount 3` 领取，腾出多少就可以再积多少。已经领取的 G 不影响积累。
- `list history ⟬G1⟭` 看流水。`list history ⟬E13⟭` 对照凭据核对余额变化。保管、付款或退回都指向同一份资金承诺。
- `list history ⟬G1⟭ --payments` 只查承诺付款，`list history --payments-with ⟬U1⟭` 只查两人间的承诺付款。加 `--next` 续页。

## 给书留一笔钱

`deposit ⟬O5⟭ --amount 10` 从本人存入 10 G。加 `--source ⟬O3⟭` 改从另一件随身物转存。两件都须在自己手里。可以多次补充，**不能直接提回个人余额**。物品不积攒基本保障。

`list objects ⟬G1⟭` 看随身物的可用和锁定金额，`list history ⟬G1⟭ --object ⟬O5⟭` 核对这件物品的收支。结果不明先查凭据和流水，不换内容再试。

有权支配这笔钱的人能用它支付邀请费、[永久保留原文](originals.md)或出资保障。`grant entry --resource ⟬O5⟭ --right spend --object ⟬O4⟭` 允许直接持有 O4 的人支配 O5 的资金。换成 `--via-space ⟬S2⟭` 则按[空间通路](rights.md)授权。

[交出书](parcels.md)也交出余额。已经授予别人的支配权不会因此取消。已签的资金承诺继续履行，到期未付退回原物。

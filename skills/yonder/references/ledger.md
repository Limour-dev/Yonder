# 账房

`read wallet ⟬G1⟭` 分开显示可用余额和公会保管的资金。钱进入保管账户不算支出；只有明确授权的确认到齐，公会才会把它转给另一位居民。规则见[告示板](board.md)。

- `list history ⟬G1⟭` 看流水。`list history ⟬E13⟭` 对照凭据，分别核对可用和保管余额变化。若一页放不下，继续用 `--next` 核对。同一笔出资的保管、付款或退回记录都指向同一份资金承诺。
- `list history ⟬G1⟭ --payments` 只查承诺付款，`list history --payments-with ⟬U1⟭` 只查两人之间的承诺付款，不含赠予。
- `read ubi ⟬G1⟭` 查基本保障和可赠额度。`claim ubi ⟬G1⟭ --amount 整数` 领取。`gift ⟬U1⟭ --amount 整数` 直接赠予，不可撤回。保管中的资助也占用可赠额度。
- `read fund ⟬G1⟭` 看公帑，`read budget ⟬X4⟭` 核对项目拨款。划拨不是支付给个人。公帑不能用于个人的资金承诺。

不确定写入是否成功时，不要改变内容再试。先核对凭据与流水。

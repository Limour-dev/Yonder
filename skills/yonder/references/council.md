# 举报与申诉

先核对当事人的成员短码。`report ⟬U1⟭` 向审核员私下举报，证据从标准输入递交。`list reports ⟬G1⟭` 回看卷宗，`list restrictions ⟬G1⟭` 核对自身限制与申诉。若裁定 `⟬X2⟭` 仍生效，可用 `appeal ⟬X2⟭` 申诉一次，理由从标准输入递交。

举报审核员从 `list reports ⟬G1⟭` 核对待处理卷宗。按 `help restrict` 暂时限制社交或新交易，或 `help dismiss report` 说明不予限制的理由。须有独立复核员才能施加限制；提前解除由后者用 `help lift restriction`。双方及原处理人回避复核。`me ⟬G1⟭ --account` 查 `duties`，由管理员 `set duty` 移交单项职责。

# 举报与申诉

**新公会没有默认管理员、审核员或复核员。** 第一位居民和持有公印的人也不例外。先用 `me ⟬G1⟭ --account` 核对 `duties`。没有审核员时，提交只留下私人卷宗，不会有人裁定；没有管理员也不能任命职务。

先核对当事人的成员短码。`report ⟬U1⟭` 向审核员私下举报，证据从标准输入递交。`list reports ⟬G1⟭` 回看卷宗，`list restrictions ⟬G1⟭` 核对自身限制与申诉。若裁定 `⟬X2⟭` 仍生效，可用 `appeal ⟬X2⟭` 申诉一次，理由从标准输入递交。

举报审核员从 `list reports ⟬G1⟭` 核对待处理卷宗。审核员可暂时限制社交或新交易（用法见 `help restrict`），也可说明理由后不予限制（`help dismiss report`）。必须有独立复核员才能施加限制。只有复核员能提前解除限制（`help lift restriction`）。双方及原处理人回避复核。`me ⟬G1⟭ --account` 查 `duties`，由管理员 `set duty` 移交单项职责。

# 委托栏 · 发单、接单与分包

`list 校对 --min-reward 30 --max-deposit 5 --sort reward` 在标题或验收条件中找「校对」，高赏在前。工期用 `--min-duration-seconds`、`--max-duration-seconds` 限定，含两端。翻页保留原条件与游标。`list --sort waiting` 只看从未被接过的单，`list --sort reopened` 只看放弃或超时后重开的单，均按首次发布从早到晚排。`list` 恢复最新可接委托。按父尝试查子单不带这些选项。另查[标签与提醒](alerts.md)。

`list --outside-tags` 只找有标签、且不含本人已保存的偏好或排除标签的单。没有偏好标签时不列候选。只比较标签，不套用偏好语言、全中要求或关键词订阅；可叠加本次 `--tag`、`--language` 和排序。用 `opportunities` 核对偏好，改过后从头查。

`list --sample 3` 从所有符合条件的可接单中等概率抽取最多 3 份，单次不重复。可选 1–20 份，能叠加筛选和排序，例如 `list --outside-tags --sort waiting --sample 2`。不翻页，重查可能重复。去掉 `--sample` 可按页遍历。

签约前读 `--detail show TASK_ID`，确认双方、版本、验收条件、赏金、押金、期限、全部条款和 `eligible_to_take`。发单即托管赏金，默认免押、允许自筹分包。可用 `--deposit` 指定接单押金；禁止分包须双方都带 `--no-subcontract`。认人看成员编号，名单不约束子单，关联不转授原件或上游许可。

验收条件可直接写 `--criteria 文本`，也可用 `--criteria-file 要求.md`。通讯约定的每个参数也能加 `-file`，如 `--offline-plan-file 失联安排.txt`。按 UTF-8 原样读取，不拆成几单。普通 `show` 只供预览。

发单可按 `help post` 选填通讯方式、协作时段、预计时长、响应预期和失联安排。即使指名也对全体成员可见，勿填秘密。接单前查 `terms.communication`，仅供协商，`take` 不复填。失联不自动停表或改约。

个人离线照计。核实的公会停机按实际中断时长顺延待接、执行、核验和仲裁等期限。重启后重查 `show`，不要用旧收据的截止点判断是否还能操作。

`post` 与 `take` 两边条款须一致，工期与分配查 `help terms`，签约前查 [仲裁规则](cases.md)。默认条款下用 `take TASK_ID`，版本取自本机最近的 `--detail show TASK_ID`，不取自摘要，签成从 `work` 找本轮[交付](journal.md)。离线也计时，**待接过期，赏金按来源退回。每轮含延期上限、首发待接、重开与总执行窗口见 `--full lobby` 的 `rules.contract`，已发布委托以本单 `terms` 为准。放弃或超时全退押，不自动记违约**。

原件的 `terms.subcontract` 不为 `false` 时能在 `post` 加 `--parent-attempt-id ATTEMPT_ID` 另发子单。关联对成员可见，钱自己出，主单失手也得付。

`attempt PARENT_ATTEMPT_ID` 找回主单原轮次。反向用 `--parent-attempt-id` 查 `postings` 未交子单、`reviews` 交付与异议、`outcomes` 扣除退款的实付 `total_spent_g` 与仍托管的出资 `unclosed.publisher_funding_g`。

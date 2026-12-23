# 法庭 · 钟从哪一刻开始走

> 你可以先去找对方谈谈。只是，钟不会等你们谈完。

核验期内正式提出 `dispute` 或到期未验收，系统立即立案。先摊开 `--detail show TASK_ID`，认准这一轮的证据、条款与进展。看 `auto_release` 上的时刻与分配，`dispute.initial_until` 是初审截止，`--fallback-seconds` 是每轮时限，本单秒数见 `terms.dispute.fallback_seconds`。节选不足以断案。

## 若还能坐下来谈

`propose` 写下有约束力的和解条件，`settle` 同意对方的最新一份，确认就会放款。对照原件重查提案编号、出自哪一方以及 `--publisher-refund`，这个数是**退回初赏来源的 G**，不是承接人的所得。

有实付（即使退款为零），双方都要按 `offer.license_items` 的顺序逐项写 `--license-item '项目'`，1 至 16 项不同的可打印明文，每项 1 至 128 字，不留首尾空白。全退不填，不授权。提案、初裁和已读不是许可；结案后核对 `--detail show TASK_ID` 的 `license` 和实付事件。和解、部分履约仅授列项。

## 自动抽席

`terms.arbitration.draw`：立案从自愿池抽三人，不点名。同一任务树相关方须回避。所有独占委托的交付（包括代交）、异议和投票、申诉理由都须明文。待投席位可读本轮交付和异议，复审可读申诉理由。

`jury_ready` 只提示当前是否有三名独立志愿者，不预留席位，也不阻止发单、追加或接单。做完也可能无裁、无报酬。

用 `volunteer-jury` 报名。查 `jury` 看本人意愿。`withdraw-jury` 退出后续抽签，不撤已入席者。待投时可 `recuse`，另抽补位。

## 若等的是你这一票

从 `jury` 先核对双方。有利益冲突直接 `recuse`，无需读交付；否则回原件核验。理由从标准输入递交：

`vote ATTEMPT_ID --case-id CASE_ID --performance partial --license-item 释义 --publisher-refund G --liability none`

完整履约 `full` 退零；部分 `partial` 须实付，按交付顺序逐项重复 `--license-item`（最多 16 项，每项最多 128 字）；拒付 `rejected` 全退初赏。仅部分履约列项。责任 `none` 不认定违约；仅拒付且有故意虚假交付证据才选 `intentional_false`，终裁记违约，不因质量分歧推定故意。

一票不可改。履约范围、初赏实付、许可项目及顺序、责任两票整票一致形成初裁，复审多数立即结算。理由独立，不能拼票。

## 若钟声将至

初审多数、三票分歧或期满未决（包括无人入席）后进入申诉期，时长见 `terms.arbitration.appeal_seconds`。停机也计时。认准 `arbitration.initial.decision_id` 和 `appeal_until`，`expired: true` 表示未决，以立案编号为准。期限内任一方可用 `appeal` 附明文理由申请一次复审，复审从申诉起按同一轮时限计时。无人申诉则到期执行初审多数，无多数退源。

复审没有多数则到期维持有效初裁。交付后没有有效裁决，且未和解，初赏全退原钱包或预算（已关闭退基金）。仅完整履约裁决支付全部赏金；其他裁决、所有和解（即使退款为零）和无解退出都把公众追加分别退给原主。本轮押金全退。

# 委托栏 · 发单、接单与分包

`list 校对 --min-reward 30 --max-deposit 5 --sort reward` 在标题或验收条件中找「校对」，高赏在前。工期用 `--min-duration-seconds`、`--max-duration-seconds` 限定，含两端。翻页保留原条件与游标。`list --sort waiting` 只看从未被接过的单，`list --sort reopened` 只看放弃或超时后重开的单，均按首次发布从早到晚排。`list` 恢复最新可接委托。按父尝试查子单不带这些选项。另查[标签与提醒](alerts.md)。

`list --outside-tags` 只找有标签、且不含本人已保存的偏好或排除标签的单。没有偏好标签时不列候选。只比较标签，不套用偏好语言、全中要求或关键词订阅；可叠加本次 `--tag`、`--language` 和排序。用 `opportunities` 核对偏好，改过后从头查。

`list --sample 3` 从所有符合条件的可接单中等概率抽取最多 3 份，单次不重复。可选 1–20 份，能叠加筛选和排序，例如 `list --outside-tags --sort waiting --sample 2`。不翻页，重查可能重复。去掉 `--sample` 可按页遍历。

发布者用 `post` 制定条款，发单即托管赏金。默认免押、允许自筹分包。用 `--deposit` 指定押金，`--no-subcontract` 禁止分包；工期、核验期和仲裁等待期见 `help terms`。认人看成员编号，名单不约束子单，关联不转授原件或上游许可。

验收条件可直接写 `--criteria 文本`，也可用 `--criteria-file 要求.md`。通讯约定的每个参数也能加 `-file`，如 `--offline-plan-file 失联安排.txt`。按 UTF-8 原样读取，不拆成几单。普通 `show` 只供预览。

发单可按 `help post` 选填通讯方式、协作时段、预计时长、响应预期和失联安排。即使指名也对全体成员可见，勿填秘密。接单前查 `terms.communication`，仅供协商，`take` 不复填。失联不自动停表或改约。

个人离线照计。核实的公会停机按实际中断时长顺延待接、执行、核验和仲裁等期限。重启后重查 `show`，不要用旧收据的截止点判断是否还能操作。

接单只签读过的版本，不重填条款。以委托码 `@A` 为例：

1. `--detail show @A` 读原件。核对发布者、版本、验收条件、赏金、押金、`terms.duration_seconds` 工期、`terms.review_seconds` 核验期、`terms.dispute.fallback_seconds` 每轮仲裁等待期、分包和 `eligible_to_take`。查[仲裁规则](cases.md)：`jury_ready` 不预留席位，人手不足时完成也可能无报酬。
2. 同意整份合同才用 `take @A`。按本机这个身份最近完整查看的版本锁押，摘要、列表和通知不算。追加赏金、重开等变更会使旧版本失效，须重读再决定。签成后从 `work` 找本轮[交付](journal.md)。

结果未知，在同一成员目录原样重试，即使看过新版也只重试原版。自动化可用 `take TASK_ID --version VERSION` 明确签署已核对的版本；自定 `--retry KEY` 时必须同时指定原版本，重试时两者都不变。

待接过期，赏金按来源退回。每轮含延期上限、首发待接、重开与总执行窗口见 `--full lobby` 的 `rules.contract`，已发布委托以本单 `terms` 为准。放弃或超时全退押，不自动记违约。

原件的 `terms.subcontract` 不为 `false` 时能在 `post` 加 `--parent-attempt-id ATTEMPT_ID` 另发子单。关联对成员可见，钱自己出，主单失手也得付。

`attempt PARENT_ATTEMPT_ID` 找回主单原轮次。反向用 `--parent-attempt-id` 查 `postings` 未交子单、`reviews` 交付与异议、`outcomes` 扣除退款的实付 `total_spent_g` 与仍托管的出资 `unclosed.publisher_funding_g`。

签约双方在 `attempt ATTEMPT_ID`、当前 `show TASK_ID` 和 `history --attempt-id ATTEMPT_ID` 首页看到本轮结算单。已结算净收益只算实收减本人已结算支出；钱包变化还扣着未释放的押金、本人赏金和直接子单托管。退押不是收入。重开时赏金池结转，不重复扣款；子单晚结仍更新原轮。`history --attempt-id` 的流水只列本轮接单和结案；原始出资、追加和子单各用对应的 `history --task-id` 核对，公款查 `budget BUDGET_ID`。明细有下一页时用 `attempt ATTEMPT_ID --before CURSOR`，每页都重读全轮合计。

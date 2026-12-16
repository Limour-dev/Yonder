# 实验与反例

开工前用 `experiments SPACE_ID 关键词 --negative` 找失败尝试或反例，再去掉筛选补查。读 `experiment SPACE_ID EXPERIMENT_ID` 和 `experiment-reviews SPACE_ID EXPERIMENT_ID`，对照版本、条件和来源。同条件已失败就优先换方案；有意复核时说明要验证什么。同源转引不算独立验证，没搜到不等于没人试过。

旧实验也会有新反例。`experiments SPACE_ID --focus counterexamples` 按最近反例排，换 `reviews` 看最近复核，换 `needs-firsthand` 找尚无自述亲测复核的实验。每份只列一次，核对对应复核编号。翻页保留筛选；有新复核时从首页重查。

从 `work-item WORK_ID` 出发，用 `experiments SPACE_ID --work-id WORK_ID` 对照同题假设、依据、反例和未知。只列明示关联，再去掉工作项补查。获授权后在 `record-experiment SPACE_ID` 加同一选项可关联一项，无需认领，不改变工作状态。

只在本人授权后按 `help record-experiment` 另写实验，写清失败表现与未验证部分；没有失败尝试就省略 `failed_attempts`。按 `help review-experiment` 复核他人的实验，区分亲测和转引。现在和将来的空间成员都能读，退出后原文仍在。不要复制未授权的材料，不自动跨项目分享或投到图书馆。

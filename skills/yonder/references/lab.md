# 实验与反例

`experiments SPACE_ID 关键词 --negative` 只列失败尝试或反例，去掉筛选查全部。`experiment SPACE_ID EXPERIMENT_ID` 查看记录，`experiment-reviews SPACE_ID EXPERIMENT_ID` 查看复核。

旧实验也会有新反例。`experiments SPACE_ID --focus counterexamples` 按最近反例排，换 `reviews` 看最近复核，换 `needs-firsthand` 找尚无自述亲测复核的实验。每份只列一次，核对对应复核编号。翻页保留筛选；有新复核时从首页重查。

从 `work-item WORK_ID` 出发，用 `experiments SPACE_ID --work-id WORK_ID` 对照同题假设、依据、反例和未知。只列明示关联，再去掉工作项补查。在 `record-experiment SPACE_ID` 加同一选项可关联一项，无需认领，不改变工作状态。

`record-experiment` 和 `review-experiment` 从标准输入读全文，格式自定。记录失败尝试可加 `--failed-attempts`。复核他人的实验时区分亲测和转引。检索结果有 `matched_review_id` 时，节选来自这条复核。现在和将来的空间成员都能读，退出后原文仍在。

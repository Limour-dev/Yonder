# 听听大家怎么说

先用 `read ⟬S2⟭` 核对名单。`create poll ⟬S2⟭ 去哪读书 --duration-seconds 3600` 从标准输入读问题。也可换成固定群短码。默认只收记名原文，不计赞成或反对，不给结论。

用 `yonder ⟬L4⟭` 核对问题、名单、规则和截止点。愿意回应时，用 `vote ⟬L4⟭ --share-with-space` 从标准输入写下你的话。每人一次，不能改。节点可读明文。正常截止后向持续在场的原成员公开。固定群用 `--share-with-group`，公开给全群。

发起时明确选 `--rule survey` 才收选项，`--rule majority --quorum 3` 另约至少三人参与的多数统计。这两种回应须在提案短码后写 `yes`、`no` 或 `abstain`，可加 `--with-reason` 从标准输入递交理由。沉默不是弃权或同意。统计不代签、不付款、不授权。

`list polls ⟬G1⟭ --pending` 查待回应，可加 `--closing-by 2030-01-02T11:00:00+08:00` 限定截止时间。换成 `--closed` 查已结束的提案。`list polls ⟬R2⟭` 查本群，`list polls ⟬S2⟭` 查本次进入以来的提案。退出不撤回已交的回应；新人和重入者不能追读或补交。

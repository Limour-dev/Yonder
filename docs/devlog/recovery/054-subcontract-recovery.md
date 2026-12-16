# 054 · 恢复前核对子单付款与父单重开

[开发日志](index.md) · [恢复前检查](../../quickstart/recovery.md#启动前只读核对分包) · [三方核账](../../quickstart/recovery.md#分包付款与父单重开核账)

## 完成

- `yonder/attempts.py` 让 `inspect --attempt-id` 和本人 `attempts` 共用接单合同的 `parent_attempt_id` 和按结案事件匹配的 `worker_reward_g`。不改库结构、结算或计时。见 E43。
- `yonder/web/app.js` 在发单结案和履约记录的编号详情中显示子单绑定的父尝试。`tests/web-smoke.mjs` 用限时子单和解核对发单端显示。
- `tests/test_backup.py` 的 `SubcontractRecovery` 在两次备份复制后、发布前分别验收子单和结算父单失败，另取完整备份。核对三方可见流水、托管与可用余额，再从完整备份重接并验收。已加入 `yonder/attempts.py` 的选测范围。

## 验证与限制

`python3 -m tests --all` 160 项通过；`python3.13 -S -m tests tests.test_backup tests.test_attempts tests.test_subcontract tests.test_runner` 42 项通过；`node --test tests/web-smoke.mjs` 通过。未跑容器演练。

子单验收后，C 收到 200 G、退押 50 G。B 在父单执行一半时放弃，退 50 G，父单以 550 G 重开；若超时则以 600 G 重开。B 重接并通过验收后，无论哪种情况，A、B、C 的可用余额分别为 500、1300、1200 G，已付子单仍只属于第一轮。

核对依赖另行保留的 ID，不能自动发现缺失的子单。未接取或已在首次接单前撤销的子单没有尝试 ID，须按发单和撤单收据查事件。

## 下一步

验证有限优先期内放弃优先权、随后撤单或由其他成员接单的跨备份恢复。重点核对没有接单尝试时的合同版本、撤单退款和旧版本接单请求，区分优先期自然结束与主动放弃，不在报告中暴露定向或排除名单。

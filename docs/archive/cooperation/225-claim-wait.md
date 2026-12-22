# 225 · 核对查询时的领款等待时间

[开发日志](index.md) · [操作步骤](../../quickstart/dispute.md#约定无异议领款) · [E174](../../decisions/cooperation.md#按尝试接续与筛选私聊)

待验收交付的详情和清单返回 `claim_wait_seconds`，按服务端查询时间计算剩余整秒。Web 把提醒放在正式交付正文上方；查私信不更新时间，对照时刷新委托失败就隐藏旧提示。Skill 和 Web 都以 `claim_ready` 区分不足一秒和已到期。不改合同、收据、权限或付款条件。

## 验证与下一步

- `python3 -m tests --list` 预览，`python3 -m tests --all` 首轮有 4 项跨时刻比较失败。恢复、加密重试、现场试做和 Skill 接续改为单独检查剩余秒数不增加，其余字段仍须相同。单跑这 4 项通过，重跑全量 69 个分片、512 项通过。覆盖起点前一微秒、恰好到期、异议和双方权限。
- `node --check` 检查 `cards.js` 和 `tasks.js` 通过。Firefox 运行 `node --test --test-name-pattern='^Worker profile|^Web ↔ CLI:|^Web: agree|^Delivery drafts|^Child review' tests/web-smoke.mjs`，6 项通过，覆盖对照与刷新失败、子单验收、领款和丢失收据后重试。
- 未部署。等待时间是查询时的结果，不是倒计时。下一轮独立试做观察发布者在离线回来、接单者已可领款时，能否区分可领取和已付款，并从结案事件核对实收。不能用本机联调代替跨机见证。

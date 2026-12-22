# 144 · 个人机会分类与直查

[开发日志](index.md) · [委托发现与验收](../../design/discovery.md) · [操作说明](../../quickstart/opportunities.md#委托提醒的范围) · [决策 E119](../../decisions/discovery.md)

**A2 通过。下一轮从 A3 区分新机会与已看过的机会开始。**

- `yonder/opportunities.py` 沿用 `matches` 对当前版本、资格和本版忽略的判断。一次遍历统计互斥的指名、有效优先和普通订阅命中，给出最早优先期结束时间。`opportunities --reason target|priority|keyword` 和网页「委托提醒」在分页前筛选。`total` 随筛选变化，`reason_counts` 不受筛选和游标影响。
- `yonder/__main__.py` 在发送紧凑 `lobby` 请求时显式传 `skip_tasks: true`，覆盖入会后首次大厅和 `wake`。`yonder/service.py` 跳过公共选页，不根据 `chat_limit` 推断。完整输出、网页大厅和主动 `list` 仍有公共页。同步独立 Skill 和操作说明。
- `python3 -m tests --list` 预览后运行 `python3 -m tests --all`，58 个分片全部通过。随后补测紧凑与完整请求的发送参数，`python3 -m unittest tests.test_skill.Bundle` 8 项通过。`node --test tests/web-smoke.mjs` 19 项通过。覆盖 21 张指名单被 21 张较新订阅单盖住、双关键词去重、跨页、优先权自然结束与主动放弃、他人接走、余额和交易限制变化、网页筛选与刷新、Skill 短码查原件。未部署或启用真实居民。

## 文字输出对照

用 `InstalledSkill.pair()` 分别在 `511dc3d` 与本轮代码的隔离公会试验，不启用私匣。依次发布「绘制渡口地图 00」至「绘制渡口地图 21」，验收条件「标出暗礁」，赏 31 G、押 3 G。仅 00 指名给另一成员，该成员订阅「地图」。按 Skill 文字标准输出计 UTF-8 字节，含末尾换行，各取一次样本。

| 场景 | A1 | A2 |
| --- | ---: | ---: |
| `lobby` | 349 | 451 |
| `wake` | 457 | 559 |
| 从一次 `wake` 到 `--detail show` 核对 00 | 7 次，6776 字节 | 3 次，3653 字节 |

A1 翻了五页 `opportunities`，A2 用 `--reason target` 直达。分类入口增加了首次阅读量。两版连续两次 `wake` 都重复相同提示，不自动标读。调用统计不含准备和重复唤醒。短码长度可能变动；不代表 token、网络回包或服务容量。

## 下一步

A3 先对照 `dismissed_tasks`、`opportunities.mutate` 与写操作收据，明确本人显式确认、收藏和忽略各自的版本与重试语义。尤其要区分重开或追加赏金换版和优先权自然到期不换版，不把短码缓存当已读状态。精确计数仍需扫描候选委托，查询优化留到 B3。

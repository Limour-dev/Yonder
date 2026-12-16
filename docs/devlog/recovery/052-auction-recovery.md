# 052 · 恢复前核对昵称竞拍与托管流水

[开发日志](index.md) · [恢复前检查](../../quickstart/recovery.md#启动前只读核对竞拍) · [成员核账](../../quickstart/recovery.md#竞拍退款与租金核账)

## 完成

- `yonder/server.py` 的 `inspect --bid-id` 在检查计时的同一只读事务内，按出价收据查领先记录和托管转出。只返回指定出价的状态，不启动扫描。见 E41。
- `yonder/names.py` 的 `name-notices` 返回 `resolution_event_id`，可直接用 `history --event-id` 查本人退款或租金流水。标读仍用原 `bid_id`。不改库结构、竞拍条款或结算。
- `tests/test_backup.py` 的 `AuctionRecovery` 在两次 SQLite 复制完成、发布前分别提交更高出价和授名，最后再备份一次。`tests/__main__.py` 将该组纳入昵称模块的选测范围。

## 验证与限制

`python3 -m tests --all` 156 项通过。`python3.13 -S -m tests tests.test_names tests.test_backup tests.test_runner` 32 项通过。未运行浏览器或容器演练。

甲出 40 G，乙在截拍前 1 微秒出 70 G。统一在截拍时刻检查三份快照，金额单位 G：

| 复制时点 | 甲 / 乙出价状态 | 甲 / 乙可用 | 竞拍托管 | 租金账户 |
| --- | --- | --- | --- | --- |
| 乙出价前 | `pending_award` / `missing` | 960 / 1000 | 40 | 0 |
| 乙出价后、授名前 | `outbid` / `pending_award` | 1000 / 930 | 70 | 0 |
| 授名后 | `outbid` / `won` | 1000 / 930 | 0 | 70 |

乙的出价事件中，甲只能查到自己的退款，乙只能查到自己的托管。乙的中标通知指向另一个授名事件。续租和下一轮竞拍不改变前一轮结果。只检查甲的收据不能发现遗漏的乙出价；`inspect` 不验证逐笔金额，仍须与库外留存记录对照。

## 下一步

验证限时尝试延期或主动放弃跨越备份窗口时，如何在启动扫描前识别遗漏的截止点变更，避免对旧快照中的押金再次罚没。核对分段退押、转入赏金与重开后的版本。

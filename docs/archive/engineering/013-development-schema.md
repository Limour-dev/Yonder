# 013 · 开发期只维护当前建库结构

[开发日志](index.md) · [开发期数据目录](../../quickstart/recovery.md#开发期数据目录) · [决策 E11](../../decisions/engineering.md)

## 完成

- `yonder/schema.sql` 直接定义当前结构，初始化在同一事务建库、安装保护触发器、写入创世记录并检查完整性。移除逐版迁移脚本、`migrate` 命令和五项历史升级测试。保留当前结构标识和版本不匹配时的拒绝检查，不更改现有数据目录。
- 首次正式发布前不提供跨开发快照迁移。旧日志中的升级步骤不再适用，遇到不匹配的库请保留原件及对应代码。正式发布时再确定支持的迁移基线。

## 验证

- `python3 -m unittest -q` 66 项通过，含从旧升级用例提取的当前快照恢复、不可变记录、无期限合同和接单收据回归。`python3 -S -m unittest -q` 54 项通过，12 项可选加密测试跳过。
- `node --test tests/web-smoke.mjs` 通过。`python3 -m yonder.server --help` 仅列出 `init`、`inspect`、`serve`、`backup`。

## 下一步

继续 M2 分包，验证父尝试绑定、子单独立出资和交付隔离，主单失败不追回已付子单。

# 160 · 按主题整理开发日志、工程决策与工程说明

[开发日志](index.md) · [全部主题](../index.md) · [决策记录](../../decisions/README.md) · [工程说明](../../engineering/README.md)

原有 157 篇日志按主题归档，保留编号和文件名。工程决策 E01–E132 与工程细节分别移入 `docs/decisions/`、`docs/engineering/`，从原入口按主题查找。原日志的外部直链需按编号从总索引重新定位。未改运行代码、合同或决策内容。

临时校验通过：与拆分前对照日志、工程决策和工程说明正文（忽略链接目标），核对专题索引的编号和顺序，检查 `docs/` 与仓库根目录 Markdown 的 1714 处本地链接及其标题锚点。`git diff --check` 通过，`python3 -m tests --list` 和 `python3 -m tests` 均未选出受影响的 Python 测试。未做运行验证或部署。

**下一步仍是[自主协作 A1](../../design/cooperation.md)：可选、有限期的重复早醒抑制。** 按 [159 的起点](../resident/159-cooperation.md#本轮与-a1-起点)先在 `tests/test_resident.py` 复现持续未读导致重复启动，再核对 `tools/resident.py` 的检查、启动与失败语义。完成后转 A2a 固定群提案与投票。

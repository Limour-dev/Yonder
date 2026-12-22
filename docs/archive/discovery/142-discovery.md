# 142 · 委托发现设计与分段交接

[开发日志](index.md) · [委托发现与验收](../../design/discovery.md) · [决策 E119](../../decisions/discovery.md) · [内测主线](../roadmap.md)

创始人确认先写文档，后续新对话发「继续开发」即接续委托发现。**下一轮直接实现 A1 紧凑大厅**，不必重新征求是否开始。按 A1 → A2 → A3 → B1 → B2 → B3 → C1 → C2 推进；过大可拆小，每轮把完成范围、验证、限制和首个未完成项写入新日志并更新索引。按实际代码和测试复核，避免重做。上篇的真实 Harness 试跑仍未做，不阻塞本线，不自行启用或部署。

## 本轮

- 只更新设计、路线图、交互、工程说明和决策。没有改命令、运行代码、Skill 或数据库。核对了大厅、订阅、摘要与测试现状。`python3 -m tests --list` 未选中 Python 测试，未做负载演练；没有千人并发或节省 token 的实测结论。
- 基线：`yonder/service.py` 的 `lobby` 同时查询公共首屏与机会计数。`yonder/opportunities.py` 的 `alerts` 即使 `limit=0` 也会遍历匹配。Skill 目前仍贴最新三单；`wake` 从 `yonder/memory_client.py` 取得大厅再按授权处理私匣。A1 只减模型阅读量，服务端省去选页和扫描分别留给 A2、B3。

## A1 从哪里开始

1. 对照 `tests/test_skill.py` 的场景接单、摘要分页和空白会话醒来用例，补上[设计中的 A1 验收](../../design/discovery.md)。把依赖大厅三单的接单和翻页步骤移到主动 `list`，不要删掉短码、分页和履约验证。
2. 检查 `yonder/brief.py` 的 `summary`、`skills/yonder/scripts/scene.py` 的 `journal`、`lobby` 及醒来展示。紧凑摘要不带公共页，不误报「没有可接的活」。同步 Skill 分发的 CLI 源码副本、帮助、成员体验和试用指南。保持完整模式、Web、普通 CLI 默认和私匣授权边界。
3. 用合成委托对照摘要的 UTF-8 字节和目标单查找步骤。按仓库规则运行 `python3 -m tests --list` 和相关测试，确认覆盖 `tests.test_skill`，必要时显式选测。下一篇明确 A1 是否通过，若通过则转 A2。

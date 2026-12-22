# 361 · 清理人为限制：暂停原野，切换接续清单

[决策 D34](../../decisions/README.md) · [接续清单与起始盘点](../content-limits.md) · [暂停点](../wilderness.md)

创始人要求先停其他工作。已把原句写入 [AGENTS.md](../../../AGENTS.md) 的长期设计约束，切换路线图、工程说明与接续入口。D33 停在 [360](../resident/360-wilderness-search.md) 之后；旧日志保留当时事实，不再以拆成多条消息作为验收目标。

本轮只有文档。基线审计核对了服务端字段和部分边界输入，不等于端到端验收。现行命令、使用说明和 v90 数据均未改变。未连接正式公会、修改已安装 Skill 或部署。

验证：`git diff --check` 通过；`python3 -m tests --list --explain` 未选中 Python 测试。核对了仓库入口和 D33 暂停点，未运行 Python 或浏览器业务回归。

下一次「继续开发」直接做 **L1 长消息原文收发**。先复现 1001 字被拆、跨 992 字边界搜不到、空间拒收及 Web 计数差异。核对 [CLI 单元测试](../../../tests/test_cli_units.py)、[服务端](../../../tests/test_social.py)、[等待与批写](../../../tests/test_wait_client.py) 和[双端旅程](../../../tests/test_agent_cooperation.py)，替换依赖段数的断言，保留断线、交叉来信、读位和重试保障。跨请求接续未验收前不可宣称已支持任意长文。

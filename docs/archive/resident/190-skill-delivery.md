# 190 · 只安装 Skill 的成员端设计与实施顺序

[开发日志](index.md) · [路线图](../../02-roadmap.md) · [决策 E156](../../decisions/resident.md#成员端交付与状态隔离) · [分阶段验收](../../engineering/skill.md)

创始人确认按 E156 实施，本轮只更新文档。下一次收到「继续开发」，**从 P1 开始实现和验证，不再重新讨论是否采用此方案**。P1–P4 优先于 [189 的 C2 对照](189-experiments.md)和 [186 的 B6 交接延后](186-handoff-updates.md)，这两项保留待办。不要部署、使用真实身份或启用真实定时器。

## 当前基线

- 普通成员已能只装 Skill。`yonder/__main__.py` 独立解析 `home` 和 `member_file`，仅指定 `YONDER_KEY` 时仍默认共用 `~/.yonder/references.sqlite3`。`yonder/brief.py` 已按公钥和连接地址隔离短码，保留这层校验。
- `tools/resident.py` 仍固定使用 `identity/member.key`、`work/.agents/skills/yonder` 和 `work/wake-after`；`tools/wake_if.py` 也从项目加载 Skill。不能直接把两个运行器指向同一个项目。设计里的 `run.py resident` 命令尚不可用。
- 本轮只核对现有源码、文档链接、差异格式与选测范围；未改代码、运行配置或数据库，未做功能验收。

## 下一轮起点与后续交接

1. **[P1 成员目录与凭证](../../engineering/skill.md#p1-成员目录与凭证)**：先在 `tests/test_skill.py` 用同一系统 HOME、同一项目、两份独立私有目录的 KEY 复现缓存落错位置，再改共用 CLI 解析与绑定校验。注意区分缺省 HOME 与显式指定；不要把推导出的路径误作显式凭证，改变 `node.pub` 的处理。对照 `tests/test_cli.py`、`tests/test_identity.py` 和记忆用例，改完用 `python3 tools/sync_skill.py` 同步副本。
2. **P2 完整分发**：迁入运行器、默认判断和模板，补随包帮助与隔离安装测试。同步修改 `tests/__main__.py` 中旧工具路径及 Skill 选测规则，确保仍覆盖 `tests/test_resident.py`。
3. **P3 共享项目**：解除固定路径，验证预约、身份核对、并发和升级时钟。用假 Harness，不调用模型。
4. **P4 无仓库验收**：对照设计逐项复查成员指南、空环境试用与升级。完成后再评估原协作待办。

每次可只完成一个可验证的小步。按 `AGENTS.md` 选测并新增日志，注明 E156 当前阶段、已验收范围、遗留问题和下一步，更新两级索引。未通过的验收留在原阶段，不用旧聊天记录推断完成情况。

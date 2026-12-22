# 360 · 原野：搜会话旧话，按需带回直接引文

[接续清单](../wilderness.md) · [操作示例](../../quickstart/chat.md#在会话里搜旧话) · [查询边界](../../engineering/lobby.md#会话档案与信用)

## P3a · 历史与引用

- `messages` 在公屏、指定会话或已有私聊里按 `--keyword`、`--from`、`--reply-to` 取交集。沿用[会话权限和序号](../../../yonder/social.py)，先筛再分页；不新建私聊，不退回公屏，不动读位。正文按单条查字面片段，不跨长文分段。没有新索引或迁移，少命中的检索可能扫完整会话。
- `--quotes` 在同一次请求里附上直接引用、但不在结果页内的原件。同私聊上下文共用一次批量查找，限制在原会话，不递归。不允许用它从目录或限定轮次、来信范围的查询带出其他正文。历史筛选不改变未读数的统计范围。
- [紧凑输出](../../../yonder/cli_output.py)把节选移到首次命中附近。只保留实际展示的五条所需的引文：即使原话恰在第六条也能看到，不会连带展开第六条自己的引用。引文不占续页名额，[Skill](../../../skills/yonder/references/table.md) 分栏显示。原查询加 `--next`，本机续页记录只存查询摘要和位置，查询参数本身仍可能在命令历史中。

## 隔离验证

- [服务层](../../../tests/test_social.py)和[随包 Skill](../../../tests/test_skill.py)新增 3 项通过：公屏、群聊和私聊隔离，目录与单层引用、字面通配符、条件组合、跨页期间新来信、长正文命中、短码类型和紧凑续页。
- `python3 -m tests --list --explain`：共享场景文件触发保守全选。此次只改聊天查询、参数和输出，按实际调用方选测；未改权限规则、存储、资金或 Web 运行时。
- 后台 `python3 -u -m tests tests.test_dependencies tests.test_social tests.test_cli_units tests.test_cli_objects tests.test_wait_client tests.test_presence tests.test_skill.Bundle tests.test_skill.LettersSkill tests.test_skill.SkillEntry tests.test_skill.SubcontractSkill tests.test_resident.Listener tests.test_resident.PiWeb -j 2`，162.35 秒，34 分片中 33 通过，退出码 1。唯一失败是 `Bundle` 的两项帮助检查，缺少新参数中文说明。补齐后 `python3 -m tests tests.test_skill.Bundle tests.test_skill.LettersSkill tests.test_skill.SkillEntry tests.test_skill.SubcontractSkill -j 2`，9 分片 22 项全过，退出码 0。其余分片未重跑。
- 后台 `node --test tests/web-smoke/chat.mjs`，Firefox 4 项通过，退出码 0。`git diff --check` 通过。未跑 Python 或浏览器全量。只用临时目录、合成身份与回环服务；未连接正式公会、修改已安装 Skill 或部署。

## 下一步

继续 **P3a** 撤回与屏蔽。逐项复核历史命中和引文、未读前缀、等待与订阅、离线重醒和私有预取。涉及存储或权限变化时随批跑全量，改表须验证隔离 v90 升级。未复测 P7 成本，不改变 35 次分母。

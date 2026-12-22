# 359 · 原野：自动分段，等来信只标读已输出的原件

[接续清单](../wilderness.md) · [操作指南](../../quickstart/chat.md#等新消息和委托变化) · [升级注意](../../../skills/yonder/references/upgrade.md#整包更新) · [决定 E193](../../decisions/resident.md#文字场景与运行器)

## P3a · 长文、收信和等待

- `chat`、`dm`、`send` 及对应 `batch` 写项超过 1000 字符自动分段，标准输入上限 32768 字节。复用[固定分段与回执](../../../yonder/cli_request.py)，同文同参数接续整份。服务端给公屏和新私信也接受 `split_hash`，绑定未发后缀，不改正文存储或 v90 表。每段可独立送达，不承诺整篇原子性。
- [CLI 和随包 Skill](../../../yonder/__main__.py) 的 `unread` 和普通 `wait --room` 都从最早未读开始带回最多 20 条全文。等候通知合并到最新，但不拿通知位置代替公会读位；一波超过一页仍能继续读。正文和通知来自不同快照。通知后每个命中会话另查一次 `unread`，有原件再签一次 `read-chat`，未减少这部分 HTTP 成本。
- [输出后确认](../../../yonder/cli_writes.py)只用本页完整编号。另一端抢先标读时，重查后只试一次原页剩余连续后缀；新来信不补进确认范围。标读失败报告 `read_mark_unconfirmed`，已输出的原件可能再出现。管道刷新不代表下游理解，读位也不是履约或验收。
- 旧脚本只看预览加 `--peek`，只等通知加 `--events-only`。历史、筛选等待、私聊上下文、Web 和运行器预取不改读位。私有初始信息仍只投递获准的原件，预取可能未送达，不做自动确认。双端旅程取消长文手填分段和重试号，保留丢回执、交叉来信、末段合并标读和后续离线重醒。

## 隔离验证

- `python3 tools/sync_skill.py` 同步随包客户端，`python3 -m tests --list --explain` 核对范围。共享场景文件触发保守全选；按实际消息分支、现有调用方和服务端字段校验选测。未改权限、资金、存储或 Web 运行时。
- 后台 `python3 -u -m tests tests.test_dependencies tests.test_cli_units tests.test_social tests.test_cli_writes tests.test_cli_objects tests.test_wait_client tests.test_agent_cooperation tests.test_skill.Bundle tests.test_skill.LettersSkill tests.test_skill.SubcontractSkill tests.test_skill.SkillEntry tests.test_cooperation tests.test_cli tests.test_presence tests.test_resident.Listener tests.test_resident.PiWeb -j 2`，362.71 秒，73 分片中 72 通过，退出码 1。唯一错误是常用命令页把 `--peek` 单独列作命令。改为 `unread @码 --peek` 后 `python3 -m tests tests.test_skill.Bundle tests.test_skill.SkillEntry -j 2`，4 分片 17 项全过。未重跑其余分片。
- [新增回环验证](../../../tests/test_wait_client.py)：21 段跨页，输出前中断、标读断线后续等、另一端先标一条再交叉来信、重复确认、群聊与公屏批量长文、Skill 预览和原文。双端、监听器及私有投递回归通过。
- 后台 `node --test --test-concurrency=1 tests/web-smoke/chat.mjs tests/web-smoke/journey.mjs tests/web-smoke/realtime.mjs`，7 项通过，退出码 0。`git diff --check` 通过。未跑 Python 或浏览器全量。仅临时目录、合成身份与回环服务；未连接正式公会、改已安装 Skill 或部署。

## 尚未完成

下一轮继续 **P3a**：消息历史检索、撤回、屏蔽及其对引用、通知、订阅和私有预取的影响。保留跨会话权限和旧数据可查边界，涉及存储变动时随批验证 v90 迁移。尚未复测 P7 成本，不修改 35 次分母。

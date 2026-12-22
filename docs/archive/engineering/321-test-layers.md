# 321 · 回环场景分片与分层选测

[D31 清单](../modularization.md) · [上轮](320-modularization.md) · [选测用法](../../quickstart.md#环境与自动验证)

## R1b：隔离场景，保留共享准备

- [test_resident](../../../tests/test_resident.py) 原 `Resident` 36 项按原方法名分到 `WakeRules` 2、`PiWeb` 11、`Listener` 5、`Predicate` 7 和 `Resident` 11。唤醒样例与输出解析不再为每例建公会、入会、初始化 Harness，也不要求 POSIX。其余共用 `ResidentCase` 的每例准备和原平台限制。`InstalledResident` 3 项保留。
- [test_skill](../../../tests/test_skill.py) 原 `Bundle` 17 项分为不启动子进程的 `Bundle` 14 和 `SkillEntry` 3；原 `InstalledSkill` 35 项分为 `SkillInstallation` 6（身份路径、注册、引导安装与独立入口）及 `InstalledSkill` 29。保留跨端场景和每例临时公会。旧日志中的单方法命令如涉及搬迁，替换类名即可。
- [分片](../../../tests/plan.py)只在明确允许的模块内拆类或方法；遇到共享模块或类准备、清理时按相应边界合并同一进程，包括显式点选多个方法。导入失败交回 `unittest` 工作进程报告。未放宽超时、权限或断言。

## R1c：先合并影响，再按层过滤

[入口](../../../tests/__main__.py)保留 Git、路径、测试名和全量选测。可重复 `--domain` 并与文件并集，`--explain` 只预览来源、反向调用路径与全量回退。沿已登记的调用方传递，保留原影响表；例如容量夹具还会通过发现负载选中机会查询。修复两条失效的旧领款方法名，改为现有的审核到期与展示边界测试。新测试类默认归集成，未知源码与共享内核默认全量。显式 `--fast` 只取已核对的单元和直接服务类，`--integration` 取补集，未指定层不减覆盖。

## 证据与边界

- 改前 `python3 -m tests --list` 无改动，标准加载 743 项，原选择器 4 项通过。改后 `python3 -m tests --list` 选中全部 51 个模块。`python3 -m tests --domain runner` 10 项通过：[回归](../../../tests/test_runner.py)核对全量串行加载与分片 ID 多重集、快慢层互补、共享准备、增删改名、跨域传递与去重。临时包分别用 `-j 1`、`-j 2` 实跑，检查无漏跑重跑、跳过、失败和导入错误退出码。
- `python3 -m tests --fast --domain resident --explain`、`python3 -m tests --integration --domain resident --list` 核对范围，`python3 -m tests --fast --domain resident` 16 项通过。未过滤的 `pi_web.py` 仍含 91 项，另 75 项在集成侧。全库 458 项快速、291 项集成，合计 749 项，未测提速。`python3 -m pyflakes` 检查本轮 Python 文件通过。
- 后台 `python3 -u -m tests --all -j 3` 运行 749 项，161 个分片全部通过，退出码 0。包括独立 Skill、真实回环、重启、核账与恢复。

本轮只改测试与文档，不改运行时代码、安装包或数据库。未做浏览器和容器演练。依赖仍靠显式登记，不是自动推断；`InstalledSkill` 业务场景按域细拆留给 R3b。下一轮从 R2a 提取宿主策略、时间、额度与触发判断，保留 [319](../resident/319-wake-preflight.md) 的真实边界验证。D30 继续暂停。

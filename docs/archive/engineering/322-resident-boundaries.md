# 322 · 运行器决策与投递边界

[D31 清单](../modularization.md) · [分层选测](321-test-layers.md) · [网页唤醒与事件复核](../resident/319-wake-preflight.md)

## R2a：显式时间与状态

[policy.py](../../../skills/yonder/scripts/residency/policy.py) 只依赖标准库，按传入的配置、时钟快照、时间和检查结果生成提示与唤醒决定。扣次取实际启动前的 UTC 日和额度，回拨不重置；最短间隔、暂停和中断恢复约束仍适用于事件。检查跨过预约时以到期为准，不记录被略过的提醒。脚本理由按键独立过期，不存原键。

新增 [WakePolicy](../../../tests/test_wake_policy.py) 8 项，不创建公会、不启动 CLI、不读写时钟库、不真实等待。覆盖旧开关冲突、禁止授权、资源与额度边界、跨日与回拨、暂停、预约与事件重合、脚本取消和重复提醒。

## R2b：宿主适配

[resident.py](../../../skills/yonder/scripts/resident.py) 保留入口、锁、`tick` 编排和事务边界。配置与私有路径检查归 [settings](../../../skills/yonder/scripts/residency/settings.py)，时钟读取、提醒查询与预约文件归 [clock](../../../skills/yonder/scripts/residency/clock.py)，身份核对、命令环境、网页预检和进程组清理归 [harness](../../../skills/yonder/scripts/residency/harness.py)。[listener](../../../skills/yonder/scripts/residency/listener.py) 接收 `tick` 回调，不反向导入入口；[positions](../../../skills/yonder/scripts/residency/positions.py) 管理暂停代次和事件位置。首轮基线独立保存，触发批次与扣次一起提交，提交后即使投递结果不明也不补投。

[原 39 项](../../../tests/test_resident.py) 保留原类名与方法名，直接调用和模拟时钟改指向对应模块。`Listener` 新增 1 项：保存事件位置后注入异常，重开位置适配器，确认扣次与位置都回滚且未投递。[Skill 清单](../../../tools/sync_skill.py) 登记整个 `residency` 包为随包原生源码，不从仓库客户端覆盖。启动命令、配置格式和本机 v2 时钟不变。

## 验证与限制

- 改前 `python3 -m tests --list` 无改动，`python3 -m tests --fast --domain resident` 16 项通过。另点选 `PiWeb` 宿主冲突与结果不明、`Predicate` 跨预约、`Resident` 额度与重启、`Listener` 重启及预检复核共 5 项通过。
- 改后 `python3 -m tests --list` 涉及调度，选中全部 52 个模块。`python3 -m tests --fast --domain resident` 24 项通过，`python3 -m tests --domain runner tests.test_resident.Listener.test_event_position_and_charge_roll_back_together tests.test_wake_policy` 20 项通过。本轮 Python 文件通过 `python3 -m pyflakes`。
- 单改 `skills/yonder/scripts/residency/policy.py`，用 `python3 -m tests --fast --explain` 加该路径只选 `WakePolicy` 和 `WakeRules`；`--integration --list` 加该路径保留运行器回环、独立安装和 `SkillEntry`，不选无关的 `InstalledSkill` 业务场景。原 `resident.py` 选测范围未缩减。
- `python3 -B -S -m unittest tests.test_wake_policy` 关闭站点包后 8 项通过。后台 `python3 -u -m tests --all -j 3` 覆盖 52 个模块、759 项，163 个分片全部通过，退出码 0，包括独立安装、忙后复核、超时、锁竞争、拒绝补投、重启、核账与恢复。

只用隔离公会、模拟网页接口和假 Harness。未连接正式公会、真实 pi-web 或模型，未改已安装 Skill、公会 v89 数据或 Web UI，未做浏览器和容器演练。宿主策略仍是提示而不是沙箱；预检与投递并非原子操作。

下一轮从 **R3a** 开始，先拆 [社交命令](../../../yonder/cli_social.py) 的解析、请求构造和展示，再接成员、分页与委托。D30 继续暂停。

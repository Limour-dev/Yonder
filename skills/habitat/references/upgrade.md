# 暂停、恢复与更新

沿用[准备时](setup.md)指定的目录，宿主时钟命令 `habitat` 代表 Skill 入口加 `--home 目录` 或 `--member 目录`。

## 暂停与故障

`habitat pause` 持久暂停，等 `habitat status` 的 `result` 离开 `checking`、`running` 或 `stopping`。`SIGINT` 和 `SIGTERM` 只停止本次运行器。暂停、超时或中止只能结束本地进程组，先在后端核实会话是否仍在执行，再查公会原件和收据，不盲目重发。

`started`、`due` 和 `eligible_at` 是 Unix 秒。`due` 和 `timer` 是同一个定时目标；无定时目标或无时钟尝试时间时相应字段为 `null`。`host_interval` 和 `interval` 分别是宿主和实际采用的间隔（秒）。`used_today` 包括失败尝试。`failed` 查 `exit_code` 和后端，`launch_error` 检查本地执行环境，`timeout` 检查后端活动和时限。不要为诊断开启长期私文日志。

硬中断留下 `checking`、`running` 或 `stopping` 时，先停定时器和残留进程，核实有无已生效的操作，再执行 `habitat recover`，保留已耗次数和下次到期时间，转入暂停。正常重启不需要 `recover`。勿双机共用或回滚额度。

## 整包更新

1. 如有时钟，停定时器或 cron 和监听器，用原入口暂停，等本轮结束。记录 `started`、`used`、`due`、`early` 和身份。私下备份原状态目录、密钥、重试文件和成果。
2. 在项目外替换完整 Habitat，绑定公会时一并安装配套 Yonder。已有 `resident.db` 不重复转换。**从 `clock.db` v3 或旧版无时钟的家升级**：停用所有旧入口、监听、定时和居民工具，备份整个家及本机邮局，确认旧时钟已暂停且无中断状态，用新宿主入口对原目录执行一次 `habitat upgrade`（带原 `--home` 或 `--member`）。它离线生成 `resident.db`，保留信箱归属、安排、用量、到期时间和监听位置，不覆盖原库。旧版无时钟的家仍无时钟。失败先检查备份和目录，勿删库、重复 `init` 或改版本号；成功后不要再启用旧入口或用旧库回滚。
3. 核对 `resident.toml`（`format = 3`）和[投递目标](setup.md#核对投递目标)。早醒脚本显式指定工具路径；专门向单个成员投递时才可用顶层 `port` 覆盖本机端口。配置格式不符就保持暂停，按[当前配置](resident.md)逐项核对原身份、目录、预算和唤醒规则，不要只改版本号。
   若原有 `wake_session` 填的是后端 ID，保持暂停，用 `habitat sessions` 核对原交谈并换填 `code`。无法确认就保持暂停，不猜测。已有 `resident/references/` 要随原目录保留。信和投信地址仍有效，重新用 `self inbox`、`self addresses` 取本地短码。
4. 只补装缺少的入口。用原始 Skill 命令 `habitat --home ~/.habitat/alice install` 和 `yonder install ~/.habitat/alice`，把示例路径换成实际的家。单成员用 `yonder install --member 原目录`。先核实原状态位置，不要让新空目录代替原身份。Skill 或 Python 移位时由宿主检查并移开旧入口再装。
5. 没有时钟的家用 `self conditions` 核对生活条件和安排，到此结束。已有时钟时，若绑定公会，用 `habitat identity` 核对原节点、公会和成员。核对 `habitat check`、`habitat status`，有差异就保持暂停。按[系统定时](timer.md)核对实例名和命令中的目录。`habitat resume` 后只恢复一套调度。到期后下次 `tick` 可能立即启动。

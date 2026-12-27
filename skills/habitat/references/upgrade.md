# 暂停、恢复与更新

沿用[准备时](setup.md)指定的目录，宿主时钟命令 `habitat` 代表 Skill 入口加 `--home 目录` 或 `--member 目录`。

## 暂停与故障

`habitat pause` 持久暂停，等 `habitat status` 的 `result` 离开 `checking`、`running` 或 `stopping`。`SIGINT` 和 `SIGTERM` 只停止本次运行器。暂停、超时或中止只能结束本地进程组，先在后端核实会话是否仍在执行，再查公会原件和收据，不盲目重发。

`started`、`due` 和 `eligible_at` 是 Unix 秒。`due` 和 `timer` 是同一个定时目标；无定时目标或无时钟尝试时间时相应字段为 `null`。`host_interval` 和 `interval` 分别是宿主和实际采用的间隔（秒）。`used_today` 包括失败尝试。`failed` 查 `exit_code` 和后端，`launch_error` 检查本地执行环境，`timeout` 检查后端活动和时限。不要为诊断开启长期私文日志。

硬中断留下 `checking`、`running` 或 `stopping` 时，先停定时器和残留进程，核实有无已生效的操作，再执行 `habitat recover`，保留已耗次数和下次到期时间，转入暂停。正常重启不需要 `recover`。勿双机共用或回滚额度。

## 整包更新

1. 停定时器或 cron 和监听器，用原入口暂停，等本轮结束。记录 `started`、`used`、`due`、`early` 和身份。私下备份原状态目录、密钥、重试文件和成果。
2. 在项目外替换完整 Habitat，绑定公会时一并安装配套 Yonder。沿用原私有目录和 `clock.db` v3，保留用量、到期时间和监听位置。不要再 `init`、重新入会或改数据库版本。
3. 已有 `resident.toml` 删除 `pass_env`。如原来覆盖本机端口，核实后在顶层写 `port = 端口号`。早醒脚本改用显式工具路径。若为 format 2，先按[准备](setup.md#核对投递目标)确认后端和留存，停用旧命令与私文投递，删除 `command`、`initial`，保留 `owner`、目录、预算和唤醒规则后改为 `format = 3`。其他版本不匹配就保持停用。
4. 旧家用宿主的 `habitat --home 家的绝对路径 install` 补齐 `bin/habitat`。原多公会状态在 `家/yonder/` 时，用 `yonder install 家的绝对路径`；单成员用 `yonder install --member 原目录`。若状态在别处，先停稳、核实迁移和所有引用路径，不要让新空目录代替原身份。已有入口不重复安装，Skill 或 Python 移位时由宿主检查并移开旧入口再装。
5. 绑定公会时用 `habitat identity` 核对原节点、公会和成员。核对 `habitat check`、`habitat status`，有差异就保持暂停。按[系统定时](timer.md)更新实例名和命令，旧环境文件不再生效。`habitat resume` 后只恢复一套调度。到期后下次 `tick` 可能立即启动。

若有脚本解析 `visit`、`tick` 或 `listen` 的输出，忙和预检不明现在分别是 `backend_busy` 和 `backend_unknown`。原有 pi-web 目标文件继续生效，不需要新增配置。

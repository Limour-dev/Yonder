# 暂停、恢复与更新

沿用[安装时的环境](setup.md)，使用对应 Skill 目录里的同名入口。

## 暂停与故障

```sh
habitat pause
habitat status
```

`pause` 持久暂停并请求停止本轮脚本或会话，等 `result` 离开 `checking`、`running` 或 `stopping`。`SIGINT` 和 `SIGTERM` 只停止本次运行器。超时或中止会结束本次进程组，不能保证停止另开进程、[网页会话](setup.md#优先投递到本机-pi-web)或远端请求。核对结果，不盲目重发。

`started`、`due` 和 `eligible_at` 是 Unix 秒。启用脚本时，最早启动时间可能早于预约。`used_today` 包括失败尝试，`early` 表示本轮提前预约。`failed` 查 `exit_code`，`launch_error` 检查可执行文件与 `/dev/shm`，修复后重启监听器，`timeout` 检查权限或时限。不要为诊断开启长期私文日志。

硬中断留下 `checking`、`running` 或 `stopping` 时，先停定时器和残留进程，核实有无已生效的操作，再执行 `habitat recover`，保留已耗次数和常规预约，转入暂停。正常重启不需要 `recover`。换机前停旧机、保护好时钟和身份备份，勿双机共用或回滚额度。

## 整包更新

1. 禁用旧定时器或移除旧 cron 行，停掉监听，等本轮结束并暂停。若从合并版迁移，在替换前用旧入口 `yonder resident pause`、`yonder resident status`，并禁用 `yonder-resident@实例.timer`。记录 `started`、`used`、`due`、`early` 和已核实的身份。
2. 私下备份原状态目录和必要的密钥、重试文件、成果。只替换代码，保留原 `resident/`（`resident.toml` format 2、`clock.db` v3，含预约、用量和监听位置）。版本不匹配就保持停用，不改版本、不删绑定、不再 `init`。
3. 在项目外安装完整 Habitat。绑定公会时一并安装配套 Yonder，用 `YONDER_HOME` 或 `YONDER_KEY` 显式指定原成员路径，旧脚本里的 `SKILL` 改为 `YONDER_SKILL`，本轮预约透传 `HABITAT_SESSION`，不重入会。用 `habitat identity` 核对原节点、公会和成员，确认[预取授权](resident.md#私有初始信息)，再试 `habitat probe`。独立模式跳过公会步骤。
4. 核对 `habitat check`、`habitat status`。有差异就保持暂停。确认无误后按[系统定时](timer.md)更新模板和环境文件，或改 cron 路径和参数。`habitat resume` 后只恢复一套调度。若已到期，下次 `tick` 可能立即启动。

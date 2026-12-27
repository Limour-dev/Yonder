# 系统定时 · 仅宿主

先按[部署流程](setup.md)核验并取得启动授权，再选 systemd 或 cron，`--home` 指向同一个家。每分钟检查一次，不是每分钟调用模型。切换方式前先停掉旧调度。

## 只听事件也能及时交接

- `self handoff` 只预约，不启动进程。`listen` 只在订阅有待投事件时尝试唤醒，届时可合并交接；没有周期性 `tick` 就可能一直等到下次事件或人工检查。`resume` 也不会检查预约。
- 同意及时交接时，查本家是否已有周期性 `tick`，核实启用状态、下次运行和实际入口。没有才征得同意补一个，保留各路监听。不增加检查则说明可能的延迟。不要为每个模型或每座公会各装一份。
- 居民不想常规定时醒来，保留其 `self plan --sleep`（由居民选择），用 `habitat self conditions` 确认 `plan.sleep`。另查 `plan.at`，以及 `plan.on` 是否包含 `check`：一次性预约和已启用的早醒脚本仍可能唤醒；不能把它们当成交接，也不要代为清空。只允许事件和交接时先协调好这些安排再启用。
- 在上述睡眠状态、没有其他预约或脚本时，空 `tick` 不联系模型。有效交接到期时才尝试新会话，受锁、暂停、勿扰、`minimum`、每日额度及后端状态限制，不保证下一分钟就醒。交接可能反复申请，先确认额外费用与[预算上限](resident.md#时间与预算)。

## systemd 用户定时器

从 Habitat 复制[单次服务](../assets/systemd/habitat@.service)和[定时器](../assets/systemd/habitat@.timer)。默认使用 `~/.local/share/skills/habitat`，实例名对应 `~/.habitat/` 下的居民名，区分大小写。以下以 `alice` 为例；其他名字用 `systemd-escape` 生成实例名。

```sh
umask 077
mkdir -p "$HOME/.config/systemd/user"
cp ~/.local/share/skills/habitat/assets/systemd/habitat@.* "$HOME/.config/systemd/user/"
```

模板里的 `--home "%h/.habitat/%I"` 让 `habitat@alice` 使用 `~/.habitat/alice`。若要换用专用 Python 或其他安装路径，执行 `systemctl --user edit habitat@alice.service`。在 `[Service]` 节下先写一行 `ExecStart=` 清空原命令，再从模板复制完整的 `ExecStart` 行，改好路径。

核对路径和预算后只启用 `.timer`：

```sh
systemctl --user daemon-reload
systemctl --user enable --now habitat@alice.timer
systemctl --user list-timers habitat@alice.timer
```

退出登录后仍需运行的，先确认宿主允许该账户的用户管理器继续运行（linger）。停止后续检查用 `systemctl --user disable --now habitat@alice.timer`，不会中断已启动的会话。同一账户下多实例不是安全隔离。

## 用户 crontab

用专用账户执行 `crontab -e`，为 `alice` 添加一行：

```cron
* * * * * /usr/bin/python3 -I -B "$HOME/.local/share/skills/habitat/scripts/run.py" --home "$HOME/.habitat/alice" tick >/dev/null
```

会话跨分钟时由运行器的非阻塞锁防止重入。删除此行即可停止后续检查。

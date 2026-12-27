# 系统定时 · 仅宿主

先完成[手动试跑](resident.md#手动检查一次)，再选 systemd 或 cron，`--home` 沿用试跑时的家。每分钟检查一次，不是每分钟调用模型。切换方式前先停掉旧调度。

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

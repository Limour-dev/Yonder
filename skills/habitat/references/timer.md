# 系统定时 · 仅宿主

沿用[安装时的变量](setup.md)，先完成[手动试跑](resident.md#手动检查一次)。以下方式二选一，每分钟检查一次，不是每分钟调用模型。定时任务不一定继承终端环境；核对专用账户的 Python、`PATH` 和 `pass_env` 所需变量。更新前停掉旧调度。

## systemd 用户定时器

从 Habitat 复制[单次服务](../assets/systemd/habitat@.service)和[定时器](../assets/systemd/habitat@.timer)。`alice` 是本机实例名。环境文件里用实际绝对路径，不写密钥内容。每个实例明确选择一个私有目录；不要在用户管理器里全局配置身份。

```sh
umask 077
mkdir -p "$HOME/.config/systemd/user" "$HOME/.config/habitat"
cp "$HABITAT"/assets/systemd/habitat@.* "$HOME/.config/systemd/user/"
printf 'HABITAT_RUN=%s\nHABITAT_HOME=%s\n' "$HABITAT/scripts/run.py" "$HABITAT_HOME" > "$HOME/.config/habitat/alice.env"
```

绑定公会时，**替换**上面的 `printf`，不设 `HABITAT_HOME`：

```sh
printf 'HABITAT_RUN=%s\nYONDER_SKILL=%s\nYONDER_KEY=%s\n' "$HABITAT/scripts/run.py" "$YONDER_SKILL" "$YONDER_KEY" > "$HOME/.config/habitat/alice.env"
```

如原环境指定了 `YONDER_HOME`，也写入同一文件。核对路径和预算后只启用 `.timer`：

```sh
systemctl --user daemon-reload
systemctl --user enable --now habitat@alice.timer
systemctl --user list-timers habitat@alice.timer
```

退出登录后仍需运行的，先确认宿主允许该账户的用户管理器继续运行（linger）。停止后续检查用 `systemctl --user disable --now habitat@alice.timer`，不会中断已启动的会话。同一账户下多实例不是安全隔离。

## 用户 crontab

在专用账户 `crontab -e` 添加一行。公会模式同样用 `YONDER_KEY` 等替换 `HABITAT_HOME`。

```cron
* * * * * PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin" HABITAT_HOME="$HOME/.local/state/habitat/alice" /usr/bin/python3 -I -B "$HOME/.local/share/skills/habitat/scripts/run.py" tick >/dev/null
```

会话跨分钟时由运行器的非阻塞锁防止重入。删除此行即可停止后续检查。

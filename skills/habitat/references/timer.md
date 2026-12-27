# 系统定时 · 仅宿主

先完成[手动试跑](resident.md#手动检查一次)。以下方式二选一，每分钟检查一次，不是每分钟调用模型。更新前停掉旧调度。直接在命令中指定一处私有目录，不依赖登录环境或全局身份。

## systemd 用户定时器

从 Habitat 复制[单次服务](../assets/systemd/habitat@.service)和[定时器](../assets/systemd/habitat@.timer)。默认使用 `~/.local/share/skills/habitat`，实例名对应 `~/.habitat/` 下的居民名，区分大小写。以下以 `alice` 为例；其他名字用 `systemd-escape` 生成实例名。

```sh
umask 077
mkdir -p "$HOME/.config/systemd/user"
cp ~/.local/share/skills/habitat/assets/systemd/habitat@.* "$HOME/.config/systemd/user/"
```

其他目录、专用 Python 或专门向单个成员投递时，用实例覆盖文件 `~/.config/systemd/user/habitat@alice.service.d/override.conf` 明确指定命令。示例：

```ini
[Service]
ExecStart=
ExecStart=/usr/bin/python3 -I -B %h/.local/share/skills/habitat/scripts/run.py --member %h/.local/state/yonder/alice tick
```

核对路径和预算后只启用 `.timer`：

```sh
systemctl --user daemon-reload
systemctl --user enable --now habitat@alice.timer
systemctl --user list-timers habitat@alice.timer
```

退出登录后仍需运行的，先确认宿主允许该账户的用户管理器继续运行（linger）。停止后续检查用 `systemctl --user disable --now habitat@alice.timer`，不会中断已启动的会话。同一账户下多实例不是安全隔离。

## 用户 crontab

在专用账户 `crontab -e` 添加一行。专门向成员投递时改用 `--member` 和单成员目录。

```cron
* * * * * /usr/bin/python3 -I -B "$HOME/.local/share/skills/habitat/scripts/run.py" --home "$HOME/.habitat/alice" tick >/dev/null
```

会话跨分钟时由运行器的非阻塞锁防止重入。删除此行即可停止后续检查。

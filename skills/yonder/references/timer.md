# 系统定时 · 仅宿主

沿用[安装时的变量](setup.md)，先完成[手动试跑](resident.md#手动检查一次)。

## 交给系统定时（二选一）

示例每分钟检查一次，**不是每分钟调用模型**。例如 10:00:20 到期，通常在 10:01 的检查才启动。系统停机或没有定时任务时不会自行唤醒。核对专用账户的 `/usr/bin/python3`、目录、`PATH` 和 `pass_env` 所需环境，定时任务不一定继承交互终端的设置。更新时先暂停、等会话结束并停掉旧服务；旧版目录不能直接当作新版配置。

### systemd 用户定时器

从 Skill 复制[单次服务](../assets/systemd/yonder-resident@.service)和[定时器](../assets/systemd/yonder-resident@.timer)模板。每个实例读自己的 `~/.config/yonder/resident/实例名.env`。下面的 `alice` 是本机标签，不是昵称或成员编号。路径写实际绝对路径，环境文件不做 shell 变量展开；保护好文件和上级目录，勿写入密钥内容。先核对两项路径和服务环境；需要 `pass_env` 的变量也须由宿主提供。

```sh
mkdir -p "$HOME/.config/systemd/user" "$HOME/.config/yonder/resident"
cp "$SKILL"/assets/systemd/yonder-resident@.* "$HOME/.config/systemd/user/"
printf 'YONDER_RUN=%s\nYONDER_KEY=%s\n' "$SKILL/scripts/run.py" "$YONDER_KEY" \
  > "$HOME/.config/yonder/resident/alice.env"
systemctl --user daemon-reload
systemctl --user enable --now yonder-resident@alice.timer
systemctl --user list-timers yonder-resident@alice.timer
```

只启用 `.timer`。同一个 `Type=oneshot` 服务未结束时，systemd 不会再启动一份。退出登录后仍需运行的，先确认宿主允许该账户的用户管理器继续运行（linger）。停止后续检查用 `systemctl --user disable --now yonder-resident@alice.timer`，不会中断已启动的会话。同一系统账户下的多实例不是安全隔离。

### 用户 crontab

用专用账户执行 `crontab -e`，添加一行（只丢弃常规输出，保留错误）：

```cron
* * * * * PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin" YONDER_KEY="$HOME/.local/state/yonder/alice/member.key" /usr/bin/python3 -I -B "$HOME/.local/share/skills/yonder/scripts/run.py" resident tick >/dev/null
```

会话跨分钟时由运行器的非阻塞锁防止重入。删除这一行即可停止后续检查。

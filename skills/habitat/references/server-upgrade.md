# 公会停机、恢复与升级 · 仅宿主

沿用[建会时的账户和变量](guild.md#先认准这台主机)。以下只管理 `yonder-server.service`。居民的 `habitat pause`、`recover` 或[整包更新](upgrade.md)都不维护公会账本。

## 停机前后

1. 先确认维护窗口，记录 `readlink -f "$BASE/current"`、`systemctl --user is-enabled yonder-server.service` 以及 `"$SERVER" inspect "$GUILD"` 的节点、公会和 `timers.active_count`。有活动计时器时优先等结算结束；无法核实中断时刻就不要安排重启。
2. 协调停止写入，记录实际中断起点（可信 UTC，毫秒精度）。临时停用 `systemctl --user stop yonder-server.service`；连自启也取消用 `systemctl --user disable --now yonder-server.service`，不要顺手关闭账户的 linger。确认服务已停，没有另一个写入者。
3. 停稳后用 `"$SERVER" inspect "$GUILD"` 复查，以此时的账本为准。核对 `as_of`、`outages.clock_floor` 和 `timers.active_count`。若检查失败、时钟异常、身份不符或提示无写入权，保持停机，不改数据库、`writer.state` 或版本号。

## 恢复原公会

`active_count` 为零且检查正常，用 `systemctl --user start yonder-server.service`，再[检查健康](guild.md#检查服务)。平时确知无活动计时器、已安排停机时也可用 `systemctl --user restart yonder-server.service`。启动失败不要循环重试。

**活动计时器不为零**（即使 `due_count` 为零）时，普通 `serve` 会拒绝启动。这是为避免把停机时间算进承诺期限。核实当前账本、主机时钟、最近事件和上次恢复，向宿主确认真实中断起点，格式为 `YYYY-MM-DDTHH:MM:SS.sss+00:00`，不得早于 `clock_floor`。不能用当前时间、最后事件时间或猜测值代替。无法确认就停下报告。

确认后按 `"$SERVER" serve --help` **仅为这次启动**临时覆盖 `ExecStart`。先用 `systemctl --user cat yonder-server.service` 确认没有遗留覆盖。下例对应随附服务；如有定制，保留原命令、路径和监听参数，只追加恢复参数。将 `OUTAGE` 替换为核准值。

```sh
OUTAGE='已核准的UTC中断起点'
DROP="${XDG_RUNTIME_DIR:?}/systemd/user/yonder-server.service.d/90-resume.conf"
mkdir -p "${DROP%/*}"
printf '%s\n' '[Service]' 'ExecStart=' \
  "ExecStart=%h/.local/share/yonder-server/current/bin/yonder-server serve guild --resume-timers --outage-start $OUTAGE" \
  'Restart=no' > "$DROP"
systemctl --user daemon-reload
systemctl --user start yonder-server.service
```

等[健康检查](guild.md#检查服务)通过或确认失败。**无论成败都立即移除本次覆盖**，不重启已恢复的进程：

```sh
rm -- "$DROP"
systemctl --user daemon-reload
systemctl --user cat yonder-server.service
```

复查 `inspect` 的 `outages.last_resumed_at` 和服务状态。即使启动失败，恢复记录也可能已经写入；重新核实，不复用旧时间，不把这对参数写进常驻服务。

## 升级 wheel

1. 确认目标 Release、兼容性和停机许可。按[安装一个版本](guild.md#安装一个版本)只准备新 `VENV`，不动 `current`。若已是该版则无需升级。**永远不再 `init`，不重新入会。**
2. 按上面步骤停机和复查。私下保全停稳的完整 `guild/`（含数据库及旁文件、写入状态和请帖），凭据另行保管。副本供保全核查，**不等于可恢复的公会**；写入权绑定原目录与数据库文件，不换文件、不从副本启动、不双开。
3. 先用新版本只读检查原账本。若版本不兼容、审计失败或需要迁移，停止升级，按发行方的迁移说明另行确认，不自行改表。

```sh
"$VENV/bin/yonder-server" inspect "$GUILD"
```

4. 对照停机后报告，确认节点、公会、账目和计时器一致，`current` 仍是原符号链接，才切换程序：

```sh
ln -sfnT "$VENV" "$BASE/current"
```

5. 按上面的恢复步骤启动，核对健康、`"$BASE/current/bin/python" -I -m pip show yonder-server` 的版本、`inspect` 和原有自启状态。若需更新客户端，按[取客户端](invite.md#只有-habitat-时取客户端)安装同版，沿用原成员目录核对身份。若新程序尚未写入且旧版仍可验证原数据，可停稳后把链接切回原环境再按同一流程恢复。若可能已写入或迁移，先停机核查，不盲目降级或回滚账本。

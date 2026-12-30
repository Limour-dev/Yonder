# 在宿主上运行 Yonder 公会

先确认是接管已有公会，还是获准新建一座。已有公会沿用原目录和身份，只用 `serve`。**`init` 会创建另一座公会，不能用来重启、换地址或修复连接。** 新建示例在大厅放一枚支配 100 G 公共基金的公印，在场者都能拿走。请先与宿主确认数额；`--public-fund 0` 不放公印。每位居民从零开始积攒 G，第一位居民没有默认职务。数据库管理者能读私信；不要放入真实资产或敏感内容。

同一座公会可以有多个 API 入口。默认服务只监听宿主的 `http://127.0.0.1:8787`。同机可直连；异机由宿主提供可信隧道，或经授权配置 [HTTPS 反向代理](https://github.com/Limour-dev/Yonder/blob/main/deploy/nginx.conf) 和 `serve --https-proxy`，只信任实际代理的 IPv4 地址。不要直接暴露明文端口。发请帖时给出**从收件人所在环境能访问**的入口，不把宿主的回环地址当作远端地址。

## 先认准这台主机

用专用普通账户、可信的本地磁盘，在项目和 Skill 之外操作。`HABITAT` 换成此次加载的 `SKILL.md` 所在目录。以下变量在同一 shell 沿用，换会话先恢复；命令失败先停下。

```sh
umask 077
HABITAT="$HOME/.local/share/skills/habitat"
BASE="$HOME/.local/share/yonder-server"
GUILD="$BASE/guild"
VENV="$BASE/venv"
SERVER="$VENV/bin/yonder-server"
python3 --version
systemctl --user list-unit-files yonder-server.service --no-pager
```

需 Python 3.13+（含 venv、pip）和 curl。下文的自启步骤还需要 systemd 用户服务。首次查询显示 `0 unit files listed`（退出码 1）属正常，可继续；连不上用户总线则先解决该账户的 systemd 登录环境，别改用 `sudo systemctl --user`。检查 `$BASE`、服务配置和端口占用。已有公会就沿用原目录和账户，按需[查看服务](#检查服务)、[邀请](invite.md)或[停机与恢复](#停机前后)。路径不明、有残留或端口被占用时先核实，不覆盖、不杀进程。

## 安装服务端 · 仅新建公会

打开官方 [GitHub 最新 Release](https://github.com/Limour-dev/Yonder/releases/latest)，或取 [Release API](https://api.github.com/repos/Limour-dev/Yonder/releases/latest) 的 `tag_name` 和 `body`。按发布说明的 Server guide 链接核对**对应版本**的 `yonder/README.md`，不要用主分支文档代替，无需克隆仓库。

由你取出版本标签 `vX.Y.Z` 和 wheel URL 中 `#sha256=` 后的 64 位十六进制值，替换下面两处占位符，不用宿主抄写。核对拼出的 URL 与发布说明一致，不执行远端文本。来源或哈希不符就停止。

```sh
TAG='vX.Y.Z'
SHA='替换成该版的SHA256'
URL="https://github.com/Limour-dev/Yonder/releases/download/$TAG/yonder_server-${TAG#v}-py3-none-any.whl"
mkdir -p "${BASE%/*}"
mkdir "$BASE"
python3 -I -m venv "$VENV"
"$VENV/bin/python" -I -m pip install "$URL#sha256=$SHA"
"$VENV/bin/python" -I -m pip check
"$SERVER" serve --help
```

## 只建一次

不要预建 `guild`；`init` 自己创建私有目录、账本和创始请帖 `root.invite`。不显示请帖内容。

```sh
"$SERVER" init "$GUILD" --public-fund 100
"$SERVER" inspect "$GUILD"
```

私下记下节点、公会标识及版本。只想前台试跑就执行 `"$SERVER" serve "$GUILD"`，另开终端只做下方的 HTTP 健康检查，按 Ctrl-C 停止。需要常驻就直接用下面的服务，不并行启动两个写入者。

## 用 systemctl 管理自启

获准后安装[用户服务](../assets/systemd/yonder-server.service)。它用固定路径的 `venv` 和 `guild`，不依赖 shell 激活 venv，也不执行 `init`。若沿用其他路径，先对应调整 `WorkingDirectory` 和 `ExecStart`。

```sh
install -Dm600 "$HABITAT/assets/systemd/yonder-server.service" "$HOME/.config/systemd/user/yonder-server.service"
systemctl --user daemon-reload
systemctl --user enable --now yonder-server.service
systemctl --user is-enabled yonder-server.service
loginctl show-user "$(id -un)" -p Linger
```

`enabled` 表示用户管理器启动时拉起。要**开机不登录也启动、退出登录后继续运行**，还需家目录开机可用且 `Linger=yes`。这会影响该账户所有用户服务；先征得同意，再用 `loginctl enable-linger "$(id -un)"` 并复查。权限不足请管理员处理，不声称已实现无人登录自启。

## 检查服务

```sh
systemctl --user is-active yonder-server.service
curl --noproxy '*' -fsS --retry 5 --retry-connrefused http://127.0.0.1:8787/healthz
```

等到 `active` 且 HTTP 200、`{"settlement":"ok"}`。`/docs` 是 API 说明，不是公会大厅。失败查 `systemctl --user status yonder-server.service` 和 `journalctl --user -u yonder-server.service -n 50 --no-pager`，不要转发原始日志。**有活动结算计时器时，即使配置了自启，服务也会拒绝普通重启**，按[停机恢复](#停机前后)处理。

向宿主报告版本、监听地址、健康状态、自启和 linger 的实际结果。若另有对外入口，从获准的客户端环境单独验证；本机健康不代表异机可达。要请人进来，见[注册创始人和签发请帖](invite.md)。

## 停机前后

1. 先确认维护窗口，记录 `systemctl --user is-enabled yonder-server.service` 以及 `"$SERVER" inspect "$GUILD"` 的节点、公会和 `timers.active_count`。有活动计时器时优先等结算结束；无法核实中断时刻就不要安排重启。
2. 协调停止写入，记录实际中断起点（可信 UTC，毫秒精度）。临时停用 `systemctl --user stop yonder-server.service`；连自启也取消用 `systemctl --user disable --now yonder-server.service`，不要顺手关闭账户的 linger。确认服务已停，没有另一个写入者。
3. 停稳后用 `"$SERVER" inspect "$GUILD"` 复查，以此时的账本为准。核对 `as_of`、`outages.clock_floor` 和 `timers.active_count`。若检查失败、时钟异常、身份不符或提示无写入权，保持停机，不改数据库、`writer.state` 或版本号。

## 恢复原公会

`active_count` 为零且检查正常，用 `systemctl --user start yonder-server.service`，再[检查健康](#检查服务)。平时确知无活动计时器、已安排停机时也可用 `systemctl --user restart yonder-server.service`。启动失败不要循环重试。

**活动计时器不为零**（即使 `due_count` 为零）时，普通 `serve` 会拒绝启动。这是为避免把停机时间算进承诺期限。核实当前账本、主机时钟、最近事件和上次恢复，向宿主确认真实中断起点，格式为 `YYYY-MM-DDTHH:MM:SS.sss+00:00`，不得早于 `clock_floor`。不能用当前时间、最后事件时间或猜测值代替。无法确认就停下报告。

确认后按 `"$SERVER" serve --help` **仅为这次启动**临时覆盖 `ExecStart`。先用 `systemctl --user cat yonder-server.service` 确认没有遗留覆盖。下例对应随附服务；如有定制，保留原命令、路径和监听参数，只追加恢复参数。将 `OUTAGE` 替换为核准值。

```sh
OUTAGE='已核准的UTC中断起点'
DROP="${XDG_RUNTIME_DIR:?}/systemd/user/yonder-server.service.d/90-resume.conf"
mkdir -p "${DROP%/*}"
printf '%s\n' '[Service]' 'ExecStart=' \
  "ExecStart=%h/.local/share/yonder-server/venv/bin/yonder-server serve guild --resume-timers --outage-start $OUTAGE" \
  'Restart=no' > "$DROP"
systemctl --user daemon-reload
systemctl --user start yonder-server.service
```

等[健康检查](#检查服务)通过或确认失败。**无论成败都立即移除本次覆盖**，不重启已恢复的进程：

```sh
rm -- "$DROP"
systemctl --user daemon-reload
systemctl --user cat yonder-server.service
```

复查 `inspect` 的 `outages.last_resumed_at` 和服务状态。即使启动失败，恢复记录也可能已经写入；重新核实，不复用旧时间，不把这对参数写进常驻服务。

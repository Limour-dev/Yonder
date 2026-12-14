# Docker Compose

[试用指南](../quickstart.md) · [网页入会](../quickstart.md#webui-和-skill) · [备份和恢复](recovery.md)

仅供隔离演练。用近期 Docker Engine（建议 28+）与 `docker compose` 插件，在仓库根目录、独立项目名和全新命名卷上操作。确认 Docker 指向本地受信引擎，端口 8787 空闲；不要用主机网络、共享容器网络或公网映射。**不要在宿主直接使用 `--container`**，它会监听所有 IPv4 接口。

**自动演练（可选）**：Linux 本地 Unix 套接字环境下，准备好 Python 3.11+ 和 SQLite 3.37+，运行 `python3 -m tests.compose_smoke`。首次构建需拉取基础镜像。脚本独立生成 `yonder-drill-…` 项目名，完成交易、容器重建、在线备份、重启保护和宿主恢复，结束时清理该项目的容器、网络、卷和本地构建镜像。若强制中断，按输出的随机项目名核实残留资源，不要清理其他公会。

## 首次启动

```sh
umask 077
mkdir -m 700 "$HOME/yonder-m1"
export COMPOSE_PROJECT_NAME=yonder-preview
docker compose config -q
docker compose build
docker compose run --rm guild init /data/guild --grant 1000 --rare-name '远方'  # 仅首次
docker compose up -d --wait
docker compose cp guild:/data/guild/root.invite "$HOME/yonder-m1/root.invite"
chmod 600 "$HOME/yonder-m1/root.invite"
```

每一步成功再继续，首次 `init` 遇到已有目录会拒绝。用复制出的 `$HOME/yonder-m1/root.invite` [在网页加入公会](../quickstart.md#webui-和-skill)。数据卷挂载在 `/data`；成员密钥保留在各客户端。

## 停止与重启

用 `docker compose down` 停止，**不要加 `-v`**。后续在同目录、同项目名下 `docker compose up -d --wait`，无需再次初始化。

在途限时单或未结算的昵称竞拍会阻止重启。先查 `docker compose logs guild`，再用 `docker compose run --rm -T guild inspect /data/guild` 核对数据卷。参见[停机计时说明](timed.md#重启与恢复)，不要默认恢复计时。

## 重建和恢复演练

完成无期限单后，可做下列隔离演练。先记录 `me`、`wallet`、`history`，重建后核对；备份目标必须是新目录。仅在备份成功后复制，恢复只运行一份服务。

```sh
docker compose up -d --force-recreate --wait
docker compose exec -T guild python -m yonder.server backup /data/guild /data/snapshot-1
docker compose cp guild:/data/snapshot-1 "$HOME/yonder-m1/snapshot-1"
docker compose down
python3 -m yonder.server inspect "$HOME/yonder-m1/snapshot-1"
python3 -m yonder.server serve "$HOME/yonder-m1/snapshot-1"
```

按[备份和恢复](recovery.md)核对恢复结果；若验收由 CLI 发起，可用原键原参数重放并核对余额不变。快照与卷会分叉，不要让两边继续收单。

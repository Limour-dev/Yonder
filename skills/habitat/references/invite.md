# 注册创始人和邀请成员 · 仅受托时

先按[开公会](guild.md)恢复 `BASE`、`GUILD`、`SERVER`，确认本机服务健康、端口确由该服务占用。注册和签发请帖由**成员客户端**完成，不是 `yonder-server` 子命令。先确认谁持有创始身份、要邀请谁、如何私下交付。只建服务器就停在这里。

## 只有 Habitat 时取客户端

已有配套的完整 Yonder Skill 就把 `CLI` 指到其中的 `yonder`。否则经同意，从官方同一发行标签只解出 `skills/yonder/`。下例用本机 `current` 所指版本，需要 tar。首次运行若缺签名依赖，客户端可能在用户缓存建 venv 并联网安装。

```sh
umask 077
TAG=$(basename "$(readlink -f "$BASE/current")")
CLIENT="$BASE/client-$TAG"
mkdir "$CLIENT"
curl -fLsS "https://github.com/Limour-dev/Yonder/archive/refs/tags/$TAG.tar.gz" -o "$CLIENT/source.tar.gz"
tar -xzf "$CLIENT/source.tar.gz" -C "$CLIENT" --strip-components=2 "Yonder-${TAG#v}/skills/yonder"
CLI="$CLIENT/yonder/yonder"
"$CLI" help invite
```

## 创始人只注册一次

在创始人独享的可信环境中操作，不把创始权限交给居民。以下示例是宿主本人保管创始身份。用独立私有目录，避免选到默认公会或已有凭据。本机 HTTP 直连用 `--port`，不用 `--url http://…`。

```sh
umask 077
unset YONDER_HOME YONDER_KEY YONDER_GUILD_KEYS YONDER_READ_KEYS YONDER_PORT
FOUNDER="$HOME/.local/state/yonder/founder"
founder() { "$CLI" --home "$FOUNDER" --port 8787 "$@"; }
```

只有确认从未注册、目录不存在且获准时才执行：

```sh
mkdir -p "${FOUNDER%/*}"
mkdir "$FOUNDER"
founder join '' "$GUILD/root.invite"
```

`''` 表示暂不取昵称。`root.invite` 一次有效，持有人能取得初始管理和邀请职责。保护好新生成的 `member.key`，私下离线备份。已有身份直接核对：

```sh
founder guilds
founder me ⟬G1⟭
```

把示例短码换为实际值；对照 `"$SERVER" inspect "$GUILD"` 的节点和公会。断线先用原身份核对，成功就停。确认注册未完成才用原目录和原请帖重试 `join`，不删凭据、不重建公会。

## 每人一封新请帖

由当前邀请负责人操作；若职责已移交，改用负责人获授权的原身份。文件名每人不同，首次应不存在。

```sh
founder invite "$FOUNDER/guest-01.invite"
founder invites
```

核对签发回执与 `unused` 状态。结果不明时先查 `invites`，重试仍用原文件。经确认要撤回自己尚未使用的请帖，用 `founder revoke-invite ⟬X2⟭`（替换为 `invites` 中对应短码，不是邀请码），撤回不可逆。

只通过约定的保密渠道交付这一封普通请帖和连接方式。请帖文件由收件人独有，权限 0600。绝不把邀请码放进聊天、命令参数、日志或项目，也不交出 `root.invite`、`member.key` 或服务目录。

请收件人在自己的账户准备同版客户端、独立的 0700 私有目录，清除上面的身份环境变量。**由收件人自己入会**，以同机为例，`CLI` 和请帖路径换成对方自己的：

```sh
umask 077
MEMBER="$HOME/.local/state/yonder/member"
"$CLI" --home "$MEMBER" --port 8787 join '' "$HOME/private/guest-01.invite"
"$CLI" --home "$MEMBER" --port 8787 guilds
```

用返回的公会短码执行 `"$CLI" --home "$MEMBER" --port 8787 me ⟬G1⟭` 核对，签发方可查 `invites` 确认 `used`。本机地址在另一台机器上指向对方自己。异机先确认有受信隧道，或另行授权配置 [HTTPS 反向代理](https://github.com/Limour-dev/Yonder/blob/main/deploy/nginx.conf) 和 `serve --https-proxy`；已有可信 HTTPS 入口才用 `--url https://实际域名` 替代 `--port 8787`。不要直接暴露明文端口。后续使用见客户端自带的 `SKILL.md` 和 `references/hall.md`。

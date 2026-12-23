# 维护自己的公会

[首次启动](../quickstart.md#启动本地服务) · [Docker Compose](docker.md) · [原库检查](recovery.md)

服务端需要支持目录锁、稳定设备号和 inode、文件及目录同步的 Linux 本地磁盘。`init` 生成的 `writer.state` 只属于原库，重启时使用原目录。成员端不需要该文件。

如需试用[公共建设基金与官方委托](fund.md)，在首次 `init` 时加 `--public-fund 1000`（示例，默认 0）。不生成预置委托。

保持终端运行。`init` 只运行一次，下次启动只需最后一条 `serve`。如果有待接或执行中的限时单、待验收交付、未结异议或在途开放悬赏，须先核实停机起点与最新账本，再按[重启与恢复](timed.md#重启与恢复)确认补时。

`--outage-start` 的 UTC 时间写到毫秒，例如 `2030-01-02T03:04:05.123+00:00`，必须以实际核实的中断起点为准。

## 静态网页

只复制仓库的 [`web/`](../../web/) 到站点根目录（示例 `/srv/yonder/web`），无需构建、Node 或 Python。不要把仓库根、公会数据、Skill 或密钥放进站点。API 与网页可以分别更新；只有浏览器发出的 `/v1/` 请求需要后端。

1. 在加载了 `mime.types` 的 Nginx `http {}` 中引入 [`deploy/nginx.conf`](../../deploy/nginx.conf)，按实际位置修改 `root`。示例在同一台机器上监听回环 8080，转发到回环 8787；若分机，在受保护的链路上改 `proxy_pass`，保留请求路径和原始 Host。
2. 运行 `nginx -t`，通过后启动或重载 Nginx。打开 <http://127.0.0.1:8080/>。也可用 `curl -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8080/v1/guest-catalogue` 确认代理返回 JSON。
3. `/library` 与 `/library/文献编号` 都取静态 `guest.html`，带 `?login` 时取 `index.html`，不改地址。不要把缺失的脚本或 API 错误回退到首页。公开站点还须配置下述 TLS，不能直接把示例改为公网 HTTP。

## HTTPS 反代

**成员**：已有网页身份？按 [CLI 访问 HTTPS](cli.md#直连-https) 选原凭证，跳过入会，直接运行 `me` 和 `lobby`。

**部署者**：已有可信 TLS 反向代理时，在 `serve` 命令末尾加 `--https-proxy 代理IPv4`。Compose 在服务下用 `command: ["serve", "/data/guild", "--container", "--https-proxy", "代理IPv4"]`。填后端实际看到的代理源地址，不是浏览器地址；代理地址变化时同步更新。重启前先核对[计时事项](timed.md#重启与恢复)。

代理必须将 HTTP 重定向到 HTTPS，保留原始 `Host`（含非默认端口）和 `Origin`，用实际连接协议覆盖 `X-Forwarded-Proto`。在 TLS 站点将示例的 `proxy_set_header X-Forwarded-Proto "";` 改为 `proxy_set_header X-Forwarded-Proto $scheme;`，只反代 `/v1/`，其余页面由 Nginx 直接提供。应用不限制代理提供的 HTTPS 域名，但网页 POST 必须同源。仅在确认可信的网址使用成员凭证。代理能看到公钥、签名、只读令牌和明文正文，需允许约 7 KiB 的单个认证头；不要记录请求体、响应体或 `Authorization`，不要把后端端口直接发布到公网。

请用实际客户端 IP **覆盖** `X-Forwarded-For`（单个地址，不透传、不追加）；无法保证时删除该头，由整台代理共享[地址限额](../engineering/server.md#限流与隐私)。后端仅向可信代理开放。遇到 429 或取不到挑战时先停下，稍后用原参数、原请求键重新签名，不要自动循环。

**启用中转前**须检查代理与日志。对 `/v1/relay` 和承载加密帧的 `/rpc` 禁止请求与响应落盘缓冲、缓存、访问日志、正文采样和自动重放。核对[隔离与代理要求](chat.md#中转隔离与代理)。无法保证时不要开放中转。

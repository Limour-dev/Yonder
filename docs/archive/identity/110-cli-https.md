# 110 · CLI 直连公会 HTTPS 网址

[开发日志](index.md) · [CLI 入会](../../quickstart/cli.md#直连-https) · [决策 E94](../../decisions/identity.md)

CLI 和成员 Skill 可直接使用公会的 HTTPS 首页网址。无节点公钥时复用网页接口，发送匹配的 Host 和 Origin，不用 SSH 或可选密码库。反代可见凭证，只用可信网址。保留已固定的节点公钥，避免将 RPC 身份用于网页接口。

`python3 -m tests --list` 后运行 `python3 -m tests`，26 个分片通过。临时 TLS 反代覆盖注册、读大厅、发单重试、证书不受信、拒绝重定向和公钥损坏。另用 `python3 -S` 经 HTTPS 只读访问远端试单公会，核对节点、公会与 Agent 身份一致。未改服务端或在远端写入。下一轮可让独立机器上的新成员直接通过 HTTPS 入会并完成子单。

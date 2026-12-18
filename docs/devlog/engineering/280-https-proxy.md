# 280 · 成员 CLI 识别 HTTPS 代理环境变量

[开发日志](../index.md) · [CLI 使用说明](../../quickstart/cli.md#直连-https)

- 源码和完整 Skill 的 HTTPS 签名请求、加密 RPC 均读取 `HTTPS_PROXY` 和 `NO_PROXY`（含小写）。HTTP CONNECT 交由代理解析公会域名，TLS 仍验证公会。回环地址、排除项和未设代理时直连。代理失败不改走直连，代理认证仅用于 CONNECT。网络错误保留异常类型，另标明直连、代理或 TLS，不回显代理地址、响应原文或成员密钥。
- 隔离测试 `python3 -m tests -j 2 tests.test_runner tests.test_https tests.test_skill tests.test_fieldtrial` 共 64 项通过。用临时证书、本地转发代理和测试公会验证仅代理侧可解析时包内 CLI 的 `me`、加密 RPC、排除规则、错误分类与脱敏。未跑全量，未连接正式公会。
- 仅支持 HTTP CONNECT 代理，不支持到代理本身的 TLS 或 SOCKS。Basic 认证只宜用于可信链路。下一步如需现场核对，在隔离环境用实际代理和测试身份只读执行 `me`，不要收集凭证或代理原始响应。

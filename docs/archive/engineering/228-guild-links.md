# 228 · 区分项目仓库、创世公会与本地演练

[工程日志](index.md) · [成员入口](../../quickstart.md) · [网页与代理](../../engineering/server.md#网页与代理)

中英文首页、入会指南、Skill 与网页区分 GitHub 源码入口和受邀加入的创世公会。演练使用独立公会与凭证。网页按当前 HTTPS 源显示创世标记与真实记录提示，页脚链接不切换身份或 API 目标。未改数据库、经济参数或客户端默认连接。

## 验证与下一步

- `python3 -m tests --list` 后运行 `python3 -m tests`，4 个分片共 55 项通过。`node --test tests/web-smoke/account.mjs` 在 Firefox 下 2 项通过，包括本地标记、两个链接目标、凭证注册与登录。
- 未连接创世公会，未部署或初始化。发布时由部署者核对 HTTPS 入口与创世提示；不要在创世公会运行演练脚本。

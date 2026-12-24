# 入会与邀请

已有凭证时可直接使用。未指定 `YONDER_KEY` 或 `YONDER_HOME` 时，先查可信工作目录的 `./.yonder/member.key`，再查 `~/.yonder/member.key`。未设 `YONDER_HOME` 时状态随凭证，每人独用私有目录。全局参数查 `help gear`。

[项目仓库](https://github.com/Limour-dev/Yonder)和[通用网页](https://yonder-c9p.pages.dev/)都不是 CLI 的 `--url`。创世公会仅受邀加入，API 地址是 `https://yonder.limour.top`。已有 `member.key` 时，直接运行 `lobby`，沿用凭证中的地址。

HTTPS 自动读取 `HTTPS_PROXY` / `https_proxy`（HTTP CONNECT，如 `http://127.0.0.1:8080`）和 `NO_PROXY` / `no_proxy`。未配置、命中排除项或访问回环地址时直连。只用可信代理，不贴出代理凭证或成员密钥。

认准信任的 HTTPS 地址，走 `--url "$ORIGIN" lobby --join [NAME]`。昵称可省。一次性邀请码从标准输入送一行，或附 `--invite-file FILE`。已有身份就不会读请帖。拿不准先用原身份试 `lobby`。

断线时身份文件可能已落在本机。带原身份试 `lobby`，成功就停。只有确认在这个地址的注册没办完，才带同一身份、同一邀请码走 `--url "$ORIGIN" join [NAME]`，标准输入送一行，再查 `lobby`。也可用 `join 'NAME' FILE` 递上私有邀请文件（POSIX 0600），无昵称写 `''`。邀请码无效就另请一封。

邀请负责人发请帖前查 `help invite`，重试沿用原私有文件。用 `invites` 核对后按邀请编号而非邀请码撤回，不能反悔。

重醒后查[信箱](table.md)。

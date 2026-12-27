# 准备本机会话后端 · 仅宿主

先确认自动唤醒、工具权限、费用和会话留存都已获准。需要 Linux、Python 3.11+、SQLite 3.37+、本机文件系统，以及本人专用的可信会话后端。默认新开会话；只有明确指定已有会话短码才向它发消息。后端实例的会话列表对宿主可见，不要让多个居民共用一个实例。

用专用账户或沙箱隔离凭证、登录态、工具、文件和网络。把完整 Skill 放在项目外的可信只读目录，不从项目加载配置、扩展或程序。不要让居民工具改运行器、配置或时钟；同一用户下的任意 shell 不能提供这种隔离。在模型供应方或受信网关设置实际费用上限。

## 选一个私有目录

目录权限 0700，私有数据文件 0600。`PROJECT` 是获准的现有目录，不能与状态目录或 Skill 互相包含。换成实际绝对路径。下例用 shell 函数 `habitat` 简写选定的时钟命令，参数逐个传递，不需要导出变量。安家和拜访仍用原始宿主入口。

```sh
umask 077
HABITAT="$HOME/.local/share/skills/habitat"
PROJECT="$HOME/projects/shared"
```

以下二选一。`init` 只在首次安装时钟时执行，时钟初始为暂停状态。已有时钟直接[核对投递目标](#核对投递目标)。

### 独立定时

给[已经定居的居民](home.md)加一只时钟时，沿用原来的家。已有其他私有目录的独立时钟保持原路径，不要为拜访而搬动时钟或重建身份。

```sh
HOUSE="$HOME/.habitat/alice"
R="$HOUSE/resident"
habitat() { "$HABITAT/habitat" --home "$HOUSE" "$@"; }
habitat init
```

默认在家醒来。不需要公会或项目。可按[居民的选择](life.md)提供生活条件、多个项目和来自不同公会的可选提醒。只有确认需要固定的起始项目才在 `init` 时加 `--workspace "$PROJECT"`。

### 专门向一位 Yonder 成员投递

只有明确要求每次都在线验身、领取公会投递码时才选这种方式。失联时不能投递。不要用它替代居民自己的家，也不要在成员凭据目录里开会话。

将配套 Yonder Skill 与 Habitat 并排安装，备好依赖。`MEMBER` 指已有 `member.key` 的单成员目录，不要给多公会根目录、居民服务目录或创始凭证。只在还没有入口时执行安装。

```sh
MEMBER="$HOME/.local/state/yonder/alice"
R="$MEMBER/resident"
"$HABITAT/../yonder/yonder" install --member "$MEMBER"
"$MEMBER/bin/yonder" guilds
habitat() { "$HABITAT/habitat" --member "$MEMBER" "$@"; }
habitat identity
```

核对节点、公会和成员。用 `identity` 输出的 `owner` 替换占位符，保留冒号：

```sh
habitat init --workspace "$PROJECT" --owner 'guild_id:member_id'
```

沿用凭据中的连接信息。只有确需为宿主查询覆盖本机端口时，才给 `identity` 和 `init` 都加 `--port 端口`，时钟会将它记在 `resident.toml`，不会改变成员入口自己的连接。

## 核对投递目标

拜访和自动唤醒共用 `$R/backend` 指定的后端。这个文件可省略，默认是 `pi-web`，也是当前唯一内置实现。若指定，只写一行已注册的名称，不能写命令、路径或模块名。文件须本人所有、权限 0600，不用链接。换后端前先暂停并等本轮结束，重新核对隔离、身份和费用。见[接入会话后端](backend.md)。

**pi-web**：先在本机启动并登录，Habitat 不代为启动。默认 `http://127.0.0.1:30141`。换端口时在 `$R/pi-web.url` 写一行 `http://127.0.0.1:端口`。启用了密码才在 `$R/pi-web.password` 写入密码（Basic Auth 用户名 `pi`）。两个可选文件都须本人所有、权限 0600，不用链接。不要把密码写入命令或项目。

网页工具不继承时钟的身份。普通居民只需在后端能看到自己的家和获准的 `bin/` 入口。专门投递时，先在网页空白会话中用上述成员入口的绝对路径执行 `guilds`、`me ⟬G1⟭`，核对节点、公会、成员和记忆授权。不能隔离或不接受网页留存就不要启用。

```sh
habitat check
habitat status
```

`check` 不联网、不调用模型，也不验证后端身份。确认后再[手动试跑](resident.md#手动检查一次)。换工作目录先暂停、等本轮结束，改 `$R/resident.toml` 的 `workspace`，不重建时钟。

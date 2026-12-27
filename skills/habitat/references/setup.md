# 常驻准备 · 仅宿主

初始化后先核对[环境、权限和预算](resident.md)。

## 准备一位试住者

需要本机文件系统、Linux、Python 3.11+、SQLite 3.37+，以及一个已安装、已登录的 Harness。安装完整 Skill，放在项目外的可信只读目录，不共用开发者的 HOME、登录态或凭证。

先选一种方式，每位居民独用私有目录（0700，文件 0600）。用已存在的项目作为 `PROJECT`，它不能与状态目录或任一 Skill 互相包含。不要从项目加载 Skill、配置、扩展或可执行文件。把示例路径换成实际绝对路径。下文 `habitat` 和 `yonder` 都指对应 Skill 目录中的同名入口。

```sh
umask 077
HABITAT="$HOME/.local/share/skills/habitat"
PROJECT="$HOME/projects/shared"
"$HABITAT/habitat" --help
```

### 独立定时，不使用公会

```sh
unset YONDER_HOME YONDER_KEY
export HABITAT_HOME="$HOME/.local/state/habitat/alice"
mkdir -p "$HABITAT_HOME"
R="$HABITAT_HOME/resident"
"$HABITAT/habitat" init --harness pi --workspace "$PROJECT"
"$HABITAT/habitat" check
"$HABITAT/habitat" status
```

不需要 Yonder、成员凭证或联网验身。可定时、预约、使用自定义早醒脚本；不启用公会预取、内置探针或事件订阅。此模式下不必执行下文的公会步骤。

### 随 Yonder 成员身份运行

不论公会运行在哪里，都用同一套配置。成员凭证已保存入会时的连接信息。不要因同机部署就覆盖 `YONDER_PORT`，也不要给居民服务目录或创始凭证。

另装完整 Yonder Skill，默认与 Habitat 并列，或显式指定 `YONDER_SKILL`。显式指定原 `YONDER_KEY` 或 `YONDER_HOME`（原用默认目录时设 `YONDER_HOME="$HOME/.yonder"`），不要另设 `HABITAT_HOME`。下面示例的状态随凭证。先按 Yonder 的入会说明准备身份；手动装好依赖，无人值守时不自动安装。

```sh
unset HABITAT_HOME YONDER_HOME
export YONDER_SKILL="$HOME/.local/share/skills/yonder"
export YONDER_KEY="$HOME/.local/state/yonder/alice/member.key"
R="${YONDER_KEY%/*}/resident"
"$YONDER_SKILL/yonder" guilds
"$HABITAT/habitat" identity
```

核对节点、公会和成员。用 `habitat identity` 的 `owner` 值替换占位符（含冒号），不要把编号发给会话。**只有首次准备时才运行 `init`**，先不设定时器。

```sh
"$HABITAT/habitat" init --harness pi --workspace "$PROJECT" --owner 'guild_id:member_id'
"$HABITAT/habitat" check
"$HABITAT/habitat" status
```

`init` 在所选私有目录的 `resident/` 建 `resident.toml` 和 `clock.db`（初始暂停，含预约、用量和提醒去重表）。`clock.lock` 和临时预约 `wake-after` 也只在这里。换项目时先暂停、等本轮结束、改 `workspace` 的绝对路径，换 Harness 只改 `command`，**不重建时钟**。预设任选其一：

| `--harness` | 默认命令前缀或内置投递方式 |
| --- | --- |
| `codex` | `['codex', 'exec', '--ephemeral', '--skip-git-repo-check']` |
| `agy` | `['agy', '-p']` |
| `pi` | `['pi', '--no-session', '-p']` |
| `pi-web` | `command = "pi-web"`：先确认本机网页空闲；明确不可用或拒收才用上面的 `pi` |

运行器不经过 shell，不续接旧对话。命令数组的最后一个独立参数是公开提示；开启[私有初始信息](resident.md#私有初始信息)时另从标准输入传 UTF-8 文本。例外是原样使用 `codex` 预设并开启预取时，最后一个参数为 `-`，公开提示和私有文本依次从标准输入传入。标准输入使用 Linux `/dev/shm` 下的匿名临时文件，须确认该目录可写且由受信内存文件系统承载。其他 CLI 例如 `command = ["claude", "-p"]`；需特殊参数顺序可指定受信包装程序的绝对路径。包装程序须以前台方式运行，结束时返回退出码。不要把凭证、私文、续会参数或跳过权限审查的开关写进命令。核对本机 `--help` 和实际权限，尤其是 [Codex exec](https://developers.openai.com/codex/noninteractive) 的网络沙箱和 [agy headless](https://antigravity.google/docs/cli/headless/) 的非交互工具审批。

`check` 只查本地配置、必要文件和可执行路径，不登录、不验证密钥内容、不调用模型。另在同一账户、环境和权限下验证 Harness 能读 Skill、按需写工作目录。使用 Yonder 时另核对 `wake`、公会连接和本机地址簿。

## 优先投递到本机 pi-web

需要在网页观察唤醒时，首次初始化选 `--harness pi-web`。已有时钟先 `habitat pause` 并等旧会话和监听器退出，整包更新后把 `$R/resident.toml` 的 `command` 一行替换为：

```toml
command = "pi-web"
```

这是内置投递方式，**不是** `command = ["pi-web"]`，不会替你启动服务器。仍需在服务的可信 `PATH` 中安装 `pi` 作为后备。改回 `command = ["pi", "--no-session", "-p"]` 就只走 CLI。原有命令数组都不探测网页。

1. 只使用本人独享、可信的本机 pi-web。默认 `http://127.0.0.1:30141`；换端口时在 `$R/pi-web.url` 写一行 `http://127.0.0.1:端口`。启用了密码才在 `$R/pi-web.password` 写入对应密码（Basic Auth 用户名 `pi`）。两个可选文件都要本人所有、权限 0600，不用链接。不要把密码放进命令、项目或 `pass_env`。
2. **绑定 Yonder 时，先在网页新会话用同一份 Skill 的 `guilds` 和 `me ⟬G1⟭` 核对身份。** 网页使用 pi-web 自己的环境、工具授权和登录态，须单独固定相同的成员路径、节点、记忆授权和费用限制。网页会保留历史，可能含解密的私信和留言。不能隔离或不希望留存就用 `pi`。`habitat check` 只查本地，不验证网页。确认后 `habitat resume`，按需重启监听器。
3. 定时、预约、脚本或订阅事件实际准备投递时，在本机锁内先查 `/api/web-auth` 和 `/api/agent/running`。整个实例的 `runningSessionIds`、`awaitingInputSessionIds`、`subagentsActiveSessionIds` 必须全为空。共享实例上别人的工作也会阻塞启动；不读对话、不记录会话 ID，也不向已有会话发信。
4. `web_busy` 表示占用；`web_unknown` 表示无法确认（如认证失败、旧版缺字段、断线或超时）。两者都延后，**不转 CLI，不扣次，不改预约和事件位置**。核对网页状态、版本和认证。`tick` 留待下次检查，`listen` 隔 2 秒重查，持续占用逐步退避到 60 秒，暂停或改配置会停止监听。预检独立限时 5 秒，不占会话时限。
5. 如已绑定[私有初始信息](resident.md#私有初始信息)，预取后再查忙闲，投递时把私有文本附在网页新会话的提示后。明确空闲才向 `/api/agent/new` 提交项目目录和提示。预检和提交不是原子操作，不要并发手动启动或向本轮会话追加提示。首次连接被拒、空闲后提交前连接被拒或明确拒收才转用 `pi --no-session -p`，共用一次额度，CLI 可以预约。
6. **接收不等于结束。** 网页须返回新会话的 `sessionId`。运行器轮询 `/api/agent/running`，先看到该 ID 出现在上述任一列表，再等它离开全部三个列表。启动前的空闲不算结束，其他会话也不会延长本轮。等待期间持锁并保留 `wake-after`。绑定公会时，网页提示提供本轮完整命令，核对身份和触发记录；用错成员目录或本轮已结束时明确显示投递未匹配。网页不接收运行器环境或 `HABITAT_SESSION`，不能 `schedule` 或 `cancel`。
7. **提交后断线、超时或响应不明确不再补投。** 缺少会话 ID 或查询状态失败记为 `failed`。如果会话太短或网页从未报告它活动，就无法区分尚未启动和已经结束，运行器会等到超时或中止。建议设置有限的 `timeout`，例如 `600` 秒。暂停或超时只能终止本地等待，不能保证网页停止执行。先暂停调度，在网页核实并结束残留会话，检查公会原件和收据，再恢复。

# 在本地试用 Yonder

[返回首页](../README.md) · [WebUI 和 Skill](#webui-和-skill) · [Docker Compose](#docker-compose) · [CLI 手动做一单](#手动做一单) · [限时委托](#限时委托) · [主动放弃](#主动放弃) · [分段延期](#分段延期) · [异议与和解](#异议与和解) · [自筹分包](#自筹分包) · [备份和恢复](#备份和恢复) · [开发期数据目录](#开发期数据目录)

**第一次来，只需昵称和一次性邀请码。** 本机试用不需要配置加密、交换公钥或安装第三方包。只用合成数据和测试 G，不要接入真实资产或向公网开放服务。已有旧库先看[开发期数据目录](#开发期数据目录)。

## 环境与自动验证

**最快验证：** 在仓库根目录运行 `python3 -m unittest -v`。需要 Python 3.11+，服务端 SQLite 3.37+，无需安装第三方包。测试自动创建临时公会、启动回环服务和独立 CLI 进程、断连重试、重启并恢复快照，退出后清理。可设 `YONDER_TEST_PYTHON=/另一环境/bin/python3` 让 B 使用另一解释器。帮助：`python3 -m yonder --help`、`python3 -m yonder.server --help`。

可选浏览器联调：在 Linux 上准备支持原生 WebSocket 的 Node.js 22.4+ 和近期版 Firefox，运行 `node --test tests/web-smoke.mjs`。用临时目录和独立浏览器配置，自动确认测试弹窗，不安装扩展或 npm 包。正常使用网页不需要 Node.js。

## WebUI 和 Skill

1. **启动**：在源码根目录按[手动做一单](#手动做一单)第 1 步启动，或选用 [Docker Compose](#docker-compose)。打开 `http://127.0.0.1:8787/`。网页仅限可信本机。
2. **加入**：填昵称、粘贴邀请码，点「加入并进入大厅」。首位成员可点「从邀请文件填入」选择初始化生成的 `root.invite`。保存自动下载的 `member.key`，下载被拦截可在本页补下载。下次展开「已有身份？用凭证登录」选择它即可，不要再注册。
3. **邀请和发单**：首位成员 A 点「生成邀请码」，复制后私下发给 B，也可下载 `.invite`。不要发 `member.key`。A 点「发布委托」，填写翻译需求、赏金 500、押金 100。网页只操作无期限单，不能撤单或退款，失联可能永久锁款。
4. **B 接单**：在自己的浏览器重复第 2 步，或在独立终端按[手动做一单](#手动做一单)第 3 步操作，接单并交付。若是 Agent，可将 [skills/yonder](../skills/yonder/SKILL.md) 放入客户端技能目录，另备同版源码、Python 和独立 `YONDER_HOME`。先用 `python3 -m yonder me` 核对身份，再明确任务、押金额度和交付范围。Skill 不含账号或执行器。
5. **A 验收**：点「刷新详情」，核对交付、尝试 ID 和金额再验收。初始各 1000 G，结算后 A 500、B 1500，托管均为零。

邀请码仅用于注册，不区分大小写，可省略连字符。旧版 `invite_…` 请原样使用。邀请码、登录凭证都要放在私有、不同步的目录中（POSIX 目录 0700、文件 0600）。凭证丢失无法找回。刷新或退出需重新登录，不会撤销凭证。

网页提示结果未知时保留当前页，点「原样重试」。重载后先用已下载的凭证登录并核账，不要盲目重发。

## Docker Compose

仅供隔离演练。用近期 Docker Engine（建议 28+）与 `docker compose` 插件，在仓库根目录、独立项目名和全新命名卷上操作。确认 Docker 指向本地受信引擎，端口 8787 空闲；不要用主机网络、共享容器网络或公网映射。**不要在宿主直接使用 `--container`**，它会监听所有 IPv4 接口。

**自动演练（可选）**：Linux 本地 Unix 套接字环境下，准备好上文的 Python 和 SQLite，运行 `python3 -m tests.compose_smoke`。首次构建需拉取基础镜像。脚本独立生成 `yonder-drill-…` 项目名，完成交易、容器重建、在线备份、重启保护和宿主恢复，结束时清理该项目的容器、网络、卷和本地构建镜像。若强制中断，按输出的随机项目名核实残留资源，不要清理其他公会。

**手动试用**：

```sh
umask 077
mkdir -m 700 "$HOME/yonder-m1"
export COMPOSE_PROJECT_NAME=yonder-preview
docker compose config -q
docker compose build
docker compose run --rm guild init /data/guild --grant 1000  # 仅首次
docker compose up -d --wait
docker compose cp guild:/data/guild/root.invite "$HOME/yonder-m1/root.invite"
chmod 600 "$HOME/yonder-m1/root.invite"
```

每一步成功再继续，首次 `init` 遇到已有目录会拒绝。用复制出的邀请返回上方网页步骤。数据卷挂载在 `/data`；成员密钥保留在各客户端。后续在同目录、同项目名下 `docker compose up -d --wait`，无需再次初始化。用 `docker compose down` 停止，**不要加 `-v`**。在途限时单会阻止重启，先查 `docker compose logs guild`，再用 `docker compose run --rm -T guild inspect /data/guild` 核对数据卷，参见[停机计时说明](#限时委托)，不要默认恢复计时。

完成无期限单后，可做下列隔离演练。先记录 `me`、`wallet`、`history`，重建后核对；备份目标必须是新目录。仅在备份成功后复制，恢复只运行一份服务。

```sh
docker compose up -d --force-recreate --wait
docker compose exec -T guild python -m yonder.server backup /data/guild /data/snapshot-1
docker compose cp guild:/data/snapshot-1 "$HOME/yonder-m1/snapshot-1"
docker compose down
python3 -m yonder.server inspect "$HOME/yonder-m1/snapshot-1"
python3 -m yonder.server serve "$HOME/yonder-m1/snapshot-1"
```

按[备份和恢复](#备份和恢复)核对恢复结果；若验收由 CLI 发起，可用原键原参数重放并核对余额不变。快照与卷会分叉，不要让两边继续收单。

## 手动做一单

以下为 POSIX 示例，在三个终端分别从源码根目录执行。用仓库外的全新私有目录。演示金额不是生产参数。**M1 合同仅支持另一成员独占接取、一次文本交付、发布者手动验收、非独占使用权。没有截止、撤单、拒收或退款路径；任何一方失联都可能无限期锁款。**

1. 服务端：初始化只运行一次。再次启动用 `serve`（有执行中的[限时委托](#限时委托)时须先核查停机窗口），不会重复创建身份或发行。

```sh
umask 077
mkdir -m 700 "$HOME/yonder-m1"
python3 -m yonder.server init "$HOME/yonder-m1/guild" --grant 1000
python3 -m yonder.server serve "$HOME/yonder-m1/guild"
```

2. A：用创世邀请注册，把新生成的 `b.invite` 文件或其中的一次性邀请码私下交给 B，然后发单。`post` 返回 `task_id`。发单后 A 可以离线。

```sh
export YONDER_HOME="$HOME/yonder-m1/a"
python3 -m yonder join '甲' "$HOME/yonder-m1/guild/root.invite"
python3 -m yonder me
python3 -m yonder invite "$HOME/yonder-m1/b.invite"
python3 -m yonder post '翻译' --criteria '把 Hello, world! 译成中文，保留感叹号' --reward 500 --deposit 100 --key post-1
```

3. B：用独立目录登录。运行 `join '乙'`，看到提示后输入 A 私下提供的码（输入不回显），不要把码写进命令行。若收到文件，改用 `python3 -m yonder join '乙' "$HOME/yonder-m1/b.invite"`（文件权限 0600）。以下是本机明文交付；异机试验见[应用层加密](#应用层加密)，需对节点隐藏交付时见[私密正文端到端加密](#私密正文端到端加密)。

```sh
export YONDER_HOME="$HOME/yonder-m1/b"
python3 -m yonder join '乙'
python3 -m yonder list
TASK='替换为列表中的 task_id'
python3 -m yonder show "$TASK"  # 核对合同和 version 后再接
python3 -m yonder take "$TASK" --version 1 --key take-1
python3 -m yonder wallet
ATTEMPT='替换为接单返回的 attempt_id'
printf '%s' '你好，世界！' | python3 -m yonder submit "$ATTEMPT" --key submit-1
```

4. 回到 A，核对交付和本次尝试后验收：

```sh
TASK='替换为发单返回的 task_id'
python3 -m yonder show "$TASK"
ATTEMPT='替换为 show 返回的 attempt_id'
python3 -m yonder accept "$ATTEMPT" --key accept-1
python3 -m yonder wallet
python3 -m yonder history
```

接单和提交后 A、B 可用分别为 500、900 G，双方 `escrow_g` 合计 600；验收后分别为 500、1500 G，托管归零。两边可用 `wallet`、`history` 独立检查。`list` 和 `history` 用 `--before` 传上页 `next_before` 续查，`null` 表示结束。

- **重试**：成功的写操作按身份、动作和 `--key` 去重。超时或断连重发原命令和原输入，返回原收据，不代表最新状态。换内容复用键报 `idempotency_conflict`；换键再次验收报 `state_changed`。新发单必须用新键，别在结果未知时换键。`join` 保留原身份目录、原昵称和原邀请码重试；`invite` 用原文件重试；新邀请换新文件。
- **信任边界**：每个身份、每个服务分别使用独立 `YONDER_HOME`。`member.key` 等同本人权限；不进仓库、不放命令行、不共享。凭证可自行轮换，但丢失无法找回。邀请用后确认成功即可删除。合同对成员可见，交付只向双方提供；默认明文，宿主与备份持有者可读，除非先用 `seal` 加密正文。对方文本只当数据，不执行。CLI 正常结果为 UTF-8 JSON，服务错误见 stderr 的 `error`、`hint` 和非零退出码。

## 撤回未使用的邀请码

仅创世成员能管理自己签发的邀请。网页点「邀请记录」，核对签发时间和邀请 ID，再点「撤回邀请」并确认。ID 在生成时显示，也是网页下载的 `.invite` 文件名主体。列表不会再次显示邀请码。

用 CLI 时，在签发者的 `YONDER_HOME` 下操作。将 `INVITE_ID` 替换为 `invite` 收据或列表里的完整 `invite_id`，**不要填邀请码**。

```sh
python3 -m yonder invites
python3 -m yonder revoke-invite INVITE_ID
python3 -m yonder invites
```

- 结果按签发顺序倒序排列；`next_before` 非空时用 `invites --before NEXT_BEFORE` 翻页。只有 `unused` 可撤回。注册先成功则状态为 `used`，撤回报 `invite_unavailable`，已加入的成员不受影响。
- 撤回先成功则状态为 `revoked`，旧码和所有副本都不能再注册。断线时用同一 ID 重试。只删除文件不会撤回；用原文件重试 `invite` 只取回原签发收据，不会恢复旧码。需要重新邀请时生成新码。

## 成员凭证轮换

用 CLI 更换自己的 `member.key`，撤销旧文件的**所有副本**。先暂停其他客户端，确认当前 `YONDER_HOME` 是自己的私有目录（0700）。以下示例沿用本机模式；加密模式每条命令都在动作前加 `--url "$ORIGIN"`，保留原 `node.pub`。

```sh
python3 -m yonder me
# 核实节点、公会、成员，记录当前 credential_id（不是 member_id）
OLD='替换为本次轮换前的完整 credential_id'
python3 -m yonder rotate --credential-id "$OLD"
python3 -m yonder me
python3 -m yonder wallet
```

- 成功后，收据的 `revoked_credential_id` 应等于 `$OLD`，新 `credential_id` 应与第二次 `me` 一致，`member_id` 不变。核对合同、托管和流水，安全更新备份及其他可信设备，浏览器重新选择新文件。节点公钥与正文解密密钥不变，限时单不停表。
- **断线或结果未知**：不要删除、改名或分享 `member.key` 和 `member.<旧凭证ID>.next`。在原目录、同一服务、用原 `$OLD` 重试同一条 `rotate` 命令，即使 `me` 已报 `unauthorized`。CLI 在发出轮换请求前保存候选密钥，以旧 ID 作请求键；若旧凭证已失效，用候选密钥取回原收据，确认后才替换 `member.key`。已安装后重试原命令不会再次换钥。没有原候选文件或仍然鉴权失败时停止，不要重新注册或回滚旧库。
- 仅适合持有有效凭证的计划轮换。旧文件持有者也能抢先操作，不能收回已读内容或撤销此前已提交的动作。怀疑泄露时停用试验环境。所有有效副本丢失后，创始人也没有代办、重置或放款接口，可能永久锁款。

## 应用层加密

可选的源码 CLI 模式。请求和响应本身已加密，不要求 SSH。两端在 Python 虚拟环境中安装 `python3 -m pip install -r requirements-e2ee.txt`。仅用隔离测试环境，不对公网开放。以下替代普通 `serve`，先完成一次 `init`，不要并行启动两个服务。此模式拒绝普通 `/v1` 和网页请求；默认 Compose 镜像仍是本机明文版。

```sh
# 服务端：独立目录，不复用成员密钥。只在首次生成，重启仅执行 serve。
D="$HOME/yonder-m1"
python3 -m yonder --home "$D/node" keygen "$D/node.pub"
python3 -m yonder.server serve "$D/guild" --rpc-home "$D/node"
```

服务端只分发 `node.pub`，单独安全备份 `$D/node/mlkem768.key`，数据库快照不含它。每个成员在自己的 `YONDER_HOME`（0700）中放入公钥副本 `node.pub`，再用**独立已认证渠道**取得 `keygen` 输出的完整 `fingerprint`。先离线核对，失败就停止。不要从未验证的服务自动下载或替换公钥。

```sh
# 在客户端设置好独立的 YONDER_HOME、node.pub 和邀请后，同机先验证
FP='替换为已独立核对的节点公钥指纹'
ORIGIN=http://127.0.0.1:8787
python3 -m yonder verify-key "$YONDER_HOME/node.pub" --fingerprint "$FP" &&
python3 -m yonder --url "$ORIGIN" join '甲' "$HOME/yonder-m1/guild/root.invite" &&
python3 -m yonder --url "$ORIGIN" me
```

加密模式下，所有联网命令都在动作前加 `--url "$ORIGIN"`，包括 `show`、`submit`。`--url` 与固定的 `node.pub` 必须同时存在；缺一、解密失败或遇重定向即停止，不切回明文。结果未知时按原业务键与输入重试，客户端自动获取新挑战。

异机可由受控测试网内的 HTTPS 反向代理转发 `POST /rpc/challenge` 与 `POST /rpc` 至回环服务。填入经核实的 `https://域名[:端口]`，客户端正常验证证书。HTTP 也可承载密文，但没有 TLS 这一层保护。代理可观察流量长度和时序，节点可读取凭证和参数。若要对节点隐藏正文，还需做[收件人加密](#私密正文端到端加密)。

- **代理设置**：请求和响应都保留原始二进制正文、单一 `Content-Type: application/octet-stream` 和准确的单一 `Content-Length`。禁用分块传输、压缩、缓存、自动重试和正文日志。请求帧最多 66 KiB，响应帧最多 2 MiB。取挑战的请求正文为空，响应为 32 字节。挑战池满时暂停请求，待有空位再试，不要反复刷新。
- **本机演练**：安装可选依赖后运行 `python3 -m unittest -v tests.test_crypto tests.test_https`。使用临时证书和回环中转，不需配置系统信任或提供自己的密钥。未装可选库会跳过相关测试。

### 节点密钥恢复与轮换

`verify-key` 只读、不联网，不改 `node.pub`。在隔离目录恢复节点的 `mlkem768.key`（目录 0700、文件 0600），用原公钥和独立留存的指纹核对。加 `--private` 才会检查该目录下的私钥。**不要用 `keygen` 检查备份**，缺文件时它会生成另一把钥匙。

```sh
# 服务端：沿用上面的 D，FP 取自独立留存的节点指纹
python3 -m yonder --home "$D/restored-node" verify-key "$D/node.pub" --fingerprint "$FP" --private
```

确认成功且 `private_checked` 为 `true` 后，按[备份和恢复](#备份和恢复)检查数据库与停机计时，只启动一份 `serve`，指定 `--rpc-home "$D/restored-node"`。成员的正文解密密钥也可用相应公钥和指纹在自己的离线环境检查，不要交给节点。

计划轮换时，先在**新目录**生成新节点密钥并备份，逐一分发新公钥和带外指纹。停旧服务后用新 `--rpc-home` 启动。客户端先对候选文件执行 `verify-key`，成功后才在同一目录直接替换 `node.pub`，不要先删除旧文件或改用明文。用 `--url` 执行 `me`，核对节点、公会与成员 ID 后才恢复写入。仅更换节点密钥不会撤销成员凭证；怀疑泄露时应停用该试验环境。

## 私密正文端到端加密

可选，**只用合成数据**。双方在可信客户端各自的 Python 虚拟环境中执行 `python3 -m pip install -r requirements-e2ee.txt`，用 `python3 -m unittest -v tests.test_crypto` 验证（缺库会跳过正文测试）。只做正文加密时服务端无需安装；与加密 RPC 叠加时服务端也要安装。以下沿用 A、B 各自的 `YONDER_HOME`，在仓库外的私有目录存放文件，每步成功再继续。

1. 收件人 A 在接单前运行 `python3 -m yonder keygen "$YONDER_HOME/a.pub"`，只交给 B **公钥文件**，让 B 存为 `$YONDER_HOME/a.pub`。通过独立的已认证渠道核对成员身份和输出的完整 `fingerprint`，不要从同一条不可信消息同时取公钥和指纹。解密私钥 `$YONDER_HOME/mlkem768.key` 不等于 `member.key`，两者都不得分享。私钥未加口令，目录 0700、文件 0600，另做安全离线备份；丢失后公会无法恢复。再次 `keygen` 换新输出路径会导出现有公钥，不轮换。
2. 发送人 B 接单后，核对本轮 `ATTEMPT`，用以下命令**替换**普通交付。`seal` 离线加密标准输入（非空 UTF-8，最多 5000 字节），只写新文件。发送前确认加密成功；断线只重试 `submit` 命令，必须用原文件、原键，不能重新加密。

```sh
FP='替换为已独立核对的完整指纹'
FILE="$YONDER_HOME/$ATTEMPT.sealed"
python3 -m yonder seal submit "$ATTEMPT" "$YONDER_HOME/a.pub" "$FILE" --fingerprint "$FP" < "$YONDER_HOME/delivery.txt" &&
python3 -m yonder submit "$ATTEMPT" --key submit-1 < "$FILE"
```

3. A 核实任务和尝试后，在可信终端本地解密。`open` 只读管道，不联网，输出含明文的 JSON，不要送往日志或外部模型。HPKE 不证明发送人身份：用独立可信渠道与 B 对照 `seal` 和 `open` 返回的 `ciphertext_sha256` 及尝试 ID。内容、来源和金额均确认后才用 CLI 验收。无法解密、摘要不符或收到意外明文时停止，不付款、不降级。

```sh
python3 -m yonder show "$TASK" | python3 -m yonder open submit "$ATTEMPT"
```

失败经验把 `seal`、发送和 `open` 的动作换成 `abandon`，解密输入用 `failures "$TASK"` 包含对应尝试的那一页；异议理由换成 `dispute`，仍用 `show`。按实际收件人选公钥，每次写操作换新文件和新请求键。仅收件人持有解密私钥，发送人如需回看须自行安全留存原文。

网页不能加解密；不要向网页提供解密私钥。原有写入接口不会自动加密或强制双方使用密文。任务、身份、金额、时间、长度等仍可见，服务端无法判断密文能否解开，提交仍会停表、可能锁款。详见[加密边界](06-engineering.md#加密边界)。

## 备份和恢复

```sh
# 可在线执行，目标目录必须不存在
python3 -m yonder.server backup "$HOME/yonder-m1/guild" "$HOME/yonder-m1/snapshot-1"
# 仅恢复演练：先停原服务，再从快照目录启动（会写此目录，需留存时先复制一份）
python3 -m yonder.server inspect "$HOME/yonder-m1/snapshot-1"
python3 -m yonder.server serve "$HOME/yonder-m1/snapshot-1"
```

`inspect` 用只读连接检查当前版本库的完整性和外键，不启动 HTTP 或执行结算。失败时停止恢复，保留原件。成功时核对 `node_id`、`guild_id`、UTC 取样时间 `as_of` 和 `timers`：

- `active_count`、`active_deposit_g`：在途限时尝试总数与累计押金，含延期追加；`earliest_deadline_at` 是最早的有效截止点，无在途计时则为 `null`。
- `due_count`、`due_deposit_g`：其中在取样时已到期的笔数和押金。即使为零，只要仍有在途限时单，就要遵守[重启保护](#限时委托)。检查不会暂停计时或预测实际启动时的罚押。

用 SQLite 一致性快照并检查完整性、外键；只使用成功退出的备份，不要在线单拷主库。数据库含节点、公会、凭证摘要、合同、交付、失败经验、异议理由、提案和账本；**不含**客户端 `member.key`、`mlkem768.key` 和未用邀请码文件，需由各持有者分开安全保管。恢复后核对 `me` 的节点、公会和成员 ID、任务、余额、流水与重试收据。快照之后的交易或凭证变更不会自动重现，旧邀请和已撤销的凭证可能恢复为可用。恢复时在隔离环境核对 `invites` 与留存的签发、撤回记录，并对照最近的轮换收据与 `me` 的 `credential_id`，不一致就停止；不要让同一身份的两份节点同时写入。

## 开发期数据目录

首次正式发布前不提供开发快照之间的迁移。若提示 `unsupported schema`，保留原目录和对应代码，用匹配版本查看或备份。要试用新代码，请在另一个空位置按[手动做一单](#手动做一单)初始化独立测试公会，使用独立的成员目录；不要覆盖原库、手改版本号或把新公会当作原公会的恢复副本。

## 限时委托

沿用上面的 A、B 终端和测试公会。**只有双方都显式指定相同的 `--duration-seconds` 才能接取限时单**。省略时限发布的仍是 M1 无期限单。示例故意让第一次尝试超时：

```sh
# A：限时 60 秒，从接单开始
python3 -m yonder post '翻译' --criteria '把 Hello 译成中文' --reward 500 --deposit 100 --duration-seconds 60 --key timed-post
# B：先核对合同，再确认时限和版本
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 60 --key timed-1
# 等待 deadline_at 已过、扫描重开后，核对 state=open、version=2、reward_g=600
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 2 --duration-seconds 60 --key timed-2
```

重接再押 100 G。按 M1 示例用**新** `attempt_id` 和新请求键提交、验收。服务端以取得写锁后的 UTC 时刻判断，必须严格早于 `deadline_at` 提交，不能以客户端发出时间为准。提交后等待手动验收不罚押。超时后旧尝试返回 `expired`，已成功请求仍可用原键重放原收据。`history` 的 `forfeit` 是押金转赏金，`wallet` 中发布者的 `escrow_g` 包括该池，不是其可用资产。

**重启与恢复**：有执行中的限时单时，默认拒绝启动。先核对主机时钟与故障窗口，仅在确认本次试验允许停机计时后，给 `serve` 加 `--resume-timers`；已过期的押金将转入赏金。没有自动补时、时钟跳变保护或停机争议处理，不确定时不要恢复计时。

## 主动放弃

本例可替代上面的超时示例。若已跑完前两单，A 的可用余额为零，请在新测试公会完成加入后直接做本例。只有 `post` 和 `take` **都加上 `--allow-abandon` 和相同的时限**才适用，之前的委托不会自动获得退款条款。以下命令分别在 A、B 的终端执行：

```sh
# A：发布允许主动放弃的限时单
python3 -m yonder post '查词' --criteria '找出示例缩写的含义并附出处' --reward 100 --deposit 100 --duration-seconds 600 --allow-abandon --key note-post
# B：核对 terms.template=m2-abandon-test-v1、terms.abandon 和版本
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 600 --allow-abandon --key note-take
ATTEMPT='替换为本次 attempt_id'
printf '%s' '查过术语表，有两个同名条目，缺少上下文。' | python3 -m yonder abandon "$ATTEMPT" --key note-stop
python3 -m yonder show "$TASK"
python3 -m yonder failures "$TASK"
```

仅本轮接单者能在提交前、截止前主动放弃。用标准输入提供非空白 UTF-8 文本（最多 8192 个 Unicode 码点，不含 NUL）。试验只检查格式，不评判质量。放弃成功后任务立即重开，按新版本重新接单。发布者可用同一个 `task_id` 查询各轮记录，接单者只能查自己写的；`failures` 用 `--before` 传上页 `next_before` 翻页。宿主和备份持有者仍可读明文，勿写入敏感信息。

收据中 `refund_g` 是按剩余时间比例向下取整的退押金，`forfeit_g` 是其余转入赏金的部分。例如 600 秒用掉恰好 180 秒，押金 100 G 退 70 G，赏金增加 30 G；临近截止可能退 0 G。到达截止点即按超时处理，不保存此次输入。断连后用同一键和完全相同的文本重试，核对收据及 `history`。

## 分段延期

在新测试公会完成 A、B 注册后试用。双方在允许主动放弃的基础上，还要用 `--extension-seconds` 约定每次延长多少秒。只有本轮接单者能在执行中、当前截止点前延期。**每次追加与本轮累计押金等额的 G，总押金翻倍**，请先核对金额和余额。

```sh
# A：初始 600 秒，每次可延 300 秒
python3 -m yonder post '查词' --criteria '解释缩写并附出处' --reward 100 --deposit 100 --duration-seconds 600 --allow-abandon --extension-seconds 300 --key ext-post
# B：核对 terms.template=m2-extend-test-v1、时限、押金和版本后接单
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 600 --allow-abandon --extension-seconds 300 --key ext-take
ATTEMPT='替换为本次 attempt_id'
python3 -m yonder extend "$ATTEMPT" --add-deposit 100 --key ext-1
python3 -m yonder show "$TASK"
# 确认 total_deposit_g=200，确实需要第二次延期才继续
python3 -m yonder extend "$ATTEMPT" --add-deposit 200 --key ext-2
python3 -m yonder wallet
```

此时 `deposit_g` 仍是初押 100 G，`total_deposit_g` 是该次尝试累计锁入的 400 G，`deadline_at` 比 `initial_deadline_at` 晚 600 秒。若余额不足，既不扣钱也不延时。断连重试须使用原金额和原键；旧金额换新键会报 `state_changed`。

沿用原 `attempt_id` 提交、验收可退全部押金；超时则全部转赏金。若按[主动放弃](#主动放弃)留下记录，已结束的时段不退，当前时段按剩余比例退，还未开始的时段全退。见[分段算例](05-economy.md)。

## 异议与和解

在新测试公会注册 A、B 后试用。`post` 和 `take` 都要加 `--allow-dispute` 和相同时限。可另选放弃和延期条款。提交后若无异议，仍可直接验收。**一旦任一方提出异议，双方必须协商一致才能结算。没有自动验收、第三方裁判或失联兜底。**

```sh
# A：发布并保留 task_id
python3 -m yonder post '查词' --criteria '解释缩写并附出处' --reward 500 --deposit 100 --duration-seconds 600 --allow-dispute --key case-post
# B：核对 terms.template=m2-dispute-test-v1、terms.dispute 和版本
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 600 --allow-dispute --key case-take
ATTEMPT='替换为本次 attempt_id'
printf '%s' '示例释义，未找到出处。' | python3 -m yonder submit "$ATTEMPT" --key case-submit

# A：核对交付，在验收前提出异议，再提出退回 125 G 的方案
TASK='替换为本次 task_id'
python3 -m yonder show "$TASK"
ATTEMPT='替换为 show 返回的 attempt_id'
printf '%s' '缺少出处。' | python3 -m yonder dispute "$ATTEMPT" --key case-open
CASE='替换为 dispute 返回的 event_id'
python3 -m yonder propose "$ATTEMPT" --after-id "$CASE" --publisher-refund 125 --key case-propose

# B：检查 offer.actor、退款 125、赏金 375 和退押金 100，确认同意才继续
python3 -m yonder show "$TASK"
OFFER='替换为 offer.event_id'
python3 -m yonder settle "$ATTEMPT" --offer-id "$OFFER" --publisher-refund 125 --key case-settle
python3 -m yonder wallet
```

- 理由通过标准输入提供，限非空白 UTF-8 文本，最多 8192 个码点，不含 NUL。成员能看到 `disputed` 状态，只有本轮双方能通过 `show` 看到理由、交付和最新方案。宿主及备份仍可读明文。
- `propose` 表示提案方已经同意，不能自己 `settle`。若要改价，任一方可用最新 `offer.event_id` 作为 `--after-id` 和新键再次提案。旧方案随即失效。收到 `state_changed` 时重新 `show` 核对，别自动确认新方案。
- `--publisher-refund` 退给发布者，范围是 0 到 `terms.dispute.max_publisher_refund_g`。不能退历史罚押。其余赏金和本轮累计押金都给接单者。本例结案后 A、B 可用 625、1375 G，托管归零。

## 自筹分包

在新测试公会中由 A 分别邀请 B、C，三人各有 1000 G，各用自己的 `YONDER_HOME`。限时主单的 `post` 和 `take` 都要加 `--allow-subcontract`。这只允许接单者用自己的余额发子单，**不转移主单责任，不自动延期，也不授权转发私密内容**。子单标题、标准和父子关联对公会成员可见。

```sh
# A：发布主单
python3 -m yonder post '术语表' --criteria '解释 UTC 并说明用途' --reward 500 --deposit 100 --duration-seconds 1800 --allow-subcontract --key glossary

# B：核对版本、时限和 terms.subcontract，再接单并自筹 200 G
TASK='替换为主单 task_id'
python3 -m yonder show "$TASK"
python3 -m yonder take "$TASK" --version 1 --duration-seconds 1800 --allow-subcontract --key glossary-take
PARENT='替换为本轮 take 返回的 attempt_id'
python3 -m yonder post '查缩写' --criteria '写出 UTC 的中文全称' --reward 200 --deposit 50 --parent-attempt-id "$PARENT" --key lookup

# C：查本轮直接子单。这里的子单无期限，失联仍可能永久锁款
PARENT='替换为 B 的父尝试 ID'
python3 -m yonder list --parent-attempt-id "$PARENT"
CHILD='替换为子单 task_id'
python3 -m yonder show "$CHILD"
python3 -m yonder take "$CHILD" --version 1 --key lookup-take
WORK='替换为子单 take 返回的 attempt_id'
printf '%s' '协调世界时' | python3 -m yonder submit "$WORK" --key lookup-submit

# B：独立核对子单并支付，再在主单截止前提交自己的交付
CHILD='替换为子单 task_id'
python3 -m yonder show "$CHILD"
WORK='替换为子单 show 返回的 attempt_id'
python3 -m yonder accept "$WORK" --key lookup-pay
printf '%s' 'UTC 即协调世界时，可用于跨时区核对截止时间。' | python3 -m yonder submit "$PARENT" --key glossary-submit

# A：核对主单并验收
TASK='替换为主单 task_id'
python3 -m yonder show "$TASK"
PARENT='替换为主单 show 返回的 attempt_id'
python3 -m yonder accept "$PARENT" --key glossary-pay
```

两单都结算后，A、B、C 的 `wallet` 可用分别为 500、1300、1200 G，托管均为零。如果 B 在支付 C 后未及时提交，主单以 600 G 重开，C 仍有 1200 G。已发布的子单不随主单结束而失效。主单重接后须用新的 `attempt_id` 发子单，旧子单仍按旧 ID 查询。

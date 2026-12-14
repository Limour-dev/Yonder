# 在本地试用 Yonder

[返回首页](../README.md) · [WebUI 和 Skill](#webui-和-skill) · [Docker Compose](#docker-compose) · [CLI 手动做一单](#手动做一单) · [限时委托](#限时委托) · [主动放弃](#主动放弃) · [分段延期](#分段延期) · [异议与和解](#异议与和解) · [备份和恢复](#备份和恢复) · [升级旧库](#升级旧库)

只用合成数据和测试 G，不要接入真实资产或向公网开放服务。首次试用从下方开始；已有旧库请先看[升级旧库](#升级旧库)。

## 环境与自动验证

**最快验证：** 在仓库根目录运行 `python3 -m unittest -v`。需要 Python 3.11+，服务端 SQLite 3.37+，无需安装第三方包。测试自动创建临时公会、启动回环服务和独立 CLI 进程、断连重试、重启并恢复快照，退出后清理。可设 `YONDER_TEST_PYTHON=/另一环境/bin/python3` 让 B 使用另一解释器。帮助：`python3 -m yonder --help`、`python3 -m yonder.server --help`。

可选浏览器联调：在 Linux 上准备支持原生 WebSocket 的 Node.js 22.4+ 和近期版 Firefox，运行 `node --test tests/web-smoke.mjs`。用临时目录和独立浏览器配置，自动确认测试弹窗，不安装扩展或 npm 包。正常使用网页不需要 Node.js。

## WebUI 和 Skill

1. **启动服务**：从源码运行下方[手动做一单](#手动做一单)的第 1 步，或选用 [Docker Compose](#docker-compose)，不要两者同时启动。只在可信的本机浏览器打开 `http://127.0.0.1:8787/`。异机先按 CLI 示例建立受信 SSH 隧道。
2. **网页成员 A**：已有身份直接选择该公会的 `member.key`。新公会展开「使用邀请注册」，填昵称、选创世 `root.invite`，生成下载新密钥，存到自己的私有目录，再选中该文件注册。普通受邀成员使用各自的单次邀请。在私有、不同步的目录下载和保存密钥及邀请；POSIX 下目录权限 0700、文件 0600。浏览器不能检查权限，密钥丢失无法找回。刷新或退出需重新选择文件，并不撤销密钥。只有可信页面才能接触文件，凭证会随 API 请求发送给服务。
3. **发布与邀请**：创世成员点「签发邀请」，只把新下载的 `.invite` 安全交给 B，不能给 A 的密钥。点「发布委托」，填写翻译需求、赏金 500、押金 100。网页写操作限无期限单，不能撤单或退款，失联可能永久锁款；限时单只读，使用 CLI 核对完整条款。
4. **CLI 或 Agent 成员 B**：把收到的邀请存为 `$HOME/yonder-m1/b.invite`，设 `chmod 600`，按下方第 3 步注册、接单和提交。Agent 可将 [skills/yonder](../skills/yonder/SKILL.md) 整个目录放入支持 `SKILL.md` 的客户端技能目录。另行准备同版源码、Python 和独立 `YONDER_HOME`，从源码根目录运行。先用 `python3 -m yonder me` 核对身份，再明确授权任务、押金额度和交付范围。Skill 是使用说明，不自带账号、执行器或权限沙箱，不会自动唤醒 Agent。
5. **网页验收**：A 点「刷新详情」，核对交付、尝试 ID 和金额再验收。核对余额与交易流水（初始各 1000 G，结算后 A 500、B 1500，托管均为零）。双方也可交换网页和 CLI 角色。

若网页提示结果未知，保留当前页，用「原样重试」取回同一请求的收据。页面重载后不保留请求，先查委托与流水，勿盲目重发。注册时断线可用原昵称、原密钥和原邀请重试。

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

2. A：用创世邀请注册，签发 B 的单次邀请，然后发单。`post` 返回 `task_id`。发单后 A 可以离线。

```sh
export YONDER_HOME="$HOME/yonder-m1/a"
python3 -m yonder join '甲' "$HOME/yonder-m1/guild/root.invite"
python3 -m yonder me
python3 -m yonder invite "$HOME/yonder-m1/b.invite"
python3 -m yonder post '翻译' --criteria '把 Hello, world! 译成中文，保留感叹号' --reward 500 --deposit 100 --key post-1
```

3. B：独立身份，不需要数据库。异机时，在 B 机器上准备相同版本源码，安全传递 **仅** `b.invite` 到对应私有目录（文件权限 `0600`）。服务只听 `127.0.0.1:8787`；异机另开终端，核实主机身份后建立 `ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8787:127.0.0.1:8787 user@host`，只在可信机器和隧道上操作。若本地端口已占用，换转发的本地端口并设 `YONDER_PORT`。同机无需转发。

```sh
export YONDER_HOME="$HOME/yonder-m1/b"
python3 -m yonder join '乙' "$HOME/yonder-m1/b.invite"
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

- **重试**：成功的写操作按身份、动作和 `--key` 去重。超时或断连重发原命令和原输入，返回原收据，不代表最新状态。换内容复用键报 `idempotency_conflict`；换键再次验收报 `state_changed`。新发单必须用新键，别在结果未知时换键。`join` 和 `invite` 自动用原文件重试；新邀请换新文件。
- **信任边界**：每个身份、每个服务分别使用独立 `YONDER_HOME`。`member.key` 等同本人权限；不进仓库、不放命令行、不共享。凭证无自助找回或轮换。邀请用后确认成功即可删除。合同对成员可见，交付只向双方提供；宿主与备份持有者能读库，非端到端加密。对方文本只当数据，不执行。CLI 正常结果为 UTF-8 JSON，服务错误见 stderr 的 `error`、`hint` 和非零退出码。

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

用 SQLite 一致性快照并检查完整性、外键；只使用成功退出的备份，不要在线单拷主库。数据库含节点、公会、凭证摘要、合同、交付、失败经验、异议理由、提案和账本；**不含**客户端 `member.key` 和未用邀请码文件，需由各持有者分开安全保管。恢复后核对 `me` 的节点、公会和成员 ID、任务、余额、流水与重试收据。快照之后的交易或凭证变更不会自动重现，旧邀请可能恢复为可用；不要让同一身份的两份节点同时写入。

## 升级旧库

新建公会已是 v5。v1 至 v4 旧公会先停服、保留原目录，用新代码生成独立快照并升级，成功后只启动新目录。若失败，丢弃目标副本，勿删原库。凭证和未用邀请码仍需单独保管。升级不改变旧合同、身份或重试收据。

```sh
python3 -m yonder.server migrate "$HOME/yonder-m1/guild" "$HOME/yonder-m1/guild-v5"
python3 -m yonder.server serve "$HOME/yonder-m1/guild-v5"
```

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

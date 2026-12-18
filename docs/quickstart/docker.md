# Docker Compose

[试用指南](../quickstart.md) · [网页入会](../quickstart.md#webui-和-skill) · [备份和恢复](recovery.md)

以下步骤用 [Yonder 项目源码](https://github.com/Limour-dev/Yonder)创建独立测试公会。受邀加入[创世公会](https://yonder.limour.top)的成员无需部署服务，直接[用网页加入](../quickstart.md#webui-和-skill)即可。

仅供隔离演练。用近期 Docker Engine（建议 28+）与 `docker compose` 插件，在仓库根目录、独立项目名和全新命名卷上操作。确认 Docker 指向本地受信引擎，端口 8787 空闲；不要用主机网络、共享容器网络或公网映射。**不要在宿主直接使用 `--container`**，它会监听所有 IPv4 接口。

请从干净的同版源码构建。[Dockerfile](../../Dockerfile) 按摘要选取 Python 基础镜像，安装时同时核对 [Python 依赖](../../requirements.txt)和[容器锁文件](../../requirements.docker.lock)。后者只接受列出的 Linux 二进制包；基础镜像或依赖升级时，重新核实各架构的包名、版本和 SHA-256，再跑演练。构建失败不要去掉摘要校验。

**自动演练（可选）**：Linux 本地 Unix 套接字环境下，准备好 Python 3.11+、SQLite 3.37+ 并安装 `requirements.txt`，运行 `python3 -m tests.compose_smoke`。首次构建需拉取基础镜像。脚本独立生成 `yonder-drill-…` 项目名，逐项比对网页资源，完成交易、容器重建、在线备份、重启保护、宿主只读检查和卷内移交恢复。记录输出的本地镜像 ID，重建与接管后须一致。结束时清理该项目的容器、网络、卷和本地构建镜像。若强制中断，按输出的随机项目名核实残留资源，不要清理其他公会。

## 首次启动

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

每一步成功再继续，首次 `init` 遇到已有目录会拒绝。用复制出的 `$HOME/yonder-m1/root.invite` [在网页加入公会](../quickstart.md#webui-和-skill)。数据卷挂载在 `/data`；成员密钥保留在各客户端。

## 停止与重启

用 `docker compose down` 停止，**不要加 `-v`**。后续在同目录、同项目名下 `docker compose up -d --wait`，无需再次初始化。

待接或执行中的委托、待验收交付、尚未结案的异议或在途开放悬赏会阻止重启。先查 `docker compose logs guild`，再用 `docker compose run --rm -T guild inspect /data/guild` 核对数据卷。参见[停机计时说明](timed.md#重启与恢复)，不要默认恢复计时。

## 重建和恢复演练

完成首单后，可做下列隔离演练。先记录 `me`、`wallet`、`history`，重建后核对；备份目标必须是新目录。仅在备份成功后复制，恢复只运行一份服务。

```sh
docker compose up -d --force-recreate --wait
docker compose exec -T guild python -m yonder.server backup /data/guild /data/snapshot-1
docker compose cp guild:/data/snapshot-1 "$HOME/yonder-m1/snapshot-1"
docker compose down
python3 -m yonder.server inspect "$HOME/yonder-m1/snapshot-1"
docker compose run --rm -T guild inspect /data/guild
# 按恢复指南逐项核对，原库和目标都保持停服，确认后才移交
docker compose run --rm -T guild handover /data/guild /data/snapshot-1
```

宿主导出只用于保管和检查，不作为写入者。按[移交写入权](recovery.md#移交写入权)核实成功后，在隔离演练用的 Compose 覆盖配置中将 `guild` 的 `command` 设为 `["serve", "/data/snapshot-1", "--container"]`，用该配置重新 `up -d --wait`。这里假定没有在途计时；有则另按[停机计时说明](timed.md#重启与恢复)核实补时，不能将补时参数固化到后续重启。旧 `/data/guild` 不再可启动。若验收由 CLI 发起，可用原键原参数重放并核对余额不变。

## 委托发现隔离演练

在空闲的本地测试环境安装仓库依赖，从仓库根目录运行，无需 Docker 或已启动的服务。[脚本](../../tests/discovery_load.py)每轮只在新临时目录建公会，使用合成成员、测试 G 和回环随机端口，不接受公会路径或服务地址。不要和正在使用的公会争用资源。先跑小样本，每轮结束检查退出状态和 JSON，再增加规模。

```sh
python3 -m tests.discovery_load --visitors 0   # 只有发单和到期扫描
for n in 100 1000; do
  for k in 0 16; do
    for p in burst staggered; do
      python3 -m tests.discovery_load --members 100 --visitors 32 \
        --unrelated "$n" --keywords "$k" --pattern "$p" || exit 1
    done
  done
done
```

- `--members` 是注册总数（4–1000），含造数者、发单者、接单者。`--visitors` 是各查一次紧凑 `lobby` 的不同成员数（0–96，须另留上述三人），其余成员不刷新。可另试 `--members 1000 --unrelated 10000`；造数和核账不计入请求时间。
- 先发一张指定第一位读者的委托和一张标题含「渡口15」的委托，再发 `--unrelated` 张无关单（0–10000）。每位访客订阅 0 或 16 个关键词，后者恰好命中一张。每次检查身份、提醒分类和总数，以及没有公共委托页。
- 另一位发布者准备 45 张同时到期的限时单。以启动后第一次周期扫描的预计时点为中心，前后各 250 毫秒内每 50 毫秒发一单，共 11 单。`burst` 将读请求集中安排在中心前 20 毫秒，`staggered` 将同样多的读请求均匀排在这半秒内。客户端不等上一条返回再发下一条。
- `lobby` 和 `post` 分报请求数、客户端在途峰值 `peak_in_flight`、错误数和错误比例。`requests_per_second` 是本类请求数除以从首次发起到最后结束的秒数，不是持续吞吐上限。每次业务请求含挑战和签名，两次 HTTP 往返只计一次；`http_ms` 从实际发起算，`start_delay_ms` 另报相对计划的启动偏差。客户端与服务端共用事件循环。没有样本的指标为 `null`。
- `wait_ms` 是服务端等待读名额或写锁的时间，不含鉴权、线程调度和事务；`peak_read_slots` 是实际同时占用的读名额峰值。`scheduled_scan_lag_ms` 是预计首次周期扫描相对截止点的偏移，含准备接单的耗时；`expiry_batches` 分批列结算数、写锁等待和从截止点到该批返回的 `lag_ms`。
- HTTP 或连接错误计入延迟和错误率，不重试，进程非零退出。发单出错时不能从缺失的响应推断是否扣款，跳过末尾核账。正常结束要求 `audited: true`，表示核过数据库完整性、收据与出资、超时重开与退押、三方钱包。造数过慢错过截止、负载超过 60 秒、结果或账务不符都中止，不作为有效样本。

## 混合负载演练

在仓库根目录，使用支持 CPU、内存和交换空间限制的本机 Linux Docker。无需启动 Compose。以下命令不挂载公会目录，不发布端口；[测试脚本](../../tests/capacity.py)经标准输入传入，不打包到服务镜像。

```sh
(
  set -e
  image=$(docker build -q .)
  for active in 0 500 1000; do
    docker run --rm -i --network none --cpus 1 --memory 512m --memory-swap 512m \
      --entrypoint python "$image" - --history "$((1000 - active))" --active "$active" < tests/capacity.py
  done
)
```

每轮在新的临时公会中，同一对成员依次完成 `--history` 单、提交 `--pending` 单等待验收、接下 `--active` 单保持执行中，均为默认时限委托。三个参数独立，默认均为 0，各可填 0–10000。上例固定双方各有 1000 个托管账户，改变其中仍有余额的数量。已完成单各有 4 笔流水，待验收和执行中各有 2 笔，比较时要考虑流水量也会变化。造数、钱包和大厅采样不计入混合负载的 8 秒限时。

对比大厅查询时，可将上例循环改为 `for history in 0 1000; do`，脚本参数改为 `--history "$history" --pending 1`。这样待验收始终只有一单。再用 `--pending 1000` 单独测量积压。

对比发布者集中验收时，可用 `for pending in 100 1000; do`，脚本参数改为 `--pending "$pending" --reconcile`。也可以用 `--history 979 --pending 21 --reconcile` 测试历史较多、待验收刚过一页的情况。`--reconcile` 只操作临时公会，在钱包和大厅采样后、限时单造数前执行，不计入 8 秒限时。它按 `reviews` 顺序逐单验收这一批合成交付，再用 `outcomes` 核对所有新旧结案的顺序、事件 ID、出资、退款、实付和实收。两份清单都检查每页计数、委托和尝试 ID 及游标。报告顶层数量仍是初始值，后续混合负载和核账时已没有待验收单。不加此开关则保留全部待验收单。

对比接单者履约记录时，脚本参数可用 `--history 1 --reopen 333`（共 1000 次接单）或 `--active 1000 --reopen 0`。`--reopen N`（0–10000）在大厅、钱包采样和可选的 `--reconcile` 结束后，额外生成 N 单，每单由同一成员接三次。只给这批单注入加速时钟，不计入混合负载的 8 秒限时。每单初始赏金 2 G、押金 1 G，执行期与每段延期均为 2 秒：

1. 延期一次后超时，退押 2 G，赏金仍为 2 G。
2. 重接并延期两次，在第二段延期中点放弃，退押 4 G，赏金不变。
3. 再接并延期一次，在延期内交付，验收后退押 2 G、获赏 2 G。

脚本按首次锁押倒序翻完 `attempts`，核对每页计数、顺序、游标及每轮的版本、状态、赏金、累计押金、实收与退罚。也核对默认时限单，若用了 `--reconcile`，待验收单此时应已验收。`--reopen 0` 只查已有记录；省略参数则跳过这项演练。

混合负载走实际[网络限流](../engineering/server.md#限流与隐私)。同一回环地址、同一写入身份，每个普通读写客户端在两轮请求之间等 `pause_ms`（500 毫秒；一轮大厅访问可含多次读取）。等待不计入请求耗时，不与旧版连续发压的吞吐量直接比较。单独的 WAL 和快照存储演练直接调用写队列，不测网络限流。

随后让 45 个限时尝试在同一时刻到期。32 个回环客户端暂缓发送正文最后一字节，另有 8 个客户端反复查详情、8 个并发发单并重放请求。最后一批结算后停止发起新一轮读取，等在途读取结束再补齐慢请求，检查已完成、待验收和执行中的委托数、收据、重开版本、退押去向、钱包、托管和数据库完整性。若准备限时尝试时已过截止点、混合负载超时或核对失败，脚本以非零状态退出。

要测其他成员的历史是否拖慢翻页和扫描，可在上例中分别使用 `--peers idle`、`--history 1000 --peers idle`、`--history 1000 --peers reading`。再用 `--active 1000 --peers idle` 对比执行中而非已完成的单。`--peers` 可以与 `--reconcile`、`--reopen` 合用，改变的是混合负载阶段的角色和读取方式：

- 默认另用一对新成员负责限时单和并发发单，避免把原成员钱包历史的开销算进来。新发布者还向 8 位新接单者各发 21 单默认时限委托，交错接单并保持执行中。这 168 单不计入报告顶层的 `active`。
- `idle` 和 `reading` 下，8 个读客户端从查详情改为循环翻本人 `attempts`。前 7 个始终为新接单者；第 8 个在 `idle` 下是第 8 位新接单者，在 `reading` 下换成原接单者。原接单者的记录数由前面的造数参数决定。两种模式的写入角色、读并发和在途单量相同。
- 要测两位长历史成员翻页时其他人进入大厅的耗时，对比 `--history 1000 --reconcile --peers lobby-idle` 和 `--history 1000 --reconcile --peers lobby`。前 6 位新接单者都循环进入大厅，核对昵称、提醒、首屏顺序和游标、余额与托管。`lobby-idle` 下另两位新成员分别查空的 `outcomes` 和 21 次接单的 `attempts`；`lobby` 下改由原发布者翻 `outcomes`、原接单者翻 `attempts`。`--reconcile` 在本例只为额外测量混合负载前的单独翻页耗时。
- `--peers lobby-all` 让同样的 6 位新接单者和原发布者、原接单者共 8 人都循环进入大厅。分别用 `--history 1000`、`--pending 1000`、`--active 1000` 比较已结案、待验收和执行中三种情况。后两组托管和流水量相同，只有待验收组有交付需要统计。每次访问都按造数结果核对本人的待验收和异议数、余额及托管；若加 `--reconcile`，待验收数应已归零。
- 仅这三种大厅模式接受 `--lobby-load`。固定 `--history 1000 --peers lobby`，分别加 `--lobby-load serial`（`me` → `list` 首屏 → `wallet`）、`--lobby-load parallel`（`me` 返回后并行请求首屏和钱包）或 `--lobby-load snapshot`（默认，和网页一样只请求一次 `lobby`）。三种方式的访客数相同，并行时每位访客最多有两个请求同时在途。
- 每页核对本人计数、委托与尝试 ID、顺序和游标。翻完从头再读，到期结算结束时停止，不要求翻完长历史。结束后分成员核对钱包及托管。

要单独比较发单者的流水历史，可固定 `--history 1000 --peers idle`，依次加 `--writer timer`（默认，负责限时单的新发布者）、`--writer publisher`（原发布者）或 `--writer worker`（原接单者）。只有 8 个并发发单和重放客户端更换身份，限时单和 168 单执行中委托的发布者不变。`--writer` 需要 `--peers`；不使用 `--peers` 时仍由原发布者负责限时单和并发发单。

也可用 `--pending 1000 --peers lobby-all --writer publisher` 测同一成员边发单边进入大厅。若发单者也是大厅访客，只允许默认的单次快照：首屏最大序号相对混合负载开始前每增加 1，本人可用余额应少 2 G、赏金托管应多 2 G，且只有本人能撤回这些新单。分次请求可能看到不同数量的新单，无法这样核对。

要对比读事务并发上限，可固定 `--history 1000 --peers reading`，分别加上 `--read-slots 8` 和 `--read-slots 2`。该参数只用于演练，范围 1–8，默认取服务端的上限（当前为 2），报告中的 `read_slots` 是本轮使用值。它只改变混合负载期间同时派发的只读业务请求数，不减少客户端；设为 8 时，8 个循环读客户端之间无需等名额。

混合负载使用服务的专用写线程，从启动扫描起复用一个连接。重放和失败时回滚未提交事务；退出演练时等在途事务结束，在原线程关闭连接。只在建连时检查库版本，不跨请求保留鉴权结果。造数、单独测量的空扫描、普通读取和结束后的核账不使用专用写线程。

成功时每轮输出一份 JSON。耗时单位为毫秒，样本组列出数量、中位数、p95 和最大值。

- `seed_db_bytes`：初始造数、可选的集中验收和重开结束后，添加并发成员和限时单之前的数据库页数乘以页大小，含空闲页，不含 WAL 等辅助文件。
- `wallets.publisher`、`wallets.worker`：混合负载前，在同一只读事务内分别测量发布者和接单者的可用余额（`balance_ms`）、托管合计（`escrow_ms`）和完整钱包查询（`wallet_ms`）。三项各独立运行 20 次并核对结果，不含连接、鉴权和网络开销。
- `lobby.publisher`、`lobby.worker`、`lobby.observer`：发单者、接单者和未参与委托的第三位成员，各测 20 次。`reviews_ms` 是待验收和异议计数，`identity_ms` 是昵称状态，与钱包共用只读事务。这里测的是委托历史对昵称查询的影响。`me_ms` 和 `list_ms` 分别从服务入口执行 `me` 和委托首屏 `list`，含新连接、鉴权和事务，不含 HTTP。每次核对计数或首屏的委托 ID、顺序、状态和游标。
- 仅 `--reconcile` 输出 `reconciliation`。其中 `reviews` 和 `outcomes` 按实际页数采样（空清单也查一次）：`counts_ms` 是分类计数，`page_ms` 包含选取、排序、关联明细和转换为字典，不是单独的排序耗时。`tx_ms` 是包含前两项的整个读请求。`accept_tx_ms` 是逐单验收的写请求耗时，无待验收单时为 `null`。读写均走服务入口，含新连接和鉴权，不含 HTTP；额外保持一个空闲连接以免每次写后关闭 WAL。
- 仅 `--reopen` 输出 `reopen`（额外委托数）和 `attempts`。其中 `counts_ms`、`page_ms` 和 `tx_ms` 与上述发布者清单的计时范围相同，不含造数。
- `read_ms`、`write_ms`：普通读写的请求往返时间。`write_wait_ms`、`scan_wait_ms` 只计等待协程写锁的时间。
- `read_stages` 按动作拆分普通读请求。`http_ms` 为 HTTP 往返，`wait_ms` 为服务端等读名额，`tx_ms` 为工作线程内执行（含连接和鉴权）。后两项不含线程派发、协程恢复、编解码和网络，分位数不能相加。32 个慢客户端不计入这些统计。
- 仅 `--peers` 输出 `peers`（模式）、`idle_scan_ms`（新成员接单后、造限时单前，单独执行 20 次无到期项的完整扫描）。`idle` 和 `reading` 还输出 `peer_read_ms`（前 7 位合并）和 `control_read_ms`（第 8 位），即按读者分组的每页 HTTP 往返时间。不同成员的末页长度和翻页次数可能不同。
- 三个大厅模式均输出 `lobby_load`（加载方式）、`first_page_ms` 和 `entrance_ms`。两项均从同一次访问发起首个请求算起，前者到委托首屏数据返回，后者到全部数据返回；单次快照下两项相同。不含网页资源加载或渲染。单看某次请求的 HTTP 往返可查 `read_stages.list` 或 `read_stages.lobby`。
- `visitors` 按大厅访客分组：`peers` 合并 6 位新接单者，`lobby-all` 另列 `publisher` 和 `worker`。各组分别报告 `first_page_ms`、`entrance_ms` 和按动作命名的等待及事务耗时（如 `lobby_wait_ms`、`lobby_tx_ms`）。`reviews_ms` 和 `wallet_ms` 在实际业务请求内计时，分别是待验收与异议统计和完整钱包查询，已包含在相应的事务耗时中，不是独立的 HTTP 请求耗时。
- `write_connection`：`requests` 计发单、重放和扫描（含一次启动扫描），`opens` 是实际新建的连接数，正常一轮应为 1。
- `write_connection` 内的 `wal_start_bytes`、`wal_end_bytes`、`wal_closed_bytes` 分别是启动扫描前、请求结束后和写线程清理连接后的 WAL 文件长度（不存在计 0）。`wal_peak_bytes` 是开始时及每笔写请求和扫描释放连接前采到的最大长度。文件可被反复利用，长度不是累计写入量，也不是尚未写回主库的数据量。
- `write_connection` 另列 `autocheckpoint_pages`（写连接实际使用的 SQLite 自动检查点阈值，不是文件大小上限）和 `shutdown_close_ms`（写线程最终关闭复用连接的耗时，不含等在途请求、线程退出等时间）。
- `post_tx_ms`、`replay_tx_ms`、`scan_tx_ms`：分别计首次发单、同键重放、周期扫描在工作线程内的耗时，含取得及释放连接和事务处理，不含协程等锁和线程池排队。不是纯 SQL 耗时。
- `writer` 是并发发单角色，`new_posts` 是不同幂等键的数量。`post_balance_ms` 是首次发单事务内核对可用余额的耗时；脚本按持锁执行顺序区分首次和重放，检查每个新键只核一次余额、重放不再核余额，结束后将每个键的收据与委托和出资流水逐一核对。
- `post_hold_ms`、`replay_hold_ms` 是首次发单和同键重放从取得到释放协程写锁的耗时，含线程派发、上述事务和协程恢复，不含等锁或发送响应。不是 SQLite 内部锁的持有时间。
- 顶层 `post_*_ms`、`replay_*_ms` 除分位数等统计外还列出本轮合计 `total`。用合计核对线程内耗时：`post_tx_ms ≈ post_connect_ms + post_process_ms + post_commit_ms + post_close_ms`。重放对应 `replay_` 前缀，命中原收据后没有显式提交，故没有 `replay_commit_ms`。不能把各段的中位数或 p95 相加。
- `connect` 和 `close` 分别计借出与归还连接，含必要的回滚及一次 WAL 文件大小采样，不含启动扫描的首次建连和退出时最终关闭的开销。`commit` 只计显式调用 `db.commit()`。`process` 是线程内扣除这几段的剩余时间，含入参校验、开启事务、鉴权、查收据和必要的业务处理；首次发单的 `post_balance_ms` 已包含在其中。各段都可能包含线程暂停时间。
- `expiry_batches` 按周期扫描顺序记录批次。`count` 是本批结算数。以共同截止点为零点，`scheduled_lag_ms` 是计划唤醒时刻，`lag_ms` 是提交后扫描协程返回的时刻。首批计划时间包含造限时单、启动和首次等待的影响，后续满批按上一批结束后让出事件循环的时间排期。不要把各批 `lag_ms` 相加。
- 从计划唤醒到返回，依次是 `wake_ms`（到开始申请写锁）、`wait_ms`（等锁）、`dispatch_ms`（拿锁到工作线程开始，含线程池排队与调度）、`tx_ms`（线程内执行）和 `resume_ms`（到协程恢复并释放写锁）。五项之和约等于同批 `lag_ms - scheduled_lag_ms`。演练开始时将 UTC 截止点映射到单调时钟，各段按单调时钟计时；不改变结算取时。每轮请求数随结算速度变化，不能当作定时吞吐量测试。
- 每批的 `queue` 只解释本批 `wait_ms`。申请写锁时已有请求持锁，`in_flight` 就是 `post` 或 `replay`，`in_flight_ms` 只计等它释放的剩余时间；无人持锁则分别为 `null` 和 0。`order` 按实际取得写锁的顺序列出排在扫描前的其他请求，`posts`、`replays` 是其中首次发单和重放的数量，不含在途那一笔，也不含排在扫描之后的请求。
- `queue` 内的 `post_hold_ms`、`replay_hold_ms` 是 `order` 中两类请求分别持锁的总时间，其中工作线程执行的部分分别为 `post_tx_ms`、`replay_tx_ms`。`handoff_ms` 是等锁期间无人持锁的间隙合计，包括最后一次释放到扫描拿锁，含锁操作和协程调度开销。核对时 `wait_ms ≈ in_flight_ms + post_hold_ms + replay_hold_ms + handoff_ms`，不要再加两项事务耗时。
- `queue` 也按上述 `connect`、`process`、`commit`、`close` 拆分两类事务耗时。同名字段在这里直接给出本批 `order` 内的毫秒合计，没有该类请求时为 0。不要用顶层整轮统计替代本批数值。
- `peak_rss_kib`：整个进程（含造数、客户端、服务端和核账）的峰值常驻内存，不是容器内存总量。

## 固定写入量与 WAL 复用

要看长读事务是否妨碍复用 WAL，使用[独立演练](../../tests/wal.py)。仍用上述资源限制，只读挂载仓库的 `tests/`，不挂载公会目录。两次运行分别新建临时公会：

```sh
(
  set -e
  image=$(docker build -q .)
  drill() {
    docker run --rm --network none --cpus 1 --memory 512m --memory-swap 512m \
      -v "$PWD/tests:/app/tests:ro" --entrypoint python "$image" \
      -m tests.wal --history 1000 --posts 256 "$@"
  }
  drill
  drill --pin-reader
)
```

`--history` 是已完成单数（0–10000，默认 0），另有 21 单执行中。脚本直接调用 `GuildServer`，用启动扫描打开专用写线程的复用连接，不跑 HTTP、周期扫描或限时单。每轮有 `first` 和 `second` 两段，每段各发 `--posts` 单（2–1000，默认 256）。每次发单同时让接单者翻一页 `attempts`，两者都返回后原键重放发单。翻页均为独立读事务，翻完从头继续。核对每页记录、收据和提交次数，关停后重开数据库核对完整性、出资和钱包。

两组在第一段前都另开只读连接，查询最大委托序号。普通组立即结束该读事务；`--pin-reader` 保留快照到第一段结束，检查此时仍看不到新单。两组都在进入第二段前核对最新序号并关闭这条读连接。不中断写连接，不手动触发检查点。

- `first`、`second` 各自报告 `commit_ms`（新单显式提交耗时，含该段首笔 `first` 和 p99）、段末 `wal_end_bytes` 和 `restart_posts`。后者列出本段第几笔新单观察到 WAL 从头复用，从 1 开始编号，跨段连续比较。
- 每次重放后、下一笔写入前读取 [WAL 文件头](https://www.sqlite.org/fileformat2.html#walformat)的检查点序号。序号变化表示开始新一轮写入，不代表该笔提交触发了检查点。空列表只表示没看到从头复用；笔数太少时可增加 `--posts`。复用不一定缩短文件。
- `write_connection` 与混合负载的计量范围相同。`requests` 应为 `4 × posts + 1`，含启动扫描，不含翻页。用 `wal_peak_bytes` 和 `wal_closed_bytes` 比较写入期间采样峰值与关闭后的文件长度。

## 复用写连接的故障演练

在仓库根目录执行 `python3 -m tests tests.test_capacity.WriterRecovery tests.test_server`。只使用测试创建的临时公会和本机回环端口，不需要 Docker 或运行中的服务。

- 发单：在写入收据后、提交前限制 SQLite 的可用页数，让额外写入触发 `SQLITE_FULL`；另一例在真正提交后抛出错误，模拟丢失提交确认。两者都应返回 `503 storage_error`。先用独立连接核账，再用原键和原参数重试、重放，最终只应有一张委托和一笔赏金出资。
- 到期扫描：对同一限时单依次注入上述两种错误，再正常扫描。核对只重开一次、只退押一次。
- 连接清理：重放后模拟回滚失败，临时改变测试代码期望的库版本，确认下次扫描拒绝不匹配的库。恢复版本后再次扫描、重放，核对原收据。
- 启停与取消：首次扫描提交失败时不能接收请求；取消正在等待扫描的协程后，后续写入仍须等扫描事务结束。停机时让入会请求停在提交前，另排一笔发单，核对入会能按原键取回收据、排队的发单未扣款、连接在原线程关闭且线程退出。

这些用例不会填满宿主磁盘，也不模拟断电、文件损坏或网络中断。

## 写进程异常退出后的 WAL 恢复

在仓库根目录执行 `python3 -m tests tests.test_wal_recovery`。测试会自建临时公会并启动独立子进程，不需要指定数据目录或手动杀进程。

子进程用同一个写连接执行两笔事务。第一笔正常提交，第二笔分别在提交前、提交成功但尚未返回时用 `os._exit` 退出，跳过连接清理。仅在子进程中关闭自动检查点并缩小页缓存，让未提交的页也写入 WAL。父进程确认主库文件未变、WAL 在第一笔之后继续增长，再对原目录运行 `inspect` 的只读检查，核对收据和账本。

- 连续发单：第一笔 500 G 始终有效。第二笔用原键和原参数重试，再重放一次。两笔合计应只托管 1000 G；第二笔若已提交，重试应取回原收据。
- 接单后扫描：固定测试时钟在截止点检查。扫描未提交时，应仍有一笔 100 G 到期押金；已提交时应为零。再扫两次，最终只应重开一次，赏金仍为 500 G，退押 100 G。

这里只检查进程退出后的恢复，不模拟提交途中断电或介质损坏。不要据此删除或单独复制运行目录中的 WAL 文件；备份请用[快照命令](recovery.md)。

## 在线备份与到期续扫

在仓库根目录运行 `python3 -m tests tests.test_backup`，只使用临时公会：

- `OnlineBackup` 让写线程分别停在第二批到期结算提交前、提交成功后，等在线备份完成再继续。快照应分别还剩 25 笔、5 笔到期押金，不允许只保存半批。
- `BackupPublication` 在复制中断、目标库页数受限、检查失败、进程退出、目标目录被占用和文件改名失败时核对发布边界。重试后比较事件和流水，在新快照内重放和撤单，核对原库与旧快照的出资不变。实际操作见[备份失败或中断](recovery.md#备份失败或中断)。

要观察不暂停写线程时的 WAL 长度和写锁等待，在隔离容器内执行：

```sh
(
  set -e
  image=$(docker build -q .)
  for history in 0 1000; do
    docker run --rm --network none --cpus 1 --memory 512m --memory-swap 512m \
      -v "$PWD/tests:/app/tests:ro" --entrypoint python "$image" \
      -m tests.backup --history "$history" --posts 256
  done
)
```

[演练脚本](../../tests/backup.py)每轮新建临时公会，先完成 `--history` 单（0–10000，默认 0），再准备 45 个同时到期的尝试。直接调用 `GuildServer`，手动触发三批扫描，扫描和恢复检查的时钟固定在截止点，不测 HTTP 或定时唤醒。

- 先发一单并结算第一批 20 笔。另起线程运行与 `backup` 命令相同的复制、完整性和外键检查及独立核账，同时由两个协程共发 `--posts` 单（2–1000，默认 256），第二批 20 笔也加入写入队列。备份和并发发单都完成后，再结算最后 5 笔、发一单。每笔发单都用原键重放一次。`live_posts` 包括前后两单，不含造数。
- `backup` 中的 `backup_ms` 含目标库检查。`wal_growth_bytes` 是备份结束和开始时源库 WAL 文件长度之差，不是写入量。`write_wait_ms` 只统计期间取得协程写锁的发单和重放，若没有则为 `null`。`scan_wait_ms` 是第二批扫描等锁时间，`scan_acquired_during_backup` 表示取得锁时备份是否仍在进行。不能由此判断某次写入是否进入快照。
- 关闭原写连接后，逐行核对快照的事件与流水是否与原库从首笔到同一个提交点的记录一致，并检查出资、钱包和托管。`recovery.saved_posts` 与 `omitted_posts` 分别是快照内外的新单数。只对前者原键重放，核对完整收据。`due_count` 是恢复前仍需结算的尝试数，`restored_batches` 应为 `[20, 5, 0]` 或 `[5, 0, 0]`。最后检查每笔押金只退回原钱包一次，每单只重开一次。

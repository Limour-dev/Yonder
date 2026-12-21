# 基本保障、离线积累与赠予

[试用指南](../quickstart.md) · [账务口径](../05-economy.md#ubi-是基本生活保障) · [按事件核账](cli.md#按事件查本人流水)

仅限单节点隔离试验和测试 G。每个受邀成员从入会起按同一规则累计，与上线、签到、接单和信用等级无关。

## 查额度、领到钱包

网页「个人菜单 → 基本保障与赠予」查看当前公会参数、可领整额、停发原因和可赠额度。「刷新额度」只查，不入账。确认领取金额，成功后去「交易流水」查收据。CLI 等价操作：

```sh
python3 -m yonder ubi
# 仅在 pending_g 至少为 2 时，领取 2 G
python3 -m yonder claim-ubi --amount 2 --key income-1
python3 -m yonder wallet
python3 -m yonder history --event-id EVENT_ID
```

- `pending_g` 是未领的整 G，`owned_g` 是本人已发行资产（含自有冻结款），`total_whole_g` 是两者之和。精确的未领、总资产都要再加同一份 `pending_remainder / units_per_g` G。不能直接消费未领权益。领取只把整 G 从未领转到可用，流水为 `ubi`，不提高总资产。
- `stopped_by` 为空仍在累计。`unclaimed_cap` 是离线和在线共用的未领上限，`asset_limit` 是总资产停发线。达到任一上限都不再累计；原有权益可以领取。重新低于两线才从当时继续，不补封顶或停发期。
- 按默认参数，初始资产 1000 G、无其他收支，6 小时累计 2.5 G。领 2 G 后半个 G 留下，再过 6 小时可领 3 G。连续 100 天未领也最多 300 G。若起始有 2995 G，一天后只可领 5 G，领完仍停发。

## 给成员或公共委托赠予

在同一页核对 `giftable_g`。赠予和追加赏金共用这一额度，提交时重新检查。默认仅能赠出总资产超过 5000 G 的部分，不能超过本人可用余额，也不能重复使用已预留的追加额度。比如有 6200 G、没有预留且可用充足时最多赠 1200 G。仅靠 UBI 达不到赠予线。

- **给成员**：核对对方在本公会的完整成员 ID（不是昵称），填写正整数金额。双方可查 `gift` 流水和对方 ID。立即到账，不可撤回，收款方无需达到门槛；所得计入其资产，可能触发停发。
- **给委托**：网页详情可看已有追加金额。要追加请用本人 CLI `show` 核对当前版本，再用 `sponsor`。仅 `sponsorship_open: true` 的公开待接单可追加，包括超时后重开的单；限定名单、子单和预约仲裁单不开放。每单合计最多 16 笔。发布者也按相同额度检查。每次追加生成新合同版本，须有三名独立的[仲裁志愿者](dispute.md#正式仲裁)，新版异议自动抽席，待投者可读明文交付和异议。追加者不获验收权或交付读取权，不允许自行撤回。非官方委托的发布者能从流水看到出资人 ID。

```sh
python3 -m yonder gift MEMBER_ID --amount 10 --key give-1
python3 -m yonder show TASK_ID
# 把 1 换成刚核对的 version
python3 -m yonder sponsor TASK_ID --version 1 --amount 20 --key sponsor-1
python3 -m yonder history --task-id TASK_ID
```

`--key` 每次新意图换新键。结果未知时只用原键和原输入重试，不能自动换键或换版本。网页使用「原样重试」。若按键冲突，先核对原始输入与流水。

追加款 `sponsor` 从本人钱包进赏金池，实付前仍算出资人冻结资产并预留赠予额度，包括接单后及重开时。待接撤单或到期按原事件逐笔 `sponsor_refund` 退回。历史罚押也算原主冻结资产，但不预留赠予额度。试验中交付后仍可能长期锁款，和解、无裁退出或非完整履约裁决时追加与历史罚押各退原主。

## 隔离建会参数

新建开发库时可指定以下参数，示例即试验默认值（初始金 `--grant` 仍必填）：

```sh
python3 -m yonder.server init NEW_DIRECTORY --grant 1000 \
  --ubi-daily 10 --ubi-cap 300 --ubi-limit 3000 --gift-threshold 5000
```

四项分别是每 24 小时的日额、未领上限、资产停发线及赠予线。均为正整数 G，赠予线必须严格高于停发线。建库后固定，`ubi` 返回 `policy`、`effective_at` 和四个数值。仅为快速验证可另建两个隔离库：`--grant 1000 --ubi-daily 86400` 每秒累计 1 G；`--grant 6200` 直接试赠予。不要改旧库、调系统时钟或拿真实资产试。

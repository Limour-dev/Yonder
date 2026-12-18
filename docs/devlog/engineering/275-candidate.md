# 275 · 聚落候选版与容器网页复核

[工程日志](index.md) · [接续清单](../genesis.md) · [必验项 A](../../14-genesis-readiness.md#聚落验收范围)

**D26 #18，已用 18/20，剩余 2 次。G6.1 部分完成，创世仍暂停。** 只使用本地临时测试公会、合成身份与测试 G。未改库结构、合同、签名或资金规则。

## 候选输入

以首次加入本文的提交为准。服务端、Web、CLI 和 Skill 源码沿用 `9976ea84e498b2098b30f11ce049f29f142ead90`，但**不能用该提交的容器配置代替本轮版本**。在干净仓库根目录核对：

```sh
candidate=$(git log -1 --diff-filter=A --format=%H -- docs/devlog/engineering/275-candidate.md)
git ls-tree "$candidate" -- yonder skills/yonder tests requirements.txt requirements.docker.lock .dockerignore Dockerfile compose.yaml | sha256sum
```

- 上述清单 SHA-256：`18e3f96fd11e5d257e9a00bb19efa9a0f36e70c0d87b949555740d6cfcda81e3`。另按[跨机手册](../../quickstart/fieldtrial.md#分发与预检)打包并检查独立采集器入口，包 SHA-256 为 `45b78e3d5ce26c1ba332e3fde7b4e6e11986fdb567b401ee85ac79e51379c39a`。不分发凭证或报告。
- [基础镜像](../../../Dockerfile)固定多架构索引摘要；[容器锁文件](../../../requirements.docker.lock)按 SHA-256 核对 cryptography 49.0.0、cffi 2.1.0、pycparser 3.0。本轮仅演练 Linux amd64。宿主测试使用相同包版本，普通客户端仍按原清单安装，并不强制使用容器的 wheel。

## 复核

- 补测发现原镜像首页健康检查通过，但 `.dockerignore` 只放行 3 个 JS 文件，缺少另外 15 个模块，请求时连接被关闭。改为纳入网页目录顶层全部 JS，仍由服务端按明确路由提供。容器演练现在通过 HTTP 逐一核对 21 项资源的状态、类型和内容。
- 浏览器跨端剧本曾给 `--outage-start` 多补三位小数，和现行 UTC 毫秒格式不符。修正测试输入，并在服务进程监听前退出时直接报错，不放宽服务端停机核对。
- `python3 -m tests --all -j 4`：75 分片，0 失败。含隔离升级、撤权、恢复核账、安装版 Skill 接续，以及本地 HTTPS 模拟的分包、越权拒绝、原键重试、重启、知识检索和九份签名核对。
- `node --test tests/web-smoke.mjs`：首轮跨端剧本超时，修正重启输入后又发现文献 ID 提示仍按旧 32 位断言。改为核对 16 位文献 ID，单跑 `journey.mjs` 通过，最后完整 Firefox 复跑 31/31 通过，未放宽超时。
- `python3 -m tests.compose_smoke` 通过：交易、容器重建、在线备份、停服检查、卷内接管、旧端拒启、补时与账目复核。末轮本地镜像 ID `sha256:cce7b2dfa86ef6f844aadcee0f3b41934f24e6384b0bf3c59e05d6aec807ccad`，三次启动一致。演练资源已清理；这是单次构建记录，不是已发布的镜像摘要，不保证不同构建的 ID 一致。

## 未验与下一步

缺少获准的独立 HTTPS 测试环境、各自操作的 A/B/C、无提示新人 D 和独立见证人。须按[完整剧本](../../02-roadmap.md#完整内测验收剧本)与[分阶段手册](../../quickstart/fieldtrial.md#分阶段执行)实做，核对九份签名、同轮快照和独立见证表，另做超时、争议与越权拒绝。不能把自动化的固定答案、模拟见证表或不同进程当成独立试用。

G6.2 可先整理证据、风险和待决定事项，缺见证不能报 A 通过。D24 多方管理恢复、D25 跨故障域零丢失和恢复时限仍无正式保障。没有发布、部署或创世授权。

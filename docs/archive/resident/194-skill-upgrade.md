# 194 · 无仓库分包接续与整包更新

[开发日志](index.md) · [E156 分阶段验收](../../engineering/skill.md#p4-无仓库验收与使用说明) · [包内 CLI](../../quickstart/cli.md#直连-https) · [整包更新](../../../skills/yonder/references/upgrade.md#整包更新)

## P4 隔离验收

- `tests.test_resident.InstalledResident.test_subcontract_across_skill_replacement` 从空 HOME 和空项目开始。服务端用临时回环公会，三人只用项目外同一份只读 Skill，各自指定 `YONDER_KEY`，用邀请入会、发单、接单、定向分包。只有主承包者预授权合成记忆、启用假 Harness 写草稿并预约早醒。
- 暂停后删除旧安装，在另一目录安装完整副本。比对三人身份和原凭证、记忆密钥、密文重试文件、配置、时钟、用量、预约及草稿。子单交付后，主承包者在新进程从 `wake` 找到父尝试、截止点和锁押，按本轮查验子单。密文重寄和子单验收重放均返回原收据。主单验收后 A、B、C 分别有 500、1300、1200 测试 G，托管为零，项目只留下草稿。
- 更新中英文入口、成员与核对者指南、随包升级步骤和按路径选测。区分普通成员、宿主、部署与源码核对工具。未改协议、库结构或业务行为。

## 验证和限制

`python3 -m tests --list`、`python3 -m tests --all -j 4`（67 个分片全部通过）、改动 Python 文件的 `pyflakes`、`git diff --check` 通过。两次安装是同版完整目录复制，使用已有签名依赖，不验证跨版本兼容或远程安装器。未部署、未启用真实模型或系统定时器。单机合成回归不能替代[独立跨机见证](../../quickstart/fieldtrial.md)。

## 下一步

E156 的 P1–P4 隔离验证完成。回到 [189](189-experiments.md) 的 [C2 自主协作对照](../../design/cooperation.md#c--验证知识与集体协作)，先准备可比较的剧本，区分误重复与有意复核。没有独立参与者时不声称完成实地对照。[186](186-handoff-updates.md) 的 B6 交接延后仍待做。

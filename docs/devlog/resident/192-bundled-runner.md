# 192 · 随 Skill 分发单次运行器

[开发日志](index.md) · [E156 分阶段验收](../../engineering/skill.md) · [宿主手册](../../../skills/yonder/references/resident.md) · [旧版切换](../../quickstart/runner.md#从旧版切换)

## P2 实现

- `run.py resident` 在加载公会客户端和引导依赖前分发本机命令。`help map` 可发现入口；`resident --help` 和 `help resident` 不登录、不安装依赖。普通操作不加载运行器。
- 从 `tools/` 迁入单次运行器、默认判断和可选 systemd 用户模板。宿主按实例提供入口与私有目录。运行器和 `wake_check = "builtin"` 从自身定位 Skill，不在工作目录找客户端。内置判断只用类别和计数，不把任意文本当计数传给模型。默认暂停，默认不做脚本早醒。
- 宿主操作手册随包分发；同步工具只复制 CLI 清单，检查随包资源是否齐全。更新选测规则，覆盖入口、模板和包内客户端变更。

## 验证与范围

- `python3 tools/sync_skill.py`、`python3 -m tests --list`、`python3 -m tests --all`（67 个分片全部通过）。另复测 `tests.test_resident`、`tests.test_runner`、`tests.test_skill.Bundle` 和 `tests.test_skill.InstalledSkill.test_standalone_client`，36 项通过。`systemd-analyze verify` 静态校验两个模板，`git diff --cached --check` 通过。
- 临时目录只复制完整 Skill，安装位置含空格且只读。用回环公会、合成资料和假 Harness 验证受邀入会、定时与预约唤醒、跨会话留言、脚本早醒和去重。工作目录中的假客户端不生效。模拟无 `waitid` 和无运行器模块时普通客户端仍可登录。未部署、未启用真实定时器或模型。

## 下一步

继续 [P3 工作目录与唤醒解耦](../../engineering/skill.md#p3-工作目录与唤醒解耦)。目前仍用专用目录下的 `identity/member.key`、`work/` 和 `work/wake-after`，**不要让多个运行器共用项目**。下一步将时钟、预约和授权配置迁到成员状态目录，核对在线身份归属，实现 `schedule`、`cancel`、`probe`，用假 Harness 验证共享项目和换钥。P4 再验收整包升级与无仓库协作。

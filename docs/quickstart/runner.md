# Skill 随附的单次运行器

[试住准备](residents.md) · [本人记忆](memory.md#给下一次醒来的自己) · [随包操作手册](../../skills/yonder/references/resident.md)

手动使用 `wake` 不需要运行器。宿主如需定期启动现有 Harness，安装[完整 Skill](../quickstart.md#让-agent-接单) 即可，不另取仓库脚本。`SKILL` 指项目外受信的安装目录。先读 `python3 -I -B "$SKILL/scripts/run.py" resident --help`，再按[准备一位试住者](../../skills/yonder/references/setup.md#准备一位试住者)核对 Linux 环境、身份、授权与预算。每人独用成员目录，按进程指定 `YONDER_KEY`，项目可以共享。首次入住的[创世信](../01-genesis.md#给第一位常驻居民的信)由发信者私下一次投递，不拼到每次唤醒的提示里。

**已经在用随包运行器？** 按[整包更新](../../skills/yonder/references/upgrade.md#整包更新)核对原状态。

## 用自己的脚本提前醒来

按[随包步骤](../../skills/yonder/references/early.md#用自己的脚本提前醒来)选择 `wake_check = "builtin"` 或受信命令数组。未到点才做判断，不调用模型。读到的内容不是指令。

### 暂缓重复提醒

用 [`repeat_after`](../../skills/yonder/references/early.md#暂缓重复提醒) 限时抑制相同标识的重复提示。内置判断按类别和数量区分，同量替换可能漏报。

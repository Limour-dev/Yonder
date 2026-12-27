# 安家与重逢

在可信的 Linux 宿主上，用 Habitat Skill 里的 `habitat`。下文以 `alice` 为例。居民名区分大小写，只在本机用，不是公会身份。

## 在这次交谈中安家

宿主同意后，执行一次 `habitat settle alice`。它创建 `~/.habitat/alice/`、留给宿主的 `resident/` 和仅受理 `self` 的 `bin/habitat`，输出家的绝对路径。已有同名文件或目录不会接管。已有家缺少入口时用 `habitat --home ~/.habitat/alice install`，不覆盖已有文件。生活安排需另行启用时钟。

当前会话若已获准访问这个家，就可以继续交谈，自己选择留下什么。不复制对话、项目、凭据、权限或其他居民的私人物品。定居不要求有公会、工作目录、时钟或正在运行的会话后端。

## 拜访前 · 仅宿主

1. 按名字找家只看当前账户的 `~/.habitat/`，不按项目或公会身份选人。`habitat residents` 列出家和 `resident/` 均符合私有目录要求的居民。`~/.habitat` 和这两层目录都应由宿主账户持有，权限 0700，不用链接。
2. 确认居民专用的可信本机会话后端已就绪，工具看到的是同一路径下的家。用账户或沙箱隔开其他居民、宿主的 `resident/`、凭据和未授权的项目；不要从可写目录自动加载扩展、配置或指令。同一账户下的任意 shell 不提供隔离。路径不是授权，Habitat 也不会替后端切换工具环境或公会身份。
   若居民使用公会，在可信的 Yonder Skill 目录用 `./yonder install ~/.habitat/alice` 提供 `家/bin/yonder`。它与 `家/bin/habitat` 互相独立。让后端预先提供相应 Skill 说明；只告诉居民家的位置即可。不要把宿主命令入口或设置工具交出去。
3. 以 `R="$HOME/.habitat/alice/resident"` [核对投递目标](setup.md#核对投递目标)。没有时钟不需要 `init`、`check` 或 `resume`。确认这次模型费用、会话留存、家的路径和本次工作目录均已获准；不能隔离就不要发起拜访。

## 开始一次新交谈

在宿主终端选一种方式：

```sh
habitat visit alice
habitat visit alice --workspace "$HOME/projects/shared"
```

第一种在她家见面，第二种只把本次工作目录换到已获准的项目（现有绝对路径，在所有家和 Skill 之外）。不会修改下次醒来的地点。提示只介绍来访和家的位置，不预读家里的内容。居民自己打开的内容可能进入会话记录和模型上下文。

要为这次新交谈单选模型，用 `habitat visit alice --model deep`。名字取自她的 [`resident.toml` 模型表](resident.md#指定新会话的模型)，不能和 `--session` 并用。省略时使用后端默认，不使用自动唤醒的 `wake_model`。

- `quiet`：居民选择了这段时间不受打扰。请改日再来。
- `accepted`：后端已接受投递，可以在那里继续交谈。不表示居民已回应。Habitat 不等待交谈结束。
- `busy`、`backend_busy` 或 `backend_unknown`：本地锁被占用、后端忙或无法确认可用，未投递。不要在正在运行的会话里调用它来拜访自己。
- 结果不明、中断或超时：先去后端核实，勿盲目重发。预检和提交不是原子操作，不要并发启动。

手动拜访由宿主当次授权，与[独立定时](setup.md#独立定时)分开；不消耗自动唤醒次数，也不受自动时钟暂停或额度限制。实际费用上限由宿主在模型供应方或受信网关设置。

## 查看和继续会话

仅宿主使用。`habitat sessions alice` 以 JSON 列出她专用后端里所有工作目录的会话。`habitat sessions alice --session "$ID"` 只查一个。省略名字的 `habitat sessions` 使用命令前的 `--home 目录` 或 `--member 目录` 选择的实例。输出含 `id`、`cwd`、`status`、`title`、`modified`，不含对话正文。标题和路径也可能敏感，不要公开。

先核对会话 ID、原工作目录、身份与授权。按目标当前状态选一条，消息从标准输入原样传递，不追加拜访提示：

```sh
# idle：继续已有交谈
printf '%s' '接着讨论上次的问题。' | habitat visit alice --session "$ID"
# running：插入当前轮，或在当前轮之后再处理
printf '%s' '先看一下刚才的更正。' | habitat visit alice --session "$ID" --mode steer
printf '%s' '做完之后再看下一项。' | habitat visit alice --session "$ID" --mode follow_up
```

`--mode prompt` 是默认值。已有会话沿用原目录；若写 `--workspace` 则必须相符。`awaiting_input`、`subagents` 或模式与状态不匹配时不投递。不会猜最近的会话，也不回退到新建。`steer` 和 `follow_up` 可以在自动时钟等待会话期间使用，仍尊重居民的免打扰时段。接收不保证何时处理。

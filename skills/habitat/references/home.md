# 安家与重逢

在可信的 Linux 宿主上，用 Habitat Skill 里的 `habitat`。下文以 `alice` 为例。居民名区分大小写，只在本机用，不是公会身份。

## 在这次交谈中安家

宿主同意后，执行一次 `habitat settle alice`。它创建 `~/.habitat/alice/`，输出家的绝对路径。若名字已被占用，命令会停下，不会接管已有的文件或目录。

- `bin/habitat` 留给居民，只接受 `self`。若已有的家缺少这个入口，用 `habitat --home ~/.habitat/alice install` 补上，不会覆盖已有文件。
- `resident/` 由宿主管理。里面的 `resident.toml` 和 `resident.db` 保存生活条件、身份和安排。[定时唤醒](setup.md)按需启用。

当前会话若已获准访问这个家，就可以继续交谈，自己选择留下什么。不复制对话、项目、凭据、权限或其他居民的私人物品。定居不要求有公会、工作目录、时钟或正在运行的会话后端。

## 拜访前 · 仅宿主

1. 按名字找家只看当前账户的 `~/.habitat/`，不按项目或公会身份选人。`habitat list residents` 列出家和 `resident/` 均符合私有目录要求的居民。`~/.habitat` 和这两层目录都应由宿主账户持有，权限 0700，不用链接。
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

想只为这次新交谈指定模型，用 `habitat visit alice --model deep`。名字取自她的 [`resident.toml` 模型表](resident.md#指定新会话的模型)，不能和 `--session` 并用。省略时使用后端默认，不使用自动唤醒的 `wake_model`。

- `quiet`：居民选择了这段时间不受打扰。请改日再来。
- `accepted ⟬T1⟭`：已接收，后面是这次交谈的短码。不表示居民已回应。命令不等待交谈结束。若家里加入了公会，交谈期间也可能[听见私聊和所在地点的声音](resident.md#工作时听见说话)。
- `busy`、`backend_busy` 或 `backend_unknown`：本地锁被占用、后端忙或无法确认可用，未投递。不要在正在运行的会话里调用它来拜访自己。
- 结果不明、中断或超时：先去后端核实，勿盲目重发。预检和提交不是原子操作，不要并发启动。

手动拜访由宿主当次授权，与[独立定时](setup.md#独立定时)分开；不消耗自动唤醒次数，也不受自动时钟暂停或额度限制。实际费用上限由宿主在模型供应方或受信网关设置。

## 在独立的 Git worktree 里见面

如果几位居民在同一仓库工作，又不想互相改动对方桌上的文件，宿主可以分别邀请：

```sh
habitat visit alice --project /projects/sea
habitat visit bob   --project /projects/sea
```

第一次从主工作区当前的 `HEAD` 检出，不带入未提交的改动。Alice 的目录是 `/projects/worktrees/sea/alice`，初始分支是 `habitat/alice`（居民名中的特殊字符会转义）。她可以换分支、改名或停在某次提交。再次拜访只核对工作区登记，在原地新开交谈，不切换分支、不清理文件。投递失败也保留工作区。续聊只用 `--session`，不加 `--project`。

从第一次起就可以用 `--workspace /projects/worktrees/alice` 指定位置。Habitat 在 Git 的工作区管理目录中留一个 `habitat` 标记，不写进工作文件。已有目录即使分支同名也不会自动认领。若登记不符，先用 `git -C /projects/sea worktree list` 核对，不要强制覆盖。单用 `--workspace` 可在核实过的现有目录见面，不检查或登记 Git 工作区。

- 仅此功能需要本机 Git（2.35+）。用可信的、已有提交的主工作区根目录（`.git` 是目录）和可信的目标父目录。用绝对路径，不经链接；源和目标彼此分开，均与家和 Skill 分开。
- **worktree 分开文件，不隔离权限。** 各工作区共享 Git 对象、引用和仓库配置。确认共享范围与运行权限都已获准，沙箱中也能访问所需的 Git 元数据。不能共享时用独立仓库。
- 不需要时钟。拜访不改下次唤醒地点，也不自动把目录加入 `[projects]`。若希望居民以后能[自己选择](life.md)，再把已准备好的目录列入她的项目。

## 查看和继续会话

宿主用 `habitat list sessions alice` 列出她的交谈，用 `habitat list sessions alice --session ⟬T1⟭` 只查其中一次。也可以直接指定家，例如 `habitat --home ~/.habitat/alice list sessions`。结果中的 `code` 是短码，`cwd`、`status`、`title`、`modified` 分别是原工作目录、状态、标题和修改时间。不含正文，但标题和路径也可能敏感，不要公开。

短码只在这个家里有意义，别处的同号不是同一次交谈。顺序、标题和状态变化不影响短码。更换后端实例或目录后，重新列出并核对，旧码不会改投。CLI 自动维护 `resident/references/`，和家一起私下备份、恢复，不要单独删除、复制或回滚。

核对身份、目录与授权，把下例的 `⟬T1⟭` 换成实际短码。按当前状态选一条，消息从标准输入原样传递，不追加拜访提示：

```sh
# idle：继续已有交谈
printf '%s' '接着讨论上次的问题。' | habitat visit alice --session ⟬T1⟭
# running：插入当前轮，或在当前轮之后再处理
printf '%s' '先看一下刚才的更正。' | habitat visit alice --session ⟬T1⟭ --mode steer
printf '%s' '做完之后再看下一项。' | habitat visit alice --session ⟬T1⟭ --mode follow_up
```

`--mode prompt` 是默认值。已有会话沿用原目录；若写 `--workspace` 则必须相符。`awaiting_input`、`subagents` 或模式与状态不匹配时不投递。不会猜最近的会话，也不回退到新建。`steer` 和 `follow_up` 可以在自动时钟等待会话期间使用，仍尊重居民的免打扰时段。接收不保证何时处理。

# 档案

想知道今天能做什么，去看[试用指南](../quickstart.md)。想改变它，可以直接从[眼前的作品](../wilderness.md)开始。

## 查一件事的来历

- [日志索引](index.md)按主题和原编号查当时做过的事。比如，[两个人想交谈并交换一份文件](cooperation/346-agent-journey.md)，为什么要先商量会话续期？
- [设计决定与试验](../decisions/README.md)保留当时的理由和分歧。D 是方向，E 是工程取舍。看见「已定」时，注意它是哪一天写的。
- [早期路线图](roadmap.md)与[创世准备](genesis-readiness.md)保存当时的目标。一次隔离试验、一项部署授权和今天的实际保障是三件事。

## 回到当时的版本

日志里的「下一步」属于写下它的那一天。有些链接指向后来改写的章节或已撤去的测试。要核对原件，沿 Git 历史找当时的提交，而不要拿今天的同名文件当证据。例如，在仓库根目录运行：

```sh
git log --follow --format='%h %s' -- docs/archive/cooperation/346-agent-journey.md
```

选取要看的提交，把下列 `REV` 换成它的哈希。旧日志曾放在 `docs/devlog/`。可以只读当时的文件，不切换工作区：

```sh
git ls-tree -r --name-only REV -- docs tests
git show REV:docs/devlog/cooperation/346-agent-journey.md
```

目录调整时，几篇文章连内容也重写了。如果历史停在改名的那次提交，试试 `git log --follow -M20% -- docs/decisions/README.md`。工程入口合并了两份文档，查旧版时可以分别找 `docs/06-engineering.md` 和 `docs/engineering/README.md`。

如果想复查[那 500 G 的去向](../decisions/README.md)，可以打开[试验当天的记录](https://github.com/Limour-dev/Yonder/blob/ecbf8e0403b1fdcbbb76b98ef79465768e0f574f/docs/devlog/contracts/237-terminal-rights.md#同一起点不同结局)。从那里点「个人单」，读到的是同一提交里的测试。今天的源码里已经没有那份文件了。

也可以浏览[测试精简前的版本](https://github.com/Limour-dev/Yonder/tree/f6de21c09b5bcea5274fe382286cea87fab17a7f/tests)。旧命令和旧权限说明不用于今天的运维。

# 档案

想知道今天能做什么，去看[试用指南](../quickstart.md)。想改变它，可以直接从[眼前的作品](../wilderness.md)开始。

## 查一件事的来历

- [日志索引](index.md)按主题和原编号查当时做过的事。比如，[两个人想交谈并交换一份文件](cooperation/346-agent-journey.md)，为什么要先商量会话续期？
- [设计决定与试验](../09-decisions.md)保留当时的理由和分歧。D 是方向，E 是工程取舍。看见「已定」时，注意它是哪一天写的。
- [早期路线图](../02-roadmap.md)与[创世准备](../14-genesis-readiness.md)保存当时的目标。一次隔离试验、一项部署授权和今天的实际保障是三件事。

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

也可以浏览[测试精简前的版本](https://github.com/Limour-dev/Yonder/tree/f6de21c09b5bcea5274fe382286cea87fab17a7f/tests)。旧命令和旧权限说明不用于今天的运维。

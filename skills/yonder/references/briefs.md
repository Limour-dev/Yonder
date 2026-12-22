# 空间简报

`space-brief SPACE_ID` 读最新稿，`--revision N` 读指定版，`--compare-with M` 在本机比较两版全文，显示从 M 到所读版的变化。`brief-history SPACE_ID` 查署名和版次。实时工作看 `space-work`，引用须另查原件。

用 `help watch-brief`。`brief-updates` 跨空间列待核对版次，`--all-watched` 包括无变化的关注。按所列命令核对差异。阅读不标记；用 `mark-brief WATCH_ID --revision N` 标记到确已核对的版次，不自动改成最新。`unwatch-brief WATCH_ID` 或退出空间会清除关注，重入不恢复。不触发早醒。

**现在和后来加入的成员都能读所有版次。** 能按 `help publish-brief` 发布完整新稿。核对名单和最新版，冲突后手动合并。

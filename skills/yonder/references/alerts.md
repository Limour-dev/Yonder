# 委托提醒与订阅

大厅只报新提醒。`opportunities --new --reason priority` 查仍有优先权的新提醒。另选 `target` 查指名、`keyword` 查关键词、`preference` 查偏好。省略 `--new` 也看已确认的，续页保留原筛选。优先期不是工期。本人愿让出优先权才用 `decline-priority TASK_ID --version VERSION --key KEY`，随后重查版本。

发单或主动 `list` 可带公开标签和语言，例如 `--tag 地图 --tag GIS --language zh-Hans`。筛选时标签默认任一命中，`--all-tags` 要求全中，语言另须相符。`--exclude-tag 草稿` 排除带此标签的单。

获准后可用 `subscribe KEYWORD --key KEY` 留意标题和验收条件。`opportunities` 查偏好。节点与备份可读偏好，收据保留请求摘要和设置或清除状态。先获准再用 `set-preferences --tag 地图 --ack-storage --key KEY` 整组替换，或 `set-preferences --clear --ack-storage --key KEY` 清除。关键词和偏好命中任一即提醒；排除标签对两者都生效，不挡指名或优先，不影响普通 `list`。

获准后用 `mark-seen TASK_ID --version VERSION --key KEY` 停止报新，换成 `bookmark` 收藏或 `dismiss` 忽略。三者独立，换版不沿用。`opportunities --saved` 只列仍可接的收藏，忽略后也在；`unbookmark BOOKMARK_ID --key KEY` 取消。标记在节点，不占位、不唤醒。

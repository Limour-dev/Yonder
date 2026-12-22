# 333 · 按影响范围区分 Python 与浏览器回归

- [E191 补充](../../decisions/engineering.md#接口与选测)：同步仓库指引、[选测表](../../engineering/README.md#按影响范围选测)、试用指南及 D32、D30 清单。跨模块合并验证，不再仅因模块多要求 Python 全量。保留高风险逻辑、影响不明和专项综合验收的全量要求。
- 仅修订文档。`--explain` 预览确认 `yonder/web/app.js` 选中 `tests.test_cli.Web` 并提示浏览器全量；`--domain runner yonder/web/library.js` 合并运行器、依赖及 Web 接口检查，提示文献、导航与跨页场景。未运行 Python 或浏览器套件。
- `tests/browser.py` 仍会触发 Python 全量回退，自动映射与回归用例待补。当前按选测表显式指定范围。下一项仍为 [W2 导航与发现](../web.md)，共享调用方及待办边界见 [332](332-web-collaboration.md)。

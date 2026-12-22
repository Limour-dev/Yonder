# 328 · 委托、分包与交易结算

[D31 清单](../modularization.md) · [上一轮](327-member-domains.md) · [工程边界](../../engineering/README.md#模块化单体与分层回归)

## R4c 范围

- 最后 62 个交易操作进入[领域表](../../../yonder/domains.py)。[校验](../../../yonder/validation.py)统一检查操作、请求键和对象类型，领域核对字段后再转换 ID；[装配](../../../yonder/service.py)不再兜底解释业务。核对 204 个操作的处理签名：119 个持久写（含 7 个身份写）、82 个查询、3 个临时操作。
- [委托](../../../yonder/contracts.py)核对发布、子单与接单条款，[任务状态](../../../yonder/task_state.py)提供当前版本、可见性和执行窗口，[任务页](../../../yonder/board.py)、[机会](../../../yonder/opportunities.py)和[尝试](../../../yonder/attempts.py)分别负责详情与筛选、提醒与工作、历史与验收。大厅仍注入任务页，带账户查询复用同一快照的余额；等待只依赖任务读取，不引入写处理。
- [代理](../../../yonder/delegation.py)记录调用者的授权使用，只有底层履约动作以委托人执行。[执行与到期](../../../yonder/transitions.py)仍先确认角色、当前尝试及时间；若请求撞上截止点，只提交独立的系统事件，不为被拒请求记成功回执。
- [经济](../../../yonder/economy.py)连接余额、流水、保障、赠予与追加赏金；[基金](../../../yonder/fund.py)、[悬赏](../../../yonder/bounties.py)各自校验。[争议](../../../yonder/disputes.py)处理协商、裁判与当事人视图，[立案与释放](../../../yonder/cases.py)供请求和扫描共用。[结算](../../../yonder/settlement.py)同步处理退源、重开、支付与许可，沿用原写事务；未改 v89、协议、条款、金额、核账实现或部署。

## 验证

- 起始 `python3 -m tests --list` 无改动。提取前、交易路由接通后均执行 `python3 -m tests tests.test_{subcontract,opportunities,delegation,attempts,arbitration,dispute,income,fund,market,eligibility,penalty,timed,extend,cancel,abandon} -j 3`，每次 217 项通过。再拆只读状态后复测代理和计时 10 项通过。原用例保留，抽样、跳过大厅任务、写入中断和余额计时的测试钩子跟随实际调用点。
- [新增测试](../../../tests/test_transactions.py)核对参数变体隔离、部分和解与全额裁定的区别；在子单退款和支付后、退押前注入故障，验证回滚、父单到期后并发重试、许可归属、备份恢复、同键异文及独立核账。最初选测合并父模块导致类名断言失败；按实际备份场景选类并核对 Skill 分片，`python3 -m tests --domain runner tests.test_transactions -j 3` 23 项通过。变动 Python 文件 `python3 -m pyflakes` 通过。
- [选测规则](../../../tests/__main__.py)更新 `contracts`、`economy` 和反向调用，预览 `--list --fast --domain contracts`、`--list --integration --domain economy`。用 unittest 核对串行、分片和快速/集成并集，无漏跑、重复：`board`、`contracts`、`economy`、`disputes` 各 514（317 + 197），`attempts` 675（435 + 240），`task_state` 528（318 + 210），`delegation` 175（137 + 38）。共享到期与资金路径 `cases`、`settlement` 保留全量 800（506 + 294）。
- 最终后台 `python3 -u -m tests --all -j 3` 跑完 56 个模块、167 个分片，800 项通过，退出码 0，无跳过。包含并发、备份恢复、扫描与重放、独立核账、CLI 和独立 Skill。
- 后台 `node --test --test-concurrency=1 tests/web-smoke/{arbitration,board,child-review,delivery,market,navigation,spending}.mjs`，隔离浏览器 18 项通过，退出码 0，无跳过；不是浏览器全量。

## 接续

下一轮 R5a 检查依赖方向、循环和跨域接口，并用违规样例及真实选测验证。交易选测仍保守，重点复查摘要、任务页、恢复与客户端之间的范围。综合验收留给 R5b；本轮未做容器和容量演练，未连接正式公会、未部署。D30 暂停。

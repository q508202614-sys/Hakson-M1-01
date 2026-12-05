# M1-01 窗口 3 · 核心业务引擎

交付归属为窗口 3（业务引擎）。`src/business/` 内的 4 个模块、`tests/` 内的 3 个测试文件和本说明均属于该部分。

将本目录下的 `src/business/` 与 `tests/` 合并到项目根目录。项目须保留原有冻结文件 `src/contracts.py`。业务示例使用 D01 脱敏模拟数据。

## 接口

| 接口 | 输入和结果 |
|---|---|
| `matcher.run_matching(command, requirement, inventory, rules, inventory_version)` | 输入同一读取快照内全部有效房源与价格配置的配对列表，返回统一 `MatchRun` |
| `matcher.match_score(candidate)` | 按已知维度计算 0–100 分，PASS 得 2，PARTIAL 得 1，FAIL 得 0，全未知返回 None |
| `matcher.refresh_status(run, inventory_version)` | 当前库存版本不一致时返回标为 STALE 的记录 |
| `pricing.price(profile, rules, requirement, months=..., flex=..., proposed=...)` | 返回 `PricingCalculation`，拟报价默认取折后标准租金 |
| `pricing.validate_benefits(...)` | 返回目录校验后的权益列表及含量化价值和来源的快照 |
| `pricing.recommend_benefits(...)` | 根据明示偏好、产业适配和工位规模从目录建议最多两项，调用方确认后传入报价命令 |
| `workflow.process_inquiry(...)` | 注入询盘和匹配仓储、需求提取器、库存加载器及可选解释器，返回 `WorkflowResult` |
| `workflow.create_quote(command, run, requirement, inventory_version, rules, catalog)` | 返回 `(QuoteRecord, ApprovalRecord 或 None)` |
| `approval.decide(quote, approval, command)` | 返回已决策的报价和审批记录 |
| `workflow.issue_quote(quote)` | 返回已出具记录和客户白名单视图 |

## 集成约定

- Application Service 将加载器连接到 SQLite 仓储，在同一读取快照内取库存版本、房源、价格配置和规则。保存报价前在同一事务内核对库存和需求版本，并一起保存报价和审批记录。保存人工决定时校验审批者权限，并以待审批状态为条件更新两条记录。
- 房源新增、停用、更新和授权变动由数据层原子递增全局库存版本。读取匹配记录时调用 `refresh_status` 并保存状态。已发报价使用原始快照。
- 冻结契约的 InquiryRepository 没有更新询盘状态或保存需求的方法，MatchRepository 没有按候选 ID 回查的方法。应用层须使用自己的持久化接线保存最新需求版本并回查匹配。当前交付使用注入的测试替身验证业务路径，SQLite 适配和 AI 服务联调待完成。
- `area_min_sqm`、`area_max_sqm`、`space_types` 和 `must_have_features` 按硬约束处理。提取器应将非硬性偏好放入偏好字段。团队人数作为工位代理；面积目标偏差 10% 以内通过，25% 以内部分满足。缺失的硬性属性会阻止直接报价。预算弹性只控制候选分层。
- 金额按分四舍五入。数据库授权中的 `max_autonomous_discount_rate` 按最大减价比例解释，与授权最低月租取较严格的限制。现行标准价可在无自主调价配置时使用，任何偏离标准价的手动调价都检查授权。
- 冻结契约的权益目录没有工位型或互斥组字段，调用方应从数据层映射 `per_workstation_ids`、`industry_benefit_ids` 与 `exclusive_groups`。固定权益数量以上限 `default_quantity` 校验。已量化权益价值保存在快照，租金公式独立计算。

## 测试

使用 Python 3.11+、Pydantic 2.x 和 pytest。合并文件后在项目根目录运行。

```powershell
python -m pip install "pydantic>=2,<3" pytest
python -m pytest -q tests/test_matching.py tests/test_pricing.py tests/test_workflow.py
```

覆盖预算边界、不可行房源、未知属性、刷新库存、12/24/36+ 月折扣、18 个月缺规则、85 折边界、3/4 项免费权益、重复权益、重复询盘、缺预算、政策咨询，以及 F05 三年租金 24,570 元触发审批和历史报价快照。

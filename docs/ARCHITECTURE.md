# M1-01 AI Leasing Agent — 架构与集成设计

- 版本：V1.0
- 架构：模块化单体（Modular Monolith）
- 部署：本地 Streamlit 单进程 + SQLite
- 目标：单人 8 小时完成可演示核心闭环

## 1. 架构决策

### 1.1 模块化单体，不采用微服务

单人开发、时间短，微服务会增加部署、通信和调试成本。模块通过 Python 包、Pydantic Contracts 和 Repository Protocol 解耦，但 V1.0 所有模块在同一 Python 进程中运行。将来可将 Application Service 包装成 API，本次不做。

### 1.2 SQLite 是唯一权威业务数据库

- Excel 只作为初始导入源。
- Streamlit `session_state` 只保存 UI 状态，不是持久化数据。
- AI 对话历史不是业务记录。
- SQL 只能出现在 Repository 层。
- SQLite 开启外键、WAL、busy_timeout 和事务。

### 1.3 AI 与确定性规则隔离

AI 只负责需求提取、意图识别、候选解释和权益建议。Python 负责校验、去重、筛选、排序、预算分层、价格/折扣/权益计算、审批、报价快照。AI 不直接写库，不得变更报价或审批状态。

## 2. 逻辑架构

```mermaid
flowchart TD
    UI[Streamlit UI] --> APP[Application Service]
    APP --> EX[AI Extractor]
    APP --> REPO[Repositories]
    APP --> MATCH[Matching Engine]
    APP --> PRICE[Pricing Engine]
    APP --> APPROVAL[Approval Engine]
    APP --> EXPLAIN[AI Explainer]
    APP --> EXPORT[Quote Exporter]
    REPO --> DB[(SQLite)]
    EX --> LLM[LLM Provider Adapter]
    EXPLAIN --> LLM
    MATCH --> REPO
    PRICE --> REPO
    APPROVAL --> REPO
```

约束：
- UI 只能调用 Application Service。
- AI 模块不得 import Repository 具体实现。
- Business 纯计算函数只接收 contracts 数据，不直接执行 SQL。
- Repository 是唯一 SQL 边界。
- Application Service 负责事务协调和用例编排。
- 客户报价导出只接受已批准的 CustomerQuoteView。

## 3. 项目目录

```text
M1-01-AI-Leasing-Agent/
├── app.py
├── requirements.txt
├── .env.example
├── README.md
├── data/
│   ├── source/official_D01.xlsx
│   └── app.db
├── docs/
│   ├── PROJECT_SPEC.md
│   ├── ARCHITECTURE.md
│   └── INTEGRATION_STATUS.md
├── src/
│   ├── __init__.py
│   ├── contracts.py
│   ├── application/service.py
│   ├── data/database.py
│   ├── data/repositories.py
│   ├── data/importer.py
│   ├── ai/llm_client.py
│   ├── ai/extractor.py
│   ├── ai/explainer.py
│   ├── business/matcher.py
│   ├── business/pricing.py
│   ├── business/approval.py
│   ├── business/workflow.py
│   └── export/quote_exporter.py
├── tests/
└── .gitignore
```

## 4. 模块职责和依赖

| 模块 | 允许依赖 | 禁止 |
|---|---|---|
| contracts.py | Pydantic、标准库 | SQL、LLM、业务实现 |
| data/ | contracts、sqlite3 | Streamlit、LLM |
| ai/ | contracts、LLM SDK | SQL、价格计算、审批 |
| business/ | contracts、纯 Python | Streamlit、直接 SQL、LLM |
| application/ | 各模块公开接口 | 将业务规则写在 UI |
| export/ | contracts、PDF 库 | 自行计算价格 |
| app.py | Application Service、contracts | 直接 SQL、直接 LLM |

## 5. Application Service 用例边界

```python
class LeasingApplicationService:
    def process_inquiry(self, command: ProcessInquiryCommand) -> WorkflowResult:
        # 保存原文、提取、校验、匹配、定价预览、解释

    def list_properties(self, filters: PropertyFilters | None = None) -> list[PropertyRecord]:
        # 查询当前有效房源

    def upsert_property(self, command: PropertyUpsertCommand) -> PropertyRecord:
        # 更新房源、价格、版本快照，并使旧匹配失效

    def run_matching(self, command: RunMatchingCommand) -> MatchRun:
        # 使用最新需求、房源、规则运行匹配

    def create_quote(self, command: CreateQuoteCommand) -> QuoteRecord:
        # 创建不可变报价快照；有红线时只生成内部审批草稿

    def submit_for_approval(self, quote_id: str, comment: str | None = None) -> ApprovalRecord:
        # 提交人工审批

    def decide_approval(self, command: ApprovalDecisionCommand) -> ApprovalRecord:
        # 保存人工批准/拒绝

    def deactivate_property(self, property_id: str, reason: str) -> PropertyRecord:
        # 停用房源并触发版本/匹配失效

    def get_quote(self, quote_id: str, view: QuoteViewType):
        # 返回 InternalQuoteView 或 CustomerQuoteView 白名单对象
```

精确签名以 `src/contracts.py` 为准。

## 6. 数据库关系

```mermaid
erDiagram
    CUSTOMERS ||--o{ INQUIRIES : has
    INQUIRIES ||--o| REQUIREMENTS : parsed_as
    INQUIRIES ||--o{ MATCH_RUNS : matched_by
    MATCH_RUNS ||--o{ MATCH_CANDIDATES : contains
    PROPERTIES ||--|| PROPERTY_PRICING_PROFILES : priced_by
    PROPERTIES ||--o{ PROPERTY_VERSIONS : versioned_as
    INQUIRIES ||--o{ QUOTES : receives
    PROPERTIES ||--o{ QUOTES : quoted_as
    QUOTES ||--o{ APPROVALS : reviewed_by
```

核心表：`customers`、`inquiries`、`requirements`、`properties`、`property_pricing_profiles`、`property_versions`、`pricing_rule_sets`、`benefit_catalog`、`match_runs`、`match_candidates`、`quotes`、`approvals`、`audit_logs`、`system_meta`。

## 7. 匹配策略

采用“硬约束过滤 + 维度比较 + 分层排序”，不采用不可解释的单一 AI 分数。

维度状态：
- PASS：有数据且满足。
- PARTIAL：接近或部分满足。
- FAIL：明确不满足。
- UNKNOWN：房源或客户数据缺失。

只有客户明确说“必须/至少/不得”等才形成硬约束；“左右/最好”默认为目标或偏好。未给工位数时，可用团队人数作容量代理，但 UI 必须说明是估算。未知交通等属性不计优势、不计失败，展示“暂无数据”。

排序优先级：
1. 房源状态有效且可租。
2. 硬约束满足程度和严重缺口。
3. 预算层级（预算内优先、弹性内升级其次）。
4. 面积与工位差异。
5. 空间类型、产业定位、已核验配套。
6. property_code 稳定排序。

## 8. 价格与审批执行顺序

1. 读取当前房源价格配置和规则版本。
2. `base_rent = base_rent_override or (rent_min + rent_max) / 2`。
3. 查找明确租期档：12→1.00；24→0.95；36+→0.90；其他期限没有明确规则则阻止自动定价。
4. `standard_monthly = base_rent * lease_discount_rate`。
5. 手动调价必须先校验自主授权；授权未配置时不得自动通过。
6. `effective_discount_rate = proposed_monthly / base_rent`。
7. 检查官方红线：报价低于参考下限、有效折扣低于 0.85、免费权益项目数 > 3。
8. 检查安全控制：超自主授权范围、权限未配置却申请调价、特殊条件。
9. 任一触发器成立，Quote 状态为 PENDING_APPROVAL。
10. 全部金额使用 Decimal；PDF 不得自行计算。

`rent_min_monthly` 是 D01 参考区间下限和审批红线，不等于业务员自主调价权限。

## 9. 房源版本和报价快照

- 影响匹配/报价的属性变更必须在同一事务内更新当前记录、增加房源版本、写入 property_versions、递增全局 inventory_version、标记旧匹配 STALE。
- MatchRun 保存生成时 inventory_version；与当前版本不一致即过期。
- V1.0 使用懒重算：用户重新打开/刷新客户时再匹配，不后台重算全部客户。
- Quote 保存房源、价格配置、规则、需求、权益快照。
- 已生成报价不受后续房源修改影响；重报时创建新记录。

## 10. AI Provider 和失败降级

LLM Provider 通过 Protocol 隔离，模型 API 和密钥通过环境变量配置。

- Timeout/网络/限流：返回 `AI_PROVIDER_UNAVAILABLE`，保留原始询盘。
- JSON 无效：有限重试；仍失败返回 `AI_OUTPUT_INVALID`。
- 字段校验失败：返回需人工修正字段。
- AI 解释失败：仍可显示结构化候选/计算结果，但解释标记不可用。
- 不得用静态文案伪装模型成功。

## 11. 安全和隐私

- `.env`、`data/app.db`、客户资料、导出报价加入 `.gitignore`。
- 客户视图为白名单 DTO，不含参考底价、授权区间、审批触发器。
- 房源价格权限修改记录操作者和原因。
- 不能仅靠隐藏 UI 组件保护商业机密。

## 12. 测试

无需真实 API 的单元测试：
- Contracts 类型和范围校验。
- D01 导入数量、字段和数量差异报告。
- L01/L03 重复检测。
- 8 套房源候选筛选。
- 12/24/36+ 折扣档及未知租期。
- F05 三年折后 24,570 元，触发低于 25,600 元审批。
- L06 缺预算待确认。
- L07 对比 F05 的 320㎡/45 工位与 350㎡+/50 人，显示缺口。
- 免费权益 3 项不因数量触发，4 项触发。
- 自主价格权限未配置时，手动调价不自动放行。
- 房源更新使 MatchRun STALE。
- 历史报价快照不随房源修改变化。
- 客户视图不包含内部字段。

端到端：L02 正常匹配、L04 报价审批、L06 待确认、L08 政策咨询、L09 自拟新输入。

## 13. 本地运行和比赛交付

- 本地运行：`streamlit run app.py`。
- 演示前运行：`pytest -q`。
- 比赛手册要求产品类提交公网免登录体验链接，或本地部署受限时提交完整真实操作录屏；本项目本地演示时必须准备完整录屏。
- PPT 命名：`M1-01_队名_项目名_PPT.pptx`。

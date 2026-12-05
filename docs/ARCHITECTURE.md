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

## AI 顾问增量决策约定

新 CRM 推荐流程读取全部有效库存，Python 计算真实价格、条件差异和报价限制，AI 使用原始询盘、结构化需求、规则策略及证据字段评分、排名、分区和撰写分析。AI 结构化输出由服务端验证，不能提供可写价款、库存或审批字段。缺核心信息仍可初步分析，政策咨询免房源调用。正式报价继续由确定性 Python 服务决定。旧版候选解释与历史快照保持可读。


## 候选预算分区校验补充
AdvisorCandidate 增量增加 allowed_sections，由 Python 按已计算价格、预算探索范围及硬冲突给出可用分区；不指定 AI 分数与排名。AI 仍自主分析排序，输出继续经过原有严格校验。房源卡片可建立独立报价并就该房源修改商务条件，沿用报价修订、红线审查与批准流程。


## 临时演示隔离
临时演示由Application Service克隆当前SQLite库存与规则到会话临时SQLite，再清理副本客户业务记录。UI不执行SQL；Repository统一负责backup及事务清理。正式客户数据仅在明确选择正式模式后写入。重置当前库需要操作者确认，保留自动SQLite备份与原始D01样本。没有新增数据库种类或外部服务。


## 用户确认的粗筛与大客户规则（2026-12-05）
本条替代原全部有效库存直接交给Advisor的召回口径。第一次AI对目标面积/约数提取有证据及依据的合理范围；Python按明确面积范围、容量、客户预算及当前预算弹性、租期对应的确定价格做粗筛，剔除已知数值不满足的房源后才发起第二次AI分析。缺字段仅跳过相应筛选，不捏造条件；无候选不调用房源决策AI。租期缺失仍允许初步匹配，不出确定金额正式单据。AI继续自主评分排序解释，Python不编造AI分数。
大客户门槛按用户确认使用基准月租×12≥300000人民币，不按折后年租金判断。新增可版本化pricing字段key_account_annual_threshold及KEY_ACCOUNT审批原因，官方D01原始数据保持不变。大客户标签与强制人工审批同步显示，AI无法自动批准；客户PDF不显示内部审批规则。F05基准年租327600，折后294840仍为大客户。历史快照不回写，新匹配采用新规则。


## 召回放宽与统一报价入口（后续修订）
本条替代前一版按容量和预算强排除的召回策略。目标面积按上下各50㎡探索，AI推断的范围可在召回时按目标重新展开；客户明确给出的面积上下硬限制继续保留。人数容量不足、超预算、租期未确认或未命中官方折扣档不直接从AI候选中剔除，交AI解释妥协及未知，但不放宽正式报价资格、价格算法、审批及大客户红线。新规则以SQLite规则版本留档。
报价修改、审查、审批及PDF统一在报价管理。匹配页仅选择房源跳转，客户管理只读展示历史AI推荐及历史报价跳转。get_customer_match_history校验客户归属并按run_id读取候选快照和advisor_decisions，不重新分析，不覆盖旧记录。


## AI预算解释输入与显示
第二次AI输入增加明确的customer_budget（客户愿付每月租金、币种、月度周期）与逐房源rent_context（基准月租、租期折扣、折后月租、币种、月度周期）。不新增预算差额计算供模型照抄，由AI比较原始预算与折后月租，说明预算内、恰好用满或超预算。提示词明确不可混用基准租金、折后租金、探索弹性和年度金额；预算不足或价格未知时不猜。现有Python价格计算、授权及审批规则继续独立执行。界面并列显示客户月预算和折后月租，优势绿色、不足及未知橙色，人工审批风险红色。模型仍可能输出错误，不宣称仅靠提示词就能绝对消除推理错误。


## 统一入口与显式两步匹配
工作台仅录入、提取、确认需求，所有客户/样本使用同一个“进入客户匹配”入口。客户管理的相同按钮仅跳转，不隐式调用模型或创建报价。
匹配页三项主操作：①prepare_candidate_list只读最新库存并执行Python粗筛、定价、保存候选；可由export_candidate_list下载非正式报价的CSV，不调用AI。②analyze_candidate_list只分析第一步已保存的最新有效run，调用一次现有Advisor；成功结果重复读取不重调，失败重试保留前次历史。③修改需求调用既有确认服务保存新requirement_version并刷新，旧run失效，必须先重做①再②。服务端验证客户归属、最新run_id、需求版本、库存版本和规则版本，不能仅靠UI禁用。
报价选择按钮只在有效AI分析及可报价条件下开放，点击跳至统一报价管理，匹配页不编辑报价。旧组合分析API保留兼容既有自动化及测试，UI入口改用显式分步服务。


## 无结果逐轮扩大召回
Python常规面积召回为空时，以当前配置的50㎡步长逐轮向外扩大，取第一批有候选的轮次后停止，再由用户显式点击AI分析。不反复调用AI搜索，不捏造房源，也不要求一定有合适结果。实现基于有效库存计算首次命中轮次，计算量受库存数量限制，不会因极大需求面积无限循环；无有效库存时直接返回无候选。
扩大召回只改变候选集合，不改客户原始约束、原始匹配差异、价格或审批。CandidateRecord和AdvisorCandidate增量加入recall_round/recall_notes，随已有候选快照保存，无SQL表迁移。扩大候选强制为待妥协不可报价，AI只能放入条件妥协区并说明缺口；客户接受后需人工修改需求并重新①②，才能再次校验报价资格。列表、CSV及客户历史可查看轮次与说明。L07在第1轮召回F05，仍保留面积不足及工位不足。


## 待确认推荐门槛与临时租期（最新规则）
本条替代过去缺任一核心项仍可推荐的策略：面积、人数、预算任一缺失时，仅保存资料并提示补齐，Python不生成候选、AI不进行房源推荐。仅缺租期且其他三项齐全时，可暂用规则中的provisional_lease_months=12测算月租并进行AI推荐；原RequirementProfile.lease_months仍为空，缺项与待确认状态不消除。已有至少36个月等有效期限约束不改成12个月。
CandidateRecord及AdvisorCandidate新增assumed_lease_months，保存临时测算来源。页面需求摘要、房源卡片、CSV及客户历史标注临时租期。临时测算不生成确定合同总额，不可创建正式报价；人工确认实际租期后修改需求，重新执行Python及AI两步。服务端门槛同时覆盖分步及旧工作流匹配调用，不能通过旧清单绕过。政策咨询仍不强制补租赁字段。


## 演示管理页面密码锁
客户管理与房源管理在渲染前共用会话级密码门禁，未解锁只显示密码框并停止页面渲染；密码由Application Service读取DEMO_MANAGEMENT_PASSWORD并常量时间比较，不写SQLite、不写日志。SHOW_DEMO_PASSWORD_HINT控制是否显示演示密码提示，本地按用户要求启用。解锁授权仅留在当前Streamlit会话，可用重新上锁清除；规则编辑授权保持独立。此门禁不增加模型调用。


## 完整报价制作、核验、人工确认与历史查询（最新流程）
报价来源为已选择候选、需求快照、客户手工联系方式、房源/规则版本及AI推荐权益。报价制作中可人工补客户资料、修改金额租期权益，并录入逐项其他费用（每月/一次性；未填金额为未知，不当0元）。QuoteAdditionalCost通过公共contracts随不可变QuoteSnapshot留档；费用合计由Python计算，补贴单列不自动抵租，未知费用不进入已确认合计。
第三次AI以原客户需求、工位面积、确定价格、折扣、已选权益/目录测算和费用表核验，必须覆盖CAPACITY/RENT/DISCOUNT/BENEFITS/OTHER_COSTS五项且引用已知事实。quote_review_reports新增表保存结构化核验报告，原quote_reviews兼容；缺项、非法证据、模型不可用不得伪称通过。未知其他费用明确待确认。
所有新正式报价必须人工确认，AI绿灯也不能自动批准。release_reviewed_quote兼容入口改为提交人工而非批准；修改仍生成新草稿并使旧审批失效。人工确认后，从报价历史查询查阅及下载正式PDF。报价制作、人工审批、历史查询清楚分区，匹配页只跳转不填写，客户页只查历史及跳转。
客户PDF白名单增加确定性计算明细，包含基准、租期折扣、调整额、最终月租、年度/租期租金、权益数量公式、已确认费用及未知费用说明。底价区间、授权、内部备注和核验报告不进入客户PDF；人工费用/权益公开文本中若含内部底价等敏感措辞，导出受阻并要求修订。已批准快照不回写，旧核验报告可补核验；规则更新后未批准报价仍按既有版本核验机制要求刷新。


## Demo客户反馈、议价与双人工环节（最新流程）
新演示报价中，官方租金及折扣正常确定计算，工位补贴按SQLite目录100元/工位/月单列；没有已确认金额的其他费用统一显示“演示暂无”，不再录入模拟金额。新QuoteSnapshot记录demo模式，历史已存快照不改。
AI核验生成模板后进入独立客户反馈演示页，只显示公开报价数据，不显示内部报告/底价/授权。客户可接受、暂不接受，或以期望月租/期望折扣二选一议价，也可按行申请额外免费权益。重复权益去重，目录权益按真实目录校验，免费权益总项数包含原有和新增，不按工位数量计项。变更生成新报价并使旧审批失效，客户反馈按事件独立留存。
未触及前置红线的接受/议价方案进入最终人工审核。跌破参考下限、有效折扣低于0.85、免费权益超过3项、明确超配置授权、大客户及特殊商业条件，先进入人工审批，审批通过后仍需另一条最终人工审核动作，之后才允许正式PDF。接受模板不能豁免模板已有红线。未配置自主调价权限不会自动授权业务员，此类常规调价仍由最终人工审核人明确确认；明确超出已配置授权仍需前置审批。
新增quote_customer_responses事件表及quote_exception_approvals记录表，既有approvals作为最终审核记录；SQLite事务核验当前版本，服务端禁止跳过任一步。人工审批通过时quote状态仍PENDING_APPROVAL，不得下载；最终审核后才APPROVED。人工审批驳回后不出单。更改价格或权益的新quote_id不能复用旧审批。
正常API调用维持需求提取、推荐分析、报价核验三类；接受不重复调AI，议价修改才再核验一次，重复申请已有权益不调用AI。有效折扣、官方租期折扣、客户申请折扣分开提供，不混淆1年100%与客户7折申请。


## 客户报价主记录与红线弹窗
同一客户在报价列表、客户管理及审批页只展示最新报价主记录，保留不可变版本于主记录的修改历史。新增QuoteSnapshot.quote_number及CustomerQuoteView.quote_number可选字段，后续修订沿用首次客户报价序号，PDF优先展示此号；旧快照默认空，原PDF口径兼容。业务内部quote_id仍区分版本、审批及审计，不能用新版本复用旧审批。新增字段均JSON兼容，不改变SQLite表结构。
客户接受/议价及人员修订触及现有审批红线时，保存后跨rerun保留必须人工审批弹窗，需点击我已知晓关闭；人工审批页自动展开当前报价并红色提示。弹窗仅告知，不代替服务端审批限制。


## 2026-12-05 演示0元费用与客户反馈唯一修改入口
本条替代此前演示费用“暂无/待确认”口径。新演示报价的物业费、空调费、水电及其他能耗费、押金、税费口径均为0元，页面及PDF蓝色提示仅作为演示，不代表实际收费或免收承诺。新增demo_other_costs_zero于规则与快照，旧快照默认false保持历史口径；新报价保存五条0元费用而非仅UI替换。费用事实fees.demo_zero=true、fees.pending为空，第三次AI不因明确演示0元要求补填。工位补贴仍按目录100元/工位/月单列，其他无货币价值权益不编造金额。
删除招商人员修订报价表单，保留Service修订能力用于客户反馈内部版本保存。报价制作仅核验模板与打开客户反馈。月租/折扣/权益三种选择统一提交，附加商务条件也通过该入口记录并按特殊条件触发审批；接受不绕过模板已有红线。前置审批只能处理需审批且已提交的记录，审批通过后仍需最终人工审核。
历史主记录增加workflow_status和next_step：待AI核验、待客户反馈、继续沟通、未审批、未审核、可下载、已驳回、已作废；历史查询表格、下拉及详情显示中文阶段，继续处理跳转到相应步骤。未审批指前置审批未通过，未审核指等待最终人工审核，可下载仅限已批准/已出具。
规则升级后已有未完成旧版本按既有过期检测要求重新匹配；已批准历史快照不回写。


## 2026-12-05 提取后数据库/AI查重与人工确认入库
新增analyze_intake统一作为工作台手工粘贴、D01样本和CRM新录入/新触点入口。样本只是原始输入，不再用导入重复标记跳过第一次AI。旧低层接口保留兼容，前端不调用其样本快捷去重分支。
先在SQLite intake_duplicate_reviews暂存原文、人工联系方式和提取结果，再对当前数据库真实已存客户触点召回相似候选。对全部现存客户进行原文/身份/结构化需求比较，按客户聚合最多20个合理候选交给一次额外AI查重；没有相似候选不增加查重调用，正常保存客户资料。未分析入库的D01样本不当作CRM真实客户。
AI返回需求相似度、公司身份判断(LIKELY_SAME/UNCERTAIN/DIFFERENT)、0至1置信度、理由及证据字段，均通过contracts/Pydantic及真实客户ID、证据存在性和候选覆盖验证。需求一致不构成公司身份事实；即使高置信也不自动合并。候选存在时暂不创建新客户，人工选择分别入库或关联已有客户。分别入库不受同名/同原文自动合并；关联只新增渠道触点，原公司、联系方式、需求及历史匹配报价不覆盖；新提交的不同联系方式保存在本次录入审计快照中。
重复点击确认幂等，已有人工结果不被并发AI重试覆盖。AI失败显示真实失败，原资料和提取结果保留，允许重试查重或人工决定。待确认记录持久化，可在重新打开页面后恢复，演示重置同步清理并先备份。只比较当前选定数据库，临时演示与正式库仍按现有隔离规则运行。
公共模型增量：IntakeDuplicateAssessment、IntakeDuplicateReport、IntakeResolutionCommand。新SQLite表CREATE IF NOT EXISTS兼容迁移；价格、匹配、审批业务规则未改。


## 2026-12-05 报价申请后AI审核与审批修订
新规则quote_ai_on_request=true：初始标准报价模板只使用真实匹配数据、目录权益及Python定价，不调用第三次报价审核AI、不显示初始AI红灯。客户接受标准模板后无需该次AI，仍须最终人工审核。提交价格/折扣/权益或附加商务条件申请时才调用一次报价审核AI；原需求提取/推荐和独立CRM查重不受影响。
AI模型未完成、requires_human为true、任一核验非PASS或存在待确认信息，均转前置人工审批。未知/目录外权益必须人工确认，随意文本不能仅因免费权益未超过3项而放行。Python保留独立底价、有效85折、免费权益总项数、大客户及已配置授权等规则；即使AI通过也不能覆盖Python红线。初始不显示红灯不是豁免，客户接受模板时仍执行这些底线。
申请通过AI且无Python红线→最终人工审核；申请AI不通过或触线→人工审批→最终人工审核→正式PDF。requires_human在新prompt中明确指前置审批，不能用所有报价最终均人工审核这一事实把全部申请机械判失败。演示0元费用及标准目录权益已知数据不凭空制造缺项。
人工审批页新增审批中修改方案，仅当前待审批记录可编辑月租/折扣（二选一）、租期、目录及自定义权益、商务条件。保存产生本条报价新版本，重算并调用一次AI，原版作废、旧审批失效；即使修订消除风险，仍须确认新版本的本次审批，再最终人工审核。未改字段保留原值，不能误清权益或重置金额；数据库当前版本/可用性照常验证。原客户申请和修订条款留存渠道记录。
权益输入改成独立逐条文本框，新增一条作为form提交保留已填内容；空项忽略、重复项去重。规则新字段默认false兼容旧快照，新流程只用于新规则报价，旧历史不回写。


## 2026-12-05 保存刷新报价表、接受后AI与最终制作顺序
新规则quote_confirm_before_audit=true替代之前提交修改即送审的页面流程。save_quote_proposal通过统一服务保存当前DRAFT的价格/折扣/权益修改，调用Python重算，不调用AI、不创建审批，作为draft_only客户反馈持久化；内部保留版本，同客户报价序号不变，原版不可再接受。保存返回后重选当前版本、刷新表格/表单/月租折扣摘要并清除旧PDF会话缓存。仅保存的版本不能调用confirm_quote_draft绕过接受。
客户确认已保存报价再接受，调用一次AI审核（包括未修改的初始模板），显示独立AI审核页面；按既有Python底线与AI结果进入人工审批或人工审核。旧quote_ai_on_request流程通过新字段默认false保留兼容，不改历史快照。审批中的修订仍重算并重新审核，不能复用旧审批。
报价工作区显示顺序：报价表→AI审核→人工审批→人工审核→制作报价单→历史查询。原内部section键为兼容旧导航保留并映射显示名；匹配选房打开报价表，不跳到制作。未触发审批的方案跳过审批；最终人工审核通过后为待制作，显式制作后ISSUED才可下载。历史查询对尚未制作的新版本只引导制作，不绕过最终环节。
官方租期优惠与本次报价折扣分开标注；改最终月租时有效折扣=最终月租/基准月租，原申请折扣字段清空防止残留；改折扣时月租=基准月租×申请系数，年租及合同租金按既有确定性规则重算。后续只加权益不会把已保存金额重置。界面金额统一2位小数，当前月租/折扣置于报价表顶部；最终PDF读取已批准不可变快照的最新数值。


## 2026-12-05 公网比赛演示口令与数据重置
按用户明确要求，.streamlit/demo.toml配置公开演示口令123456。在部署目录无本地.env且该配置启用时，将客户/房源管理、规则设置、演示重置统一使用该口令并显示演示提示；仅覆盖这些演示门禁，不更改任何LLM/API Secrets。本地.env存在时保持本地口令不变。生产使用须关闭public_demo.enabled并配置正式鉴权，公开演示口令不是生产凭据。
公网Demo强制每访客会话独立临时SQLite；发布代次标记使旧缓存服务与陈旧询盘ID在首次更新后失效一次，之后同一会话正常保留客户历史。旧服务器共享业务库不再作为新访客演示库，不将D01样本自身的导入重复标记当CRM客户。
侧栏增加默认展开的演示重置入口，在管理页未解锁时也可看到。须正确管理员密码及显式确认后才能调用Application Service重置；重置前自动备份，删除客户、询盘、提取、待查重、匹配、AI报告、报价与审批，保留8套房源、规则版本及8条官方样本。同步清会话选择/旧PDF/AI内存缓存，回到招商工作台。清缓存与清库明确区分。

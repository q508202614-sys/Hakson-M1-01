# UI 重建计划

2026-12-05 · Phase 0 现状检查

本次范围为代码与本机 SQLite 只读检查。后续保留 Python、Streamlit 和 SQLite，Streamlit 经 ServiceAdapter 调用 Application Service，业务写入经 Repository 完成。AI 只提取和解释，房源、规则、价格和审批由应用服务与确定性 Python 逻辑处理。D01 是脱敏种子数据，运行时业务页面从 SQLite 读取。

## 已有功能与改造点

| 区域 | 当前实现 | 改造点与预计文件 |
|---|---|---|
| 页面与导航 | app.py 当前一级入口为招商工作台、智能匹配、房源管理、报价审批、报价管理 | 改成招商工作台、客户管理、房源管理、报价管理、招商规则设置。将智能匹配放入工作台，将报价审批放入报价管理，复用既有渲染与服务调用。涉及 app.py、src/ui/pages/home.py、matching.py、quotes.py、approvals.py、tests/test_ui.py。 |
| 客户与询盘 | 工作台支持录入原文、选择数据库内的 D01 样本、手动补录和匹配。服务保存询盘、检查重复并维护需求版本。数据库已有 customers 和 inquiries.customer_id，联系信息可存客户 details。当前界面没有专门的客户录入与管理流程。 | 新增客户列表、搜索、查看、编辑、选择现有客户和关联询盘，保留原工作台快捷录入和未关联历史。涉及新增 src/ui/pages/customers.py，以及 home.py、src/ui/service_adapter.py、src/application/service.py、src/data/repositories.py，公共契约有需要时做兼容扩展。 |
| AI 提取与解释 | 模型从环境变量配置，Provider、Extractor 和 Explainer 分离。存在结构化校验、原文证据校验、纠正重试及手工降级。服务内存 results 保存当前流程结果，已确认需求与匹配版本可从 SQLite 恢复。 | 切换 SiliconFlow DeepSeek V4.1 Flash 后做真实结构化及失败回归。把必须跨会话查看的数据与瞬时提示区分开，按需持久化。涉及 .env.example、README.md、src/ai/llm_client.py、extractor.py、explainer.py 和相关测试。优先用配置切换，Provider 代码仅在接口兼容问题确认后修改。 |
| 房源与匹配 | 房源支持新增、编辑、停用、参考价格和授权配置，已有房源版本记录。匹配按当前有效房源与保存的需求计算，库存或需求更新后旧匹配可识别为过期。 | 保留引擎与历史数据。由工作台呈现筛选、候选差异、预算弹性和重新匹配操作。仅在现有视图缺项时扩充适配器和读取接口。涉及 properties.py、matching.py、src/ui/service_adapter.py 和匹配测试。 |
| 定价、审批、规则 | Python 根据房源参考租金、已验证的 D01 规则、授权和权益决定价格及审批。报价持久化为不可变快照，审批状态单独记录。当前 pricing_rule_sets 与导入批次绑定，读取端校验原文后构造冻结的 PricingRuleSet，规则页面和可编辑规则版本均缺失。 | 新增招商规则页面，经服务校验、发布、审计并选择当前规则版本。新报价引用生效规则，已出具报价沿用原快照。报价管理内复用审批页。涉及新增 rules.py，以及 src/contracts.py、src/application/service.py、src/data/repositories.py、src/data/schema.sql、src/business/pricing.py、approval.py 和对应测试。先对齐可配置字段与权限，再实现编辑。 |
| PDF 报价 | src/export/quote_exporter.py 仅接受 CustomerQuoteView，使用 ReportLab 及客户字段白名单，导出时沿用核定价格。当前由报价页面直接调用导出函数。默认中文字体路径指向 Windows 宋体。 | 将 UI 导出入口收口到服务，保留客户视图和字段边界。为 Streamlit Cloud 配置可用的 Linux CJK 字体并验证中文渲染及下载。当前仓库未找到 packages.txt 或随应用提供的字体配置，云端 PDF 可用性未在本阶段验证。涉及 quotes.py、src/application/service.py、src/export/quote_exporter.py 及按实际字体方案新增的部署文件。 |

## SQLite 与迁移判断

本机以 SQLite 只读不可变模式核查已落盘快照。user_version 为 0，foreign_key_check 返回 0 条异常。快照包含 0 个客户、8 条询盘、5 个需求版本、8 套房源、1 个规则集、4 项权益和 5 次匹配记录。报价、审批表在该快照中均无记录。公网演示实例有独立的会话数据库，本次未读取。

- Phase 0 无需迁移。导航重组、现有字段的客户管理、房源与匹配 UI 调整、模型配置和导出入口收口均可先沿用现有表。
- 招商规则只读展示可先复用现有规则表。若验收要求编辑并发布规则，需要增量迁移，因为现有规则集主键绑定导入批次，且没有独立的生效指针。增加带版本的规则存储及生效引用，保留原始批次和报价快照。方案确定后在数据库副本验证幂等迁移、旧记录可读、既有报价不变和新报价使用生效规则，再用于业务库。
- 客户阶段优先使用已有主键、身份键及 details。新增必填实体字段、独立联系人或强唯一约束时才评估额外迁移。已有空 customer_id 的询盘先保持原状，由明确操作关联。
- 对后续必须跨会话恢复的 AI 解释或状态，先核对现有需求和匹配元数据是否满足要求。只有验收确需还原这些字段时再设计追加结构。

## 模型配置核对

本机 .env 当前配置为 SiliconFlow 兼容接口、Qwen/Qwen3.6-27B、超时 40 秒、enable_thinking 为 false。目标模型为 SiliconFlow 的 deepseek-ai/DeepSeek-V4.1-Flash，本机配置与目标不同。模板 .env.example 的模型项为空。公网应用的 Secrets 实际值在本阶段未核验，DeepSeek 调用也未实测。

官方来源：[SiliconFlow 模型升级公告](https://docs.siliconflow.cn/docs/release-notes/overview?release=model-upgrade-deepseek-v41-flash-upgraded-to-deepseek-v41-flash-1017)。

## Phase 0 后六个独立实施阶段

| 阶段 | 变更范围 | 阶段验收 |
|---|---|---|
| 1. 招商工作台与导航 | 建立五个一级页面，将现有匹配和审批并入目标页面保留入口，保留原始询盘、样本和手工路径。尚未实现的页面明确标记状态。 | Streamlit AppTest 核对一级导航、旧入口下沉以及录入、匹配重跑、批准路径仍可达。 |
| 2. 客户管理与询盘关联 | 增加客户列表、详情和编辑。工作台可选择客户后提交询盘，并从详情回到对应询盘和需求。 | 临时 SQLite 核对新建、编辑、搜索、去重、关联及旧的未关联询盘仍可读取，重开页面能恢复。 |
| 3. DeepSeek 与工作台联调 | 在测试配置使用 DeepSeek V4.1 Flash，保留来源证据和手工降级。联调结构化提取、解释和持久化需求恢复。 | 分别记录 L02、L06 与自编询盘的真实请求。L04 未明确月度预算时引导确认。另验证超时、证据不符和人工补录。 |
| 4. 房源管理与匹配 | 整理房源列表和版本视图，工作台比较匹配结果、缺项和预算层级。复用现有引擎。 | 在临时库新增、修改及停用房源，确认匹配读取新记录、旧匹配过期和历史报价快照保持原值。 |
| 5. 招商规则设置 | 增加规则概览和经验证的可编辑范围。实现增量迁移、生效版本、校验及审计，并接入确定性定价。 | 验证空库和旧库、重复执行迁移、非法配置被拒绝、规则生效前后新旧报价差异，原 D01 回归照常通过。 |
| 6. 报价管理与发布验收 | 将报价历史、人工审批、客户视图和 PDF 下载统一到报价管理。收口 PDF 服务入口，补齐本地和云端字体运行条件。 | 验证 L02/F04 核定月租 4,200 元、L04/F05 低于参考下限须先批准、L06 缺预算不能出正式报价。检查客户 PDF 无内部字段、中文可读，并在公网独立会话验证。 |

各阶段独立提交并执行相关回归，完工后更新 docs/INTEGRATION_STATUS.md。阶段之间保留可启动的工作流。验收时分别记录自动化测试、实际模型与云端结果。


# M1-01 数据管理模块

本交付对应 **窗口 1 / 数据工程**。将压缩包解到 `D:\Hakson-M1-01`，保持原目录结构。包内 `src/contracts.py` 是你提供的冻结契约的逐字节副本，项目根目录的 `contracts.py` 可保留原位。若项目已有 `src/contracts.py`，先确认它与冻结版一致。

| 路径 | 职责 |
|---|---|
| `src/data/database.py` | SQLite 初始化、连接和事务 |
| `src/data/schema.sql` | 关系、索引、约束、版本、审计 |
| `src/data/repositories.py` | 六个冻结 Repository Protocol 的 SQLite 实现 |
| `src/data/importer.py` | D01 Excel 检查、归档、事务导入和报告 |
| `tests/test_data.py` | 数据层测试和真实 D01 契约集成测试 |
| `D01_IMPORT_REPORT.json` | 本次实际导入报告，数据性质为脱敏模拟数据 |

## 运行与测试

在项目根目录执行。需要 Python 3.11+，SQLite 和 unittest 随 Python 提供。

```powershell
python -m pip install "pydantic>=2,<3" "pandas>=2.2,<4" "openpyxl>=3.1,<4"
python -m src.data.database ./data/app.db
$env:D01_WORKBOOK = 'D:/Hakson-M1-01/OPC-M1-01项目.xlsx'
python -m src.data.importer "$env:D01_WORKBOOK" ./data/app.db --report ./D01_IMPORT_REPORT.json
python -m unittest discover -s tests -v
```

没有设置 `D01_WORKBOOK` 时，两个依赖实际工作簿的测试会跳过。初始化可重复执行。SQLite 连接启用外键、WAL 和 5 秒忙等待。写事务用 `BEGIN IMMEDIATE` 串行化写入并在失败时回滚。

## Repository 调用示例

```python
from src.contracts import PropertyFilters
from src.data.repositories import SQLiteInquiryRepository, SQLitePropertyRepository

database = "data/app.db"
inquiries = SQLiteInquiryRepository(database)
properties = SQLitePropertyRepository(database)

duplicate = inquiries.get("L03")
print(duplicate.duplicate_of_inquiry_id)  # L01
print([p.property_code for p in properties.list(PropertyFilters(industry="总部办公"))])  # ['F05']
```

应用组装入口可以注入 `SQLiteCustomerRepository`、`SQLiteInquiryRepository`、`SQLitePropertyRepository`、`SQLiteMatchRepository`、`SQLiteQuoteRepository` 和 `SQLiteApprovalRepository`。仅数据层持有数据库路径、连接和 SQL。应用服务负责调用、流程校验和对外视图。AI 仅接收应用服务给出的输入并返回提取结果，其注入依赖中不得提供 Repository、数据库路径或写库工具。同进程执行的任意 Python 代码共享文件访问权限，部署级隔离需要独立进程或操作系统权限。

冻结 Protocol 未定义客户更新、需求保存或读取、价格与规则读取、房源停用和库存版本读取。数据层内部已实现这些操作，由应用组装入口绑定。房源同时校验房源和价格版本，任何有效变更会保存版本快照和审计记录并使旧 CURRENT 匹配变为 STALE。报价的计算结果和快照一经创建即冻结，审批与报价生命周期编排由应用服务负责。保存报价时，`property_snapshot` 应来自 `PropertyRecord.model_dump(mode="json")`，以便校验历史版本外键。

客户去重用完整的公司名、联系人和联系渠道组成身份键，任一项缺失时按客户 ID 查找。询盘原文和归档工作簿始终保留。客户更新遇到另一客户的相同身份时拒绝写入，由人工确认。

## D01 字段映射

| Sheet1 来源 | 目标 |
|---|---|
| 房源编号、楼宇位置、面积、规划工位、空间类型、推荐产业定位 | PropertyRecord 的 property_id、property_code、building_location、area_sqm、workstations、space_type、recommended_industries |
| 月租参考区间 | PropertyPricingProfile 的 rent_min_monthly、rent_max_monthly，单位为元/月 |
| 线索编号、来源渠道、客户咨询原文 | InquiryRecord 的 inquiry_id、source_channel、raw_text |
| 数据标注与考点提示 | 原始工作簿归档，可按 inquiries.source_row 定位 |
| 规则维度、规则内容与计算标准、AI 判定逻辑与风控要求 | pricing_rule_sets.payload，保留原文和行号；核验明确条款后读取冻结 PricingRuleSet |
| 可挂载扶持权益 | benefit_catalog，保留源文本及已知金额或时长 |
| 标题、说明和验收清单 | import_batches.workbook 原始二进制归档 |

任务卡数量为 12 套，实际 Excel 为 8 套。房源来自在管在租表，初始化为 ACTIVE。L03 与 L01 原文相同，保留为独立询盘并标记 DUPLICATE。客户身份、配套和结构化需求保持未知；自主调价权限初始化为 NOT_CONFIGURED。

相同 SHA-256 的工作簿重跑只返回已保存的报告。不同哈希的数据包若复用了已有编号，整批回滚，等待确认跨版本合并策略。未审核的版式、权益定义或关键规则文本变化会报错。

## 集成边界

数据层四项测试已使用真实 D01 和冻结契约通过。应用服务的事务编排和完整业务链路仍需集成验证。匹配算法、商业价格计算、审批判定、AI 和前端由各责任模块提供。


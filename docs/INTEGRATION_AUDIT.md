# M1-01 集成审计

## 现状与整合决策

- 数据工程已交付 SQLite schema、初始化、Repository、Excel 导入器及数据测试。项目当前未发现 app.db。规则从导入的原文取值并核对冻结口径，变更文本需要人工复核。集成时需为库存、规则和权益目录提供清晰的 Repository 读取接口，并验证报价与审批写入的事务边界。
- AI 工程已交付兼容 OpenAI 格式的 Provider、提取器、解释器和单元测试。需要接入服务工厂，验证真实调用、异常保留原文及手动结构化录入的闭环。
- 业务工程已交付匹配、定价、审批和依赖注入式工作流。已有业务测试，尚待联调。工作流接收库存加载回调和 Repository，由应用服务实现持久化、版本校验与审批协调。
- 前端与导出已交付在独立子树。UI 从 M1_UI_SERVICE_FACTORY 加载服务，当前缺少具体实现；适配器还需要 get_workflow、get_property_editor 等冻结协议之外的读接口。复用现有页面与导出，新增类型化服务入口，并验证正式报价不暴露内部字段。
- 三份 contracts.py 的 SHA256 完全一致。以 src/contracts.py 为正式入口，原始交付副本保留；冻结规范和状态文档当前位于根目录。状态表仍写着模块未开始，与磁盘交付不符。
- 根目录缺少 app.py、统一 requirements.txt、AGENTS.md 和服务工厂。未发现 Git 仓库。先保留原始交付快照，再实施代码改动。
- D01 工作簿以共享只读方式取得 SHA256，与导入报告一致。报告记录 F01–F08、8 条咨询、6 条规则、4 项权益、L03 重复 L01。任务卡写 12 套，按实际 8 套导入。工作簿标注为脱敏模拟数据。未知配套和未配置调价权限保持真实状态。
- 本机 python 指向 Windows 应用别名，py 未发现已注册运行时。尚未验证既有测试、真实 LLM 或 Streamlit 启动。

## 集成顺序

保护原始文件；统一契约和启动目录；实跑 D01 导入及库存版本；接入 Provider 和手动需求；接线匹配、快照与审批；联接前端和 PDF；测试 L02、L04、L06、房源更新、模型故障及独立自然语言输入；启动验收；更新 README、AGENTS 和状态。

## 递归文件清单

本清单只列文件名，不读取凭据文件内容。窗口 (1).txt 为空，其余窗口有交付记录。

- `~$OPC-M1-01项目.xlsx`
- `窗口 (1).txt`
- `窗口 (2).txt`
- `窗口 (3).txt`
- `窗口 (4).txt`
- `ARCHITECTURE.md`
- `contracts.py`
- `D01_IMPORT_REPORT.json`
- `INTEGRATION_STATUS.md`
- `M1-01-前端UI与报价导出\app.py`
- `M1-01-前端UI与报价导出\README_UI.md`
- `M1-01-前端UI与报价导出\requirements-ui.txt`
- `M1-01-前端UI与报价导出\src\contracts.py`
- `M1-01-前端UI与报价导出\src\export\quote_exporter.py`
- `M1-01-前端UI与报价导出\src\ui\gateway.py`
- `M1-01-前端UI与报价导出\src\ui\pages\approvals.py`
- `M1-01-前端UI与报价导出\src\ui\pages\home.py`
- `M1-01-前端UI与报价导出\src\ui\pages\matching.py`
- `M1-01-前端UI与报价导出\src\ui\pages\properties.py`
- `M1-01-前端UI与报价导出\src\ui\pages\quotes.py`
- `M1-01-前端UI与报价导出\src\ui\service_adapter.py`
- `M1-01-前端UI与报价导出\tests\test_ui.py`
- `OPC-M1-01项目.xlsx`
- `PROJECT_SPEC.md`
- `README_AI.md`
- `README_BUSINESS.md`
- `README_DATA.md`
- `siliconflow-api-key-1796438298144.txt`
- `src\ai\explainer.py`
- `src\ai\extractor.py`
- `src\ai\llm_client.py`
- `src\business\approval.py`
- `src\business\matcher.py`
- `src\business\pricing.py`
- `src\business\workflow.py`
- `src\contracts.py`
- `src\data\database.py`
- `src\data\importer.py`
- `src\data\repositories.py`
- `src\data\schema.sql`
- `tests\test_ai.py`
- `tests\test_data.py`
- `tests\test_matching.py`
- `tests\test_pricing.py`
- `tests\test_workflow.py`

## 审计后执行记录

已使用 Codex 自带 Python 3.12 完成依赖安装、编译、实际 D01 导入和本机 Streamlit 启动。四窗原始交付共备份 44 个文件，目录位于本次 Codex 工作区的 work/original-deliveries-20261205-104019。官方工作簿以共享只读方式复制，两个路径的 SHA256 相同。后续验收以 docs/INTEGRATION_STATUS.md 为准。

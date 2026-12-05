# M1-01 前端 UI 与报价导出

本目录包含招商工作台、智能匹配、房源管理、报价审批、报价管理，以及客户 PDF、依赖和测试。附带的 src/contracts.py 是用户提供的冻结契约的原样副本。合并到主仓库时保留主仓库的冻结文件。

## 本地运行

建议 Python 3.11 或 3.12。在合并后的仓库根目录使用 PowerShell。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-ui.txt
$env:M1_UI_SERVICE_FACTORY = "src.application.service:create_service"
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
.\.venv\Scripts\python.exe -m pytest -q tests/test_ui.py
```

将示例工厂地址换成集成方实际提供的无参数工厂。工厂返回实现冻结 ApplicationService 的会话服务。UI 自带 service_adapter.py，将输入转换为冻结的命令模型，并将强类型结果转换成页面所需字段。PDF 默认嵌入 Windows 宋体。其他系统请将 M1_UI_PDF_FONT 指向允许嵌入的中文 TrueType 字体。

## 服务联调接口

冻结契约覆盖主要写操作。下列查询、身份和配置能力需要由 Application Service 实现。现有冻结契约无需修改。

| 增量接口 | 用途及返回值 |
| --- | --- |
| get_workflow(inquiry_id) | 读取最新 WorkflowResult，包括持久化匹配状态、需求提取及解释 |
| get_property_editor(property_id) | 返回字典，property 和 pricing 为冻结模型，discount_rules 和 benefits 为可编辑 JSON |
| save_property_editor(command, *, expected_version, discount_rules, benefits) | 原子保存 PropertyUpsertCommand 和配置，检查预期版本，返回保存结果 |
| list_property_versions(property_id) | 列出房源版本快照 |
| current_operator() | 返回服务验证的当前操作者标识 |
| list_approvals(filters) | 返回列表，记录含 approval_id、status、can_decide 等字段，见 approvals.py |
| list_quotes(filters) | 依据 filters.view 返回调用者可见历史，记录至少含 quote_id |

房源折扣、权益作用域、审批权限、版本冲突与报价限制由服务决定。审批动作由服务再次校验权限。客户报价历史过滤与 CUSTOMER 视图的签发状态校验由服务执行。CustomerQuoteView 不包含状态或权益名称，PDF 输出权益编号与数量，内部备注、底价、权限和审批原因均不进入白名单。

冻结 CandidateRecord 没有独立的预算差额金额字段。UI 显示服务提供的 budget 维度证据，未提供时显示暂无数据。保留服务给出的原始预算、匹配层级和价格，UI 不重复实现报价规则。

## 验证范围

测试覆盖服务未配置提示、询盘分发、无权限审批及 PDF 白名单。当前环境未能安装 Streamlit 和 pytest。完整界面回归及真实业务链路需等服务实现到位。

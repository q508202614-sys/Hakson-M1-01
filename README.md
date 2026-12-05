# AI Leasing Agent

M1-01 OPC 创新黑客松园区招商工作台。官方 D01 为脱敏模拟数据。任务卡写有 12 套房源，当前工作簿实际包含 F01–F08 共 8 套。

## 本地运行

使用 Python 3.11 或更新版本。在项目根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
```

启动时会初始化 data/app.db 并按工作簿哈希幂等导入 D01。手动导入和生成报告：

```powershell
python -m src.data.importer data/source/official_D01.xlsx data/app.db --report data/D01_IMPORT_REPORT.json
```

## 模型与手动录入

在本机 .env 配置 LLM_API_KEY、LLM_BASE_URL、LLM_MODEL、LLM_TIMEOUT。Base URL 填到 API 版本路径，例如兼容接口的 /v1，Provider 会追加 /chat/completions。旧的 M1_AI_* 环境变量仍可使用。支持该扩展参数的模型可通过 LLM_ENABLE_THINKING=false 关闭推理模式。调用失败时工作台保留原始询盘，可手动确认需求并继续匹配。

## 操作流程

1. 在招商工作台输入询盘，或选择 D01 官方样本。
2. 查看结构化结果，补充人数、面积、月预算、租期等必要信息。
3. 在智能匹配查看全量候选，按次设置预算弹性。设施未录入时显示暂无数据。
4. 在报价管理选择方案和权益，检查是否需要人工审批。进入客户视图可下载获准报价 PDF。
5. 在房源管理新增、变更或停用房源，查看版本。旧匹配需要重新计算，历史报价保持原快照。

当前界面为单机工作台，人工审批操作以本地操作员身份记录。应用服务和 SQLite Repository 维护价格和审批状态。

## 测试

```powershell
$env:D01_WORKBOOK = (Resolve-Path data/source/official_D01.xlsx).Path
python -m compileall src
python -m pytest -q
```

项目规则见 docs/PROJECT_SPEC.md，接口见 src/contracts.py，进度见 docs/INTEGRATION_STATUS.md。


## Streamlit Community Cloud 公网演示

选择 GitHub 私有仓库中的部署分支，入口为 app.py，Python 版本选 3.12。首次部署需通过 Streamlit 授权访问该私有仓库。分享权限在 Streamlit 的 App settings 设置。

在部署设置的 Secrets 中配置以下顶层变量，密钥填入平台设置：

```toml
M1_DEMO_MODE = "true"
LLM_BASE_URL = "https://api.siliconflow.cn/v1"
LLM_MODEL = "Qwen/Qwen3.6-27B"
LLM_TIMEOUT = "40"
LLM_ENABLE_THINKING = "false"
LLM_API_KEY = ""
```

演示模式每个访客会话从官方脱敏工作簿初始化自己的临时 SQLite，报价、房源变更和审批仅在本会话有效。Community Cloud 本地文件不保证持久化。长期生产部署需持久磁盘和正式角色认证。

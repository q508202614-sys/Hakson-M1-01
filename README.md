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
4. 在报价管理选择方案和权益，检查是否需要人工审批。在报价审批中由人工确认。在客户视图点击「生成正式 PDF」后下载。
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

选择 GitHub 私有仓库中的部署分支，入口为 app.py，Python 版本选 3.12。packages.txt 声明 Debian 中文字体依赖；也可使用 M1_UI_PDF_FONT 指定与机器相符的中文 TrueType 字体。首次部署需通过 Streamlit 授权访问该私有仓库。分享权限在 Streamlit 的 App settings 设置。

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

## 规则中心与 CRM 匹配

在本地忽略提交的 .env 中设置 ADMIN_PASSWORD，招商规则页通过密码解锁后可编辑策略和预算范围。云端是否开放规则编辑由应用 Secrets 中的 ADMIN_PASSWORD 决定。发布保存文字与数值快照，恢复发布新版本；旧报价仍使用生成时的快照。

在客户管理选择「分析匹配」，预算档位使用当前规则，DeepSeek 解释候选和权益。选择方案会生成内部草稿，在报价管理确认后再执行审批判定。


### 统一业务入口
客户管理查看客户资料、询盘和历史AI推荐；点击历史匹配可查看当时房源、评分、排名和解释。招商工作台负责需求分析与推荐，选择房源后跳转报价管理。所有报价修改、审查、人工审批、客户预览和PDF均在报价管理完成。临时演示历史只存在于当前临时数据库，重置演示会清除，正式库历史继续持久保存。


### 客户匹配操作顺序
招商工作台分析并确认需求后，点击“进入客户匹配”。先点击“① 生成候选清单”（纯Python，可下载CSV），再点击“② AI分析推荐”。“③ 修改客户需求”保存后会刷新并使旧清单失效，需重新执行①②。选中房源只跳转报价管理，具体商务填写、审查、审批和PDF均在那里完成。


### 报价制作及历史查询
选择房源后进入“报价制作”：检查带入的客户、房源和测算数据，可补客户联系方式、改金额/租期/权益，填写实际确认的其他费用（空白为待确认）。点击AI核验或保存并核验，查看五类逐项报告，再提交人工确认。所有正式报价均由人工审批，AI不自动放行。主导航“报价历史查询”用于查表及下载已批准PDF，详细制作与人工审批有独立步骤。没有数据的费用不编造、不按0元计入，补贴单列不自动抵租。


### 客户反馈演示
报价制作与核验后，点击展示客户反馈界面。客户接受 → 最终人工审核；客户议价可填月租或折扣二选一，并按行申请权益。触及红线则先人工审批，再最终人工审核，不能跳步出单。暂不接受仅记录沟通状态，不生成正式报价。所有其他未确认费用显示演示暂无，工位补贴及租金仍按目录及官方规则计算。


### 比赛公网演示配置与数据重置
仓库.streamlit/demo.toml显式启用比赛Demo：在没有本地.env的部署环境，客户管理、房源管理、规则设置和演示重置的口令统一为123456，并显示演示提示；覆盖旧云端同名口令配置，但不改LLM/API Secrets。每个浏览器会话使用独立临时SQLite，避免复用服务器共享客户记录。本地存在.env时保持本地配置不变。该公开演示口令不用于生产，生产部署须将public_demo.enabled设为false并配置正式权限。
侧栏“演示重置｜清空客户记录”输入口令、勾选确认后点“清空演示数据”，会先备份、清除客户及关联AI/匹配/报价/审批/待查重数据，保留房源、规则和D01原始样本。清缓存不等于清客户数据库。

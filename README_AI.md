# M1-01 AI 需求理解与推荐解释

**模块归属　窗口 2 · AI 工程**

将 `src/ai/` 和 `tests/test_ai.py` 合并至项目根目录。运行时使用项目原有的冻结版 `src/contracts.py`。依赖 Python 3.11 及以上和 Pydantic 2.x，HTTP 客户端与测试使用标准库。

```powershell
python -m pip install "pydantic>=2,<3"
python -m unittest discover -s tests -p test_ai.py -v
```

将 API Key 通过运行环境或密钥管理工具注入 `M1_AI_API_KEY`，并将 `M1_AI_MODEL` 设置为服务端支持 JSON Object 模式的模型名。

| 环境变量 | 含义 | 默认值 |
|---|---|---|
| `M1_AI_API_KEY` | API 密钥 | 必填 |
| `M1_AI_MODEL` | 模型名称 | 必填 |
| `M1_AI_BASE_URL` | 兼容 Chat Completions 的服务根地址（含版本前缀） | `https://api.openai.com/v1` |
| `M1_AI_TIMEOUT` | 单次请求的套接字超时（秒） | 20 |
| `M1_AI_MAX_ATTEMPTS` | 最大尝试次数（含首次，1–5） | 3 |

```python
from src.ai.llm_client import OpenAICompatibleProvider
from src.ai.extractor import LLMInquiryExtractor
from src.ai.explainer import LLMRecommendationExplainer

provider = OpenAICompatibleProvider.from_env()
extractor = LLMInquiryExtractor(provider)
explainer = LLMRecommendationExplainer(provider)

# 脱敏模拟数据
result = extractor.extract(
    "我们是软件公司，25个人，需要约200平方米的独立办公空间，每个月预算2万元，最好租两年。",
    "L01",
)
# result 是 RequirementExtractionResult，可读取 profile、status 和 clarifying_questions。
# Application Service 保存原始询盘。业务引擎随后生成 candidates。
# explanation = explainer.explain(result.profile, candidates)
```

- `LLMInquiryExtractor.extract(raw_text, inquiry_id) -> RequirementExtractionResult`。使用公共 `RequirementProfile` 校验，证据必须逐字出现在原文中，置信度记录在 `field_evidence`。未知标量字段按契约为空，列表字段为空列表，币种使用契约默认值。面积、预算和租期的数字与证据交叉校验，以常见中文单位为主。无法支撑的数字留空并按需追问。缺面积在 `missing_fields` 中以 `area_sqm` 标记。
- `LLMRecommendationExplainer.explain(requirements, candidates) -> RecommendationExplanation`。模型选取证据维度，Python 按候选层级、已计算的逐项状态及面积和工位事实生成文案。相较其他候选的优势只在同一维度确有明确差异时呈现。内部价格、折扣和审批信息在解释数据入口即被排除。未知属性保留待核实提示。
- 可注入任何符合冻结版 `LLMProvider.generate_structured` 协议的实现。适配器对超时、网络错误、限流、服务端失败和格式错误做有限重试。提取失败返回 `FAILED`，错误消息以公共错误码开头。解释失败抛出 `ServiceError`，应用可以继续展示业务引擎的结构化结果。测试使用注入的模型响应与模拟 HTTP，覆盖正常提取、证据拒绝、缺项、政策意图、硬条件失败及超时重试。

"""Choose and render recommendation evidence without model-authored facts."""

# M1-01 · 窗口 2 · AI 工程

import json

from ..contracts import (
    CandidateExplanation, CandidateRecord, CandidateTier, ContractModel, ErrorCode, FitStatus,
    LLMProvider, RecommendationExplanation, RequirementProfile, ServiceError,
)

_LABELS = {
    "area": "面积", "area_sqm": "面积", "面积": "面积",
    "capacity": "容量", "workstations": "工位", "headcount": "容量", "工位": "工位",
    "space_type": "空间类型", "空间类型": "空间类型",
    "industry": "产业适配", "产业": "产业适配",
    "budget": "预算", "预算": "预算", "lease": "租期", "lease_term": "租期", "租期": "租期",
    "features": "配套", "配套": "配套",
}
_TIERS = {
    CandidateTier.WITHIN_BUDGET: "业务引擎标记为预算内候选。",
    CandidateTier.BUDGET_UPGRADE: "业务引擎标记为预算弹性内的升级候选。",
    CandidateTier.TRADEOFF: "该候选存在取舍。",
    CandidateTier.OUT_OF_BUDGET: "该候选超出预算筛选上限。",
    CandidateTier.NOT_FEASIBLE: "该房源未满足硬性条件，当前不建议推荐。",
}
_PUBLIC_UNKNOWN_LABELS = {
    "parking": "停车位", "停车": "停车位", "停车位": "停车位",
    "transit": "交通距离", "交通": "交通距离", "交通距离": "交通距离",
    "amenities": "周边配套", "周边配套": "周边配套", "周边设施": "周边配套",
    "meeting_rooms": "会议室", "会议室": "会议室",
    "装修": "装修状况", "装修状况": "装修状况", "可租日期": "可租日期",
}


class _EvidenceFocus(ContractModel):
    candidate_index: int
    focus_dimensions: list[int]


class _ExplanationDraft(ContractModel):
    candidates: list[_EvidenceFocus]


class LLMRecommendationExplainer:
    def __init__(self, provider: LLMProvider):
        self._provider = provider

    def explain(self, requirements: RequirementProfile,
                candidates: list[CandidateRecord]) -> RecommendationExplanation:
        if not candidates:
            return RecommendationExplanation(overall_summary="业务引擎未返回候选房源。")
        # Keep internal amounts, approval fields, IDs and arbitrary source prose out of the model context.
        evidence = []
        for index, candidate in enumerate(candidates):
            evidence.append({
                "candidate_index": index,
                "tier": candidate.tier.value,
                "area_sqm": str(candidate.property.area_sqm),
                "workstations": candidate.property.workstations,
                "dimensions": [
                    {"index": position, "label": _LABELS.get(item.dimension, "其他条件"),
                     "status": item.status.value}
                    for position, item in enumerate(candidate.fit_dimensions)
                ],
            })
        draft = self._provider.generate_structured(
            system_prompt="根据业务引擎证据为每套候选选出最多三个最值得介绍的维度。"
            "针对本次需求比较各方案，优先选择有差异的维度。每个候选恰好返回一次，"
            "仅返回候选索引和对应的维度索引。",
            user_text=json.dumps({"intent": requirements.intent.value, "candidates": evidence},
                                 ensure_ascii=False),
            schema=_ExplanationDraft,
        )
        try:
            selections = _ExplanationDraft.model_validate(draft.model_dump()).candidates
        except ValueError:
            raise ServiceError(ErrorCode.AI_OUTPUT_INVALID, "候选解释格式无效。", recoverable=True) from None
        indices = [selection.candidate_index for selection in selections]
        if sorted(indices) != list(range(len(candidates))):
            raise ServiceError(ErrorCode.AI_OUTPUT_INVALID, "候选解释索引不完整或重复。", recoverable=True)
        focus = {selection.candidate_index: selection.focus_dimensions for selection in selections}
        explanations = []
        for index, candidate in enumerate(candidates):
            positions = focus[index]
            dimensions = candidate.fit_dimensions
            if len(positions) > 3 or len(set(positions)) != len(positions) or any(
                position < 0 or position >= len(dimensions) for position in positions
            ):
                raise ServiceError(ErrorCode.AI_OUTPUT_INVALID, "候选解释引用了无效维度。", recoverable=True)
            ordered = positions + [position for position in range(len(dimensions)) if position not in positions]
            advantages, tradeoffs, unknowns = [], [], []
            for position in ordered:
                item = dimensions[position]
                label = _LABELS.get(item.dimension, "其他条件")
                if item.status == FitStatus.PASS:
                    comparison = any(
                        other.dimension == item.dimension and other.status in {FitStatus.FAIL, FitStatus.PARTIAL}
                        for other_index, other_candidate in enumerate(candidates) if other_index != index
                        for other in other_candidate.fit_dimensions
                    )
                    qualifier = "，部分其他候选在此项存在差距" if comparison else ""
                    inferred = "（按业务引擎估算）" if item.inferred else ""
                    advantages.append(f"{label}满足本次需求{inferred}{qualifier}。")
                elif item.status in {FitStatus.PARTIAL, FitStatus.FAIL}:
                    state = "部分满足" if item.status == FitStatus.PARTIAL else "未满足"
                    tradeoffs.append(f"{label}{state}。")
                else:
                    unknowns.append(f"请进一步核实{label}。")
            if candidate.blocking_reasons:
                tradeoffs.append("存在业务引擎标记的阻断条件，需先核实。")
            for attribute in candidate.unknown_attributes:
                label = _PUBLIC_UNKNOWN_LABELS.get(attribute, "候选记录中标记为未知的其他房源属性")
                unknowns.append(f"请向园区核实{label}。")
            space = f"该房源面积 {candidate.property.area_sqm} 平方米，规划 {candidate.property.workstations} 个工位。"
            talking_points = [space]
            if candidate.tier == CandidateTier.NOT_FEASIBLE or candidate.blocking_reasons:
                talking_points.append("请先说明限制条件，再确认客户是否愿意调整需求。")
            else:
                talking_points.append("可向接受上述面积、工位规模及已列取舍的团队介绍。")
            explanations.append(CandidateExplanation(
                candidate_id=candidate.candidate_id, summary=_TIERS[candidate.tier] + space,
                advantages=list(dict.fromkeys(advantages)), tradeoffs=list(dict.fromkeys(tradeoffs)),
                unknowns=list(dict.fromkeys(unknowns)), sales_talking_points=talking_points,
            ))
        return RecommendationExplanation(
            overall_summary=f"已根据业务引擎的逐项结果解释 {len(explanations)} 套候选。",
            candidates=explanations,
        )

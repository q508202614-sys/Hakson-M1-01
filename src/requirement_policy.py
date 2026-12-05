"""Normalize supported requirement semantics and keep quote gates deterministic."""
import re

from . import contracts as c

CORE_QUESTIONS = {
    "area": "客户需要多大面积？约数、范围或上下限都可以。",
    "headcount": "预计有多少人入驻？",
    "budget_monthly": "可接受的月租预算或月租上限是多少？",
    "lease_months": "预计租多久？有最低租期也可以。",
}
POLICY_INTENTS = {c.InquiryIntent.POLICY_ONLY, c.InquiryIntent.POLICY_QUESTION}
_AMOUNT = r"[\d０-９零〇一二两三四五六七八九十百千万.．]+"
_TERM = _AMOUNT + r"\s*(?:年|个?月)"
_MIN_TERM = re.compile(r"(?:至少|最少|最短|不短于|不低于)\s*(?:租|签)?\s*" + _TERM
                       + "|" + _TERM + r"\s*(?:及以上|以上|起)")
_MAX_TERM = re.compile(r"(?:最多|最长|不超过)\s*(?:租|签)?\s*" + _TERM
                       + "|" + _TERM + r"\s*(?:以内|以下)")
_APPROX_TERM = re.compile(r"(?:大约|大概|约|预计|最好)\s*(?:租|签)?\s*" + _TERM
                          + "|" + _TERM + r"\s*左右")
_COMMERCIAL = re.compile(r"楼层|整层|半层|大平层|物业费|管理费|空调|能耗费")
_BINDING = re.compile(r"必须|务必|不得|只接受|不可|硬性")
_APPROX = re.compile(r"约|左右|大概|上下")
_CAP = re.compile(r"上限|以内|以下|不超过|最多|不高于|封顶")


def missing_core(profile):
    if profile is None:
        return list(CORE_QUESTIONS)
    if profile.intent in POLICY_INTENTS:
        return []
    return [key for key in CORE_QUESTIONS if (
        all(getattr(profile, field) is None for field in ("area_target_sqm", "area_min_sqm", "area_max_sqm"))
        if key == "area" else getattr(profile, key) is None
    )]



def recommendation_blockers(profile):
    """Area, people and budget must be known; a missing lease alone can be estimated."""
    return [field for field in missing_core(profile) if field != "lease_months"]


def normalize(profile, raw_text=""):
    if profile.intent in POLICY_INTENTS:
        profile.intent = c.InquiryIntent.POLICY_ONLY
        profile.missing_fields = []
        return profile
    evidence = {item.field_name: item.quoted_text for item in profile.field_evidence}
    clauses = re.split(r"[，,。；;！!？?\n]", raw_text)

    def context(field):
        quote = evidence.get(field, "")
        return (" ".join(clause for clause in clauses if quote and quote in clause) or quote)

    term = context("lease_months")
    if term and not profile.lease_term_confirmed:
        if _MIN_TERM.search(term):
            profile.lease_term_kind = c.LeaseTermKind.MINIMUM
        elif _MAX_TERM.search(term):
            profile.lease_term_kind = c.LeaseTermKind.MAXIMUM
        elif _APPROX_TERM.search(term):
            profile.lease_term_kind = c.LeaseTermKind.APPROXIMATE
    budget = context("budget_monthly")
    if budget:
        if _CAP.search(budget):
            profile.budget_kind = c.BudgetKind.UPPER_LIMIT
        elif _APPROX.search(budget):
            profile.budget_kind = c.BudgetKind.APPROXIMATE
    if _APPROX.search(context("area_target_sqm")):
        profile.area_is_approximate = True

    hard, commercial = [], list(profile.commercial_details)
    required_commercial = list(profile.required_commercial_details)
    for feature in profile.must_have_features:
        if _COMMERCIAL.search(feature):
            commercial.append(feature)
            if any(_BINDING.search(clause) and _COMMERCIAL.search(clause)
                   and (feature in clause or clause in evidence.get("must_have_features", "")) for clause in clauses):
                required_commercial.append(feature)
        else:
            hard.append(feature)
    mentioned = [clause.strip() for clause in clauses if _COMMERCIAL.search(clause) and clause.strip()]
    commercial.extend(clause for clause in mentioned if not any(feature in clause for feature in commercial))
    required_commercial.extend(clause for clause in mentioned if _BINDING.search(clause)
                               and not any(feature in clause for feature in required_commercial))
    profile.must_have_features = hard
    profile.commercial_details = list(dict.fromkeys(commercial))
    profile.required_commercial_details = list(dict.fromkeys(required_commercial))
    profile.missing_fields = ["area_sqm" if key == "area" else key for key in missing_core(profile)]
    return profile


def quote_blockers(profile):
    if profile is None or profile.intent != c.InquiryIntent.LEASING:
        return ["尚未确认租赁需求"]
    missing = missing_core(profile)
    if missing:
        return ["缺少核心租赁条件"]
    blockers = []
    if profile.lease_term_kind != c.LeaseTermKind.EXACT and not profile.lease_term_confirmed:
        blockers.append("签约月数尚未确认")
    if profile.required_commercial_details and not profile.commercial_confirmed:
        blockers.append("明确的商务硬条件尚未核实")
    return blockers


def next_question(profile):
    if profile is None or profile.intent in POLICY_INTENTS:
        return None
    missing = missing_core(profile)
    if missing:
        return CORE_QUESTIONS[missing[0]]
    if profile.lease_term_kind != c.LeaseTermKind.EXACT and not profile.lease_term_confirmed:
        return "正式报价前，请确认最终签约月数。"
    if profile.required_commercial_details and not profile.commercial_confirmed:
        return f"正式报价前，请核实这项房源或商务要求：{profile.required_commercial_details[0]}。"
    return None


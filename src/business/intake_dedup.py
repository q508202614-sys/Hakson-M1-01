"""Broad database recall; identity decisions always belong to a human."""
import re
import unicodedata
from difflib import SequenceMatcher


def normalized(value):
    return re.sub(r"[\W_]+","",unicodedata.normalize("NFKC",str(value or "")).casefold())


def recall(incoming,rows,limit=20):
    candidates={}
    profile=incoming.get("requirement") or {}
    for row in rows:
        other=row["requirement"] or {};signals=[];score=0
        raw1,raw2=normalized(incoming["raw_text"]),normalized(row["raw_text"])
        if raw1 and raw1==raw2:signals.append("客户原文一致");score+=20
        elif SequenceMatcher(None,raw1,raw2).ratio()>=.6:signals.append("客户原文表达相似");score+=4
        for field in ("company_name","phone","email","whatsapp"):
            value=normalized(incoming["customer"].get(field));old=normalized(row["customer"].get(field))
            if value and value==old:signals.append(field+"一致");score+=10
        matches=0
        for key in ("headcount","area_target_sqm","budget_monthly","lease_months"):
            a,b=profile.get(key),other.get(key)
            if a is not None and b is not None and abs(float(a)-float(b))<=max(abs(float(a)),abs(float(b)))*.25:
                matches+=1;signals.append(key+"接近")
        if matches>=2:score+=matches
        if score:
            item={**row,"recall_signals":signals,"recall_score":score}
            previous=candidates.get(row["customer_id"])
            if previous is None or score>previous["recall_score"]:candidates[row["customer_id"]]=item
    return sorted(candidates.values(),key=lambda r:r["recall_score"],reverse=True)[:limit]

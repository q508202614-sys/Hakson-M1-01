"""Customer-safe, deterministic quote lines from immutable business snapshots."""
from decimal import Decimal


def public_calculation_lines(quote, *, validate_public=False):
    if validate_public:
        import re
        from .. import contracts as c
        texts=[*quote.snapshot.custom_benefits,*[item.name+" "+(item.remarks or "") for item in quote.snapshot.additional_costs]]
        if any(re.search(r"底价|参考月租区间|租金下限|租金上限|授权范围|审批红线|内部备注|成本底线",text) for text in texts):
            raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED,"对外费用或权益说明含内部信息，请修订后重新审批。")
    price=quote.pricing
    lines=[("基准月租",f"{price.base_rent_monthly} 元/月"),
           ("租期折扣",f"{price.lease_discount_rate*100}%" if price.lease_discount_rate is not None else "待确认"),
           ("标准月租计算",f"{price.base_rent_monthly} × {price.lease_discount_rate} = {price.standard_monthly_rent} 元/月"),
           ("商务调整额",f"{price.adjustment_amount_monthly} 元/月"),
           ("最终月租",f"{price.proposed_monthly_rent} 元/月"),
           ("最终年租",f"{price.annual_rent:.2f} 元/年（最终月租 × 12）" if price.annual_rent is not None else "待确认"),
           ("最终有效折扣",f"{price.effective_discount_rate*100:.2f}%（最终月租÷基准月租）" if price.effective_discount_rate is not None else "待确认"),
           ("费用范围","以上仅为租金测算，扶持权益单列，不自动抵扣租金。")]
    if quote.snapshot.pricing_rules_snapshot.get("quote_confirm_before_audit"):
        lines=[("官方租期优惠" if name=="租期折扣" else "本次报价折扣" if name=="最终有效折扣" else name,value) for name,value in lines]
    for item in quote.snapshot.benefits_snapshot:
        selection=item.get("selection",{})
        quantity=selection.get("quantity")
        text=item.get("name") or item.get("benefit_id","")
        unit=item.get("unit") or "按目录约定"
        if item.get("unit_value") is not None and quantity is not None:
            quantity_unit=unit.split("/")[1] if unit.startswith("元/") and "/" in unit else "份"
            value_unit="元/月" if unit.endswith("/月") else "元"
            text+=f"：{quantity}{quantity_unit} × {item['unit_value']}{unit} = {item['computed_value']}{value_unit}；未抵扣租金"
        else:
            if quantity is not None:
                text+=f"：{quantity}{unit}"
            text+="；演示暂无货币金额" if quote.snapshot.demo_other_costs_unavailable else "；未折算现金价值"
        lines.append(("扶持权益明细",text))
    for text in quote.snapshot.custom_benefits:
        lines.append(("约定权益" if quote.status.value in {"APPROVED","ISSUED"} else "申请权益（待审核）",text))
    if quote.snapshot.demo_other_costs_zero:
        lines.append(("演示说明","以下费用仅作为演示按0元列示，不代表实际收费或免收承诺。"))
        for label in ("物业费","空调费","水电及其他能耗费","押金","税费口径"):
            lines.append((label,"0 元（仅作为演示）"))
        return lines
    if quote.snapshot.demo_other_costs_unavailable:
        for label in ("物业费","空调费","水电及其他能耗费","押金","税费口径"):
            lines.append((label,"演示暂无"))
        return lines
    provided={cost.name for cost in quote.snapshot.additional_costs}
    for cost in quote.snapshot.additional_costs:
        period="元/月" if cost.period=="MONTHLY" else "元（一次性）"
        text=f"{cost.amount} {period}" if cost.amount is not None else "待确认金额，未计入合计"
        if cost.remarks:
            text+="；"+cost.remarks
        lines.append((cost.name,text))
    known_monthly=[cost.amount for cost in quote.snapshot.additional_costs if cost.period=="MONTHLY" and cost.amount is not None]
    known_once=[cost.amount for cost in quote.snapshot.additional_costs if cost.period=="ONE_TIME" and cost.amount is not None]
    if known_monthly and price.proposed_monthly_rent is not None:
        lines.append(("已确认月度应付合计",f"{price.proposed_monthly_rent + sum(known_monthly,Decimal(0))} 元/月（不含待确认项，权益未抵扣）"))
    if known_once:
        lines.append(("已确认一次性费用合计",f"{sum(known_once,Decimal(0))} 元（不含待确认项）"))
    for label in ("物业费","空调费","水电及其他能耗费","押金","税费口径"):
        if label not in provided:
            lines.append((label,"暂无已确认金额，未计入上述租金；需另行确认。"))
    return lines


def quote_package(quote):
    customer=quote.snapshot.customer or {}
    req=quote.snapshot.requirement_snapshot
    prop=quote.snapshot.property_snapshot
    facts={"customer.raw_requirement":quote.snapshot.raw_requirement,
           "customer.area_max_sqm":req.get("area_max_sqm"),"customer.space_types":req.get("space_types"),
           "customer.must_have_features":req.get("must_have_features"),"customer.preferred_features":req.get("preferred_features"),
           "customer.industry":req.get("industry"),"customer.headcount":req.get("headcount"),
           "customer.area_target_sqm":req.get("area_target_sqm"),"customer.area_min_sqm":req.get("area_min_sqm"),
           "customer.budget_monthly":req.get("budget_monthly"),"customer.lease_months":req.get("lease_months"),
           "property.code":prop.get("property_code"),"property.area_sqm":prop.get("area_sqm"),
           "property.workstations":prop.get("workstations"),"property.space_type":prop.get("space_type"),
           "rent.base_monthly":str(quote.pricing.base_rent_monthly),
           "rent.lease_discount":str(quote.pricing.lease_discount_rate),
           "rent.effective_discount_rate":str(quote.pricing.effective_discount_rate),
           "rent.standard_monthly":str(quote.pricing.standard_monthly_rent),
           "rent.adjustment_amount":str(quote.pricing.adjustment_amount_monthly),
           "customer.requested_discount":quote.snapshot.pricing_snapshot.get("requested_effective_discount_rate"),
           "customer.adjustment_reason":quote.snapshot.pricing_snapshot.get("adjustment_reason"),
           "customer.requested_monthly_rent":quote.snapshot.pricing_snapshot.get("requested_monthly_rent"),
           "fees.demo_unavailable":quote.snapshot.demo_other_costs_unavailable and not quote.snapshot.demo_other_costs_zero,
           "rent.final_monthly":str(quote.pricing.proposed_monthly_rent),
           "rent.annual":str(quote.pricing.annual_rent),"rent.contract_total":str(quote.pricing.total_contract_rent),
           "lease.months":quote.pricing.lease_months,
           "benefits.selected":[item.model_dump(mode="json") for item in quote.selected_benefits],
           "benefits.catalog_snapshots":quote.snapshot.benefits_snapshot,
           "benefits.custom":quote.snapshot.custom_benefits,
           "fees.confirmed":[cost.model_dump(mode="json") for cost in quote.snapshot.additional_costs if cost.amount is not None],
           "fees.pending":[cost.name for cost in quote.snapshot.additional_costs if cost.amount is None] +
               [name for name in ("物业费","空调费","水电及其他能耗费","押金","税费口径") if name not in {cost.name for cost in quote.snapshot.additional_costs}]}
    if quote.snapshot.demo_other_costs_zero:
        facts["fees.demo_zero"]=True
        facts["fees.pending"]=[]
        facts["fees.confirmed"]=[cost.model_dump(mode="json") for cost in quote.snapshot.additional_costs]
        facts["fees.demo_notice"]="所有其他费用仅演示按0元列示，不代表实际收费或免收承诺，无需因演示0元要求补填。"
    area_request = "；".join(f"{label}{req[key]}㎡" for key,label in (("area_target_sqm","目标"),("area_min_sqm","下限"),("area_max_sqm","上限")) if req.get(key) is not None) or "待确认"
    rows=[("公司名称",customer.get("company_name") or "待填写"),
          ("联系人",customer.get("contact_name") or "待填写"),
          ("联系电话",customer.get("phone") or "待填写"),
          ("行业",req.get("industry") or "待确认"),("客户人数",str(req.get("headcount") or "待确认")),
          ("客户月租预算",str(req.get("budget_monthly") or "待确认")),
          ("客户面积需求",area_request),("客户房型要求","、".join(req.get("space_types") or [])),
          ("房源",str(prop.get("property_code"))),("位置",str(prop.get("building_location"))),
          ("面积",f"{prop.get('area_sqm')} ㎡"),("规划工位",str(prop.get("workstations"))),
          ("租期",f"{quote.pricing.lease_months} 个月"),
          *public_calculation_lines(quote),
          ("年度租金（仅租金）",str(quote.pricing.annual_rent)),("租期总租金（仅租金）",str(quote.pricing.total_contract_rent or "待确认")),
          ("报价有效期",str(quote.snapshot.valid_until))]
    return {"quote_id":quote.quote_id,"status":quote.status.value,"rows":rows,"facts":facts,
            "customer":customer,"requirement":req,"can_download":quote.status.value in {"APPROVED","ISSUED"}}

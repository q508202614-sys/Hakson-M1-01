"""Translate UI fields to the frozen ApplicationService protocol."""

from uuid import uuid4

from src import contracts as c


def dump(model):
    return model.model_dump(mode="json")


class ServiceAdapter:
    def __init__(self, service):
        self.service = service

    def __getattr__(self, name):
        return getattr(self.service, name)

    def process_inquiry(self, payload):
        result = self.service.process_inquiry(c.ProcessInquiryCommand(**payload))
        if result.inquiry is None:
            raise ValueError("；".join(result.errors or result.messages) or "询盘未保存")
        return {"inquiry_id": result.inquiry.inquiry_id}

    def get_workflow(self, inquiry_id):
        result = self.service.get_workflow(inquiry_id)
        extraction = result.extraction
        profile = extraction.profile if extraction else None
        run = result.match_run
        view = {
            "inquiry_id": inquiry_id, "status": result.status.value,
            "customer_id": result.inquiry.customer_id if result.inquiry else None,
            "duplicate_of": result.inquiry.duplicate_of_inquiry_id if result.inquiry else None,
            "raw_text": result.inquiry.raw_text if result.inquiry else None,
            "requirement": dump(profile) if profile else None,
            "customer_budget": str(profile.budget_monthly) if profile and profile.budget_monthly is not None else None,
            "clarification_questions": extraction.clarifying_questions if extraction else [],
            "messages": result.messages,
            "error": "；".join(result.errors) or (extraction.error_message if extraction else None),
        }
        view.update(self.service.get_recommendation_policy(inquiry_id))
        if run:
            explanations = {x.candidate_id: x for x in result.explanation.candidates} if result.explanation else {}
            candidates = [self.candidate(item, explanations.get(item.candidate_id)) for item in run.candidates]
            view["match_run"] = {
                "match_run_id": run.run_id, "status": run.status.value, "rule_version": run.rule_version,
                "budget_flex_amount": str(run.budget_flex_amount), "candidates": candidates,
                "recommendation_count": sum(
                    item.tier in {c.CandidateTier.WITHIN_BUDGET, c.CandidateTier.BUDGET_UPGRADE, c.CandidateTier.TRADEOFF}
                    for item in run.candidates
                ) if run.status == c.MatchRunStatus.CURRENT else None,
            }
            view["workstation_estimated"] = any(
                dim.inferred and dim.dimension in {"工位", "workstations", "required_workstations"}
                for item in run.candidates for dim in item.fit_dimensions
            )
        if run:
            analysis = self.service.get_advisor_result(run.run_id)
            view["advisor"] = analysis
            if analysis and analysis.get("decision"):
                decision = analysis["decision"]
                items = {item["candidate_id"]: item for item in view["match_run"]["candidates"]}
                ordered = []
                for advice in sorted(decision["recommendations"], key=lambda x: x["rank"]):
                    item = items[advice["candidate_id"]]
                    item.update(rank=advice["rank"], group=advice["section"], score=advice["score"],
                                advisor_reason=advice["reason"], advisor_detail=advice)
                    ordered.append(item)
                view["match_run"]["candidates"] = ordered
        return view

    def candidate(self, item, explanation):
        price = item.pricing_preview
        profile = item.pricing_profile
        dimensions = {dim.dimension: dim.status.value for dim in item.fit_dimensions if dim.dimension != "月租参考区间"}
        budget = next((dim.evidence for dim in item.fit_dimensions if dim.dimension in {"月租减客户预算", "budget"}), None)
        return {
            "candidate_id": item.candidate_id, "property_code": item.property.property_code,
            "area_sqm": item.property.area_sqm, "workstations": item.property.workstations,
            "building_location": item.property.building_location, "industries": item.property.recommended_industries,
            "tier": item.tier.value, "dimensions": dimensions, "group": item.recommendation_group,
            "base_rent": price.base_rent_monthly if price else None,
            "lease_discount_rate": price.lease_discount_rate if price else None,
            "standard_monthly": price.standard_monthly_rent if price else None,
            "lease_months": price.lease_months if price else None,
            "adjustment_scope": {
                "状态": profile.authority_status.value,
                "授权下限": profile.authorized_min_monthly,
                "授权上限": profile.authorized_max_monthly,
            },
            "budget_difference": budget, "advantages": [text for text in item.advantages if "月租参考区间" not in text],
            "limitations": [text for text in item.tradeoffs if "月租参考区间" not in text],
            "unknown_attributes": item.unknown_attributes, "blocking_reasons": item.blocking_reasons,
            "explanation": dump(explanation) if explanation else None,
            "approval_status": "预计需审批" if price and price.approval_triggers else None,
            "can_quote": item.can_create_quote,
            "assumed_lease_months":item.assumed_lease_months,
            "recall_round":item.recall_round,"recall_notes":item.recall_notes,
            "requires_human_approval": bool(price and price.approval_triggers),
            "key_account": bool(price and any(trigger.code == c.ApprovalTriggerCode.KEY_ACCOUNT for trigger in price.approval_triggers)),
        }

    def run_matching(self, payload):
        return self.service.run_matching(c.RunMatchingCommand(**payload))

    def list_properties(self, filters):
        status = None if filters.get("include_inactive") else c.PropertyStatus.ACTIVE
        records = self.service.list_properties(c.PropertyFilters(status=status))
        return [{**dump(record), "location": record.building_location} for record in records]

    def get_property_editor(self, property_id):
        record = self.service.get_property_editor(property_id)
        prop, price = record["property"], record["pricing"]
        editable = dump(prop)
        editable.update({"location": prop.building_location, "industry_focus": prop.recommended_industries,
                         "rent_min_monthly": str(price.rent_min_monthly), "rent_max_monthly": str(price.rent_max_monthly)})
        editable["pricing_version"] = price.version
        editable["pricing_currency"] = price.currency
        editable["pricing_base_override"] = price.base_rent_override
        editable["adjustment_authority"] = {
            key: value for key, value in dump(price).items()
            if key in {"authority_status", "authorized_min_monthly", "authorized_max_monthly",
                       "max_autonomous_discount_rate", "price_valid_until"}
        }
        editable["discount_rules"] = record.get("discount_rules")
        editable["benefits"] = record.get("benefits")
        return editable

    def upsert_property(self, payload):
        data = dict(payload)
        property_id = data["property_id"] or str(uuid4())
        prop_data = {key: value for key, value in data.items() if key in c.PropertyRecord.model_fields}
        prop_data.update(property_id=property_id, building_location=data["location"],
                         recommended_industries=data["industry_focus"] or [])
        if data["property_id"] is None:
            prop_data["source_label"] = "MANUAL"
        price_data = {"property_id": property_id, "rent_min_monthly": data["rent_min_monthly"],
                      "version": data.get("pricing_version", 1), "currency": data.get("pricing_currency", "CNY"),
                      "base_rent_override": data.get("pricing_base_override"),
                      "rent_max_monthly": data["rent_max_monthly"], **(data["adjustment_authority"] or {})}
        command = c.PropertyUpsertCommand(
            property=c.PropertyRecord(**prop_data), pricing=c.PropertyPricingProfile(**price_data),
            change_reason=data["reason"], operator=self.service.current_operator(),
        )
        return self.service.save_property_editor(
            command, expected_version=data["expected_version"],
            discount_rules=None if data["discount_rules"] is None else [
                c.LeaseDiscountRule.model_validate(row) for row in data["discount_rules"]
            ], benefits=data["benefits"],
        )

    def create_quote(self, payload):
        command = c.CreateQuoteCommand(
            inquiry_id=payload["inquiry_id"], candidate_id=payload["candidate_id"],
            lease_months=payload["lease_months"], proposed_monthly_rent=payload["proposed_monthly"],
            adjustment_reason=payload["adjustment_reason"],
            special_terms=payload.get("special_terms", []),
            selected_benefits=[c.SelectedBenefit(benefit_id=item) for item in payload.get("benefit_ids", [])],
        )
        record = self.service.create_quote(command)
        return dump(record)

    def decide_approval(self, payload):
        return self.service.decide_approval(c.ApprovalDecisionCommand(
            approval_id=payload["approval_id"], approved=payload["decision"] == "APPROVED",
            decision_by=self.service.current_operator(), comment=payload["comment"],
        ))

    def save_quote_proposal(self,quote_id,payload):
        return self.service.save_quote_proposal(c.QuoteCustomerResponse(quote_id=quote_id,decision="NEGOTIATE",**payload))

    def respond_to_quote(self,quote_id,payload):
        return self.service.respond_to_quote(c.QuoteCustomerResponse(quote_id=quote_id,**payload))

    def revise_quote(self, quote_id, payload):
        return dump(self.service.revise_quote(quote_id, c.QuoteDraftTerms.model_validate(payload)))

    def get_quote(self, quote_id, view):
        result = self.service.get_quote(quote_id, c.QuoteViewType(view))
        if view == "CUSTOMER":
            return result
        return {**dump(result), "can_submit_for_approval": result.status in {
            c.QuoteStatus.PENDING_APPROVAL,
        }}

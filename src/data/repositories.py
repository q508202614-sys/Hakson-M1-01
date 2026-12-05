"""SQLite implementations of the frozen repository protocols."""
import hashlib
import json
import unicodedata
from decimal import Decimal


from contextlib import closing, nullcontext
from datetime import datetime, timezone

from ..contracts import (
    ApprovalRecord, ApprovalRepository, BenefitCatalogItem, CustomerRecord, CustomerRepository,
    InquiryRecord, InquiryRepository, MatchRepository, MatchRun, MatchRunStatus,
    PricingRuleSet, PropertyFilters, PropertyPricingProfile, PropertyRecord, PropertyRepository,
    QuoteRecord, QuoteRepository, RequirementProfile, utc_now,
)
from .database import _connect, _write


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _audit(db, action, entity, actor, reason, before, after):
    db.execute(
        """INSERT INTO audit_logs
        (action,entity_id,actor,reason,before_value,after_value) VALUES (?,?,?,?,?,?)""",
        (action, entity, actor, reason, _json(before), _json(after)),
    )


def _save_customer(db, customer_id, name, identity, details):
    """Use a verified identity supplied by the caller. Unknown identities stay null."""
    key = unicodedata.normalize("NFKC", identity).strip().casefold() or None if identity else None
    duplicate = db.execute(
        "SELECT id FROM customers WHERE identity_key=? AND id<>?", (key, customer_id)
    ).fetchone()
    if duplicate:
        return duplicate["id"]
    db.execute(
        """INSERT INTO customers VALUES (?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET name=excluded.name,
        identity_key=excluded.identity_key, details=excluded.details""",
        (customer_id, name, key, _json(details)),
    )
    return customer_id


def _add_inquiry(db, inquiry_id, source, raw, *, customer_id=None, batch=None, row=None, created_at=None, customer_only=False):
    normalized = " ".join(unicodedata.normalize("NFKC", raw).casefold().split())
    if not normalized:
        raise ValueError("Inquiry text is empty")
    digest = hashlib.sha256(normalized.encode()).hexdigest()
    previous = db.execute(
        """SELECT id FROM inquiries WHERE text_hash=? AND duplicate_of IS NULL
        AND (customer_id IS ? OR (?=0 AND (customer_id IS NULL OR ? IS NULL)))
        ORDER BY rowid LIMIT 1""", (digest, customer_id, int(customer_only), customer_id)
    ).fetchone()
    db.execute(
        """INSERT INTO inquiries VALUES (?,?,?,?,?,?,?,?,?)""",
        (inquiry_id, customer_id, source, raw, digest,
         "DUPLICATE" if previous else "RECEIVED", previous["id"] if previous else None, batch, row),
    )
    db.execute("INSERT INTO inquiry_metadata VALUES (?,?,?)",
               (inquiry_id, created_at or utc_now().isoformat(), source))
    return previous["id"] if previous else None


def _save_requirement(db, inquiry_id, payload, status):
    version = db.execute(
        "SELECT COALESCE(MAX(version),0)+1 FROM requirements WHERE inquiry_id=?", (inquiry_id,)
    ).fetchone()[0]
    db.execute("INSERT INTO requirements VALUES (?,?,?)", (inquiry_id, version, _json(payload)))
    db.execute("UPDATE inquiries SET status=? WHERE id=?", (status, inquiry_id))
    db.execute("UPDATE match_runs SET status='STALE' WHERE inquiry_id=? AND status='CURRENT'", (inquiry_id,))
    return version


def _save_property(db, code, *, attributes, pricing, actor, reason, expected_version,
                   batch=None, row=None, force=False):
    current = db.execute("SELECT * FROM properties WHERE code=?", (code,)).fetchone()
    if (current["version"] if current else 0) != expected_version:
        raise ValueError(f"Conflicting property version: {code}")
    prior = db.execute("SELECT * FROM property_pricing_profiles WHERE code=?", (code,)).fetchone()
    fields = ("location", "area", "desks", "space_type", "industry", "status", "amenities")
    rate_fields = ("rent_min_monthly", "rent_max_monthly", "base_rent_override",
                   "authority_status", "authority_details", "source", "effective_at")
    if attributes.keys() - set(fields) or pricing.keys() - set(rate_fields):
        raise ValueError("Unsupported property or pricing field")
    values = {field: current[field] if current else None for field in fields}
    values.update(attributes)
    if "amenities" in attributes and attributes["amenities"] is not None:
        values["amenities"] = _json(attributes["amenities"])
    rates = {field: prior[field] if prior else None for field in rate_fields}
    for key in ("rent_min_monthly", "rent_max_monthly", "base_rent_override"):
        if key in pricing and pricing[key] is not None:
            amount = Decimal(str(pricing[key]))
            if not amount.is_finite() or amount < 0:
                raise ValueError(f"Invalid amount: {key}")
            pricing = {**pricing, key: format(amount.normalize(), "f")}
    rates.update(pricing)
    if rates["rent_min_monthly"] is None or rates["rent_max_monthly"] is None:
        raise ValueError("Reference rent range is required")
    if Decimal(rates["rent_min_monthly"]) > Decimal(rates["rent_max_monthly"]):
        raise ValueError("Invalid reference rent range")
    if "authority_details" in pricing and pricing["authority_details"] is not None:
        rates["authority_details"] = _json(pricing["authority_details"])
    before = {"property": dict(current), "pricing": dict(prior)} if current else None
    price_changed = not prior or any(prior[key] != rates[key] for key in rate_fields)
    if current and not force and not price_changed and all(current[key] == values[key] for key in fields):
        return expected_version
    version = expected_version + 1
    if current:
        db.execute(
            """UPDATE properties SET location=?,area=?,desks=?,space_type=?,industry=?,
            status=?,amenities=?,version=? WHERE code=?""", (*values.values(), version, code)
        )
    else:
        db.execute("INSERT INTO properties VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (code, *values.values(), version, batch, row))
    if price_changed:
        db.execute(
            """INSERT INTO property_pricing_profiles VALUES (?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(code) DO UPDATE SET version=excluded.version,
            rent_min_monthly=excluded.rent_min_monthly,rent_max_monthly=excluded.rent_max_monthly,
            base_rent_override=excluded.base_rent_override,authority_status=excluded.authority_status,
            authority_details=excluded.authority_details,actor=excluded.actor,
            source=excluded.source,effective_at=excluded.effective_at""",
            (code, prior["version"] + 1 if prior else 1,
             *(rates[key] for key in rate_fields[:5]), actor, rates["source"], rates["effective_at"]),
        )
    after = {
        "property": dict(db.execute("SELECT * FROM properties WHERE code=?", (code,)).fetchone()),
        "pricing": dict(db.execute("SELECT * FROM property_pricing_profiles WHERE code=?", (code,)).fetchone()),
    }
    db.execute("INSERT INTO property_versions (code,version,snapshot,actor,reason) VALUES (?,?,?,?,?)",
               (code, version, _json(after), actor, reason))
    db.execute("UPDATE system_meta SET value=value+1 WHERE key='inventory_version'")
    db.execute("UPDATE match_runs SET status='STALE' WHERE status='CURRENT'")
    _audit(db, "SAVE_PROPERTY", code, actor, reason, before, after)
    return version




def _customer_identity(customer):
    parts = (customer.company_name, customer.contact_name, customer.contact_channel)
    if not all(value and value.strip() for value in parts):
        return None
    return _json([" ".join(unicodedata.normalize("NFKC", value).casefold().split()) for value in parts])


class SQLiteCustomerRepository(CustomerRepository):
    def __init__(self, database):
        self.database = database

    def create_or_get(self, customer: CustomerRecord) -> CustomerRecord:
        with _write(self.database) as db:
            existing = db.execute("SELECT details FROM customers WHERE id=?", (customer.customer_id,)).fetchone()
            if existing:
                return CustomerRecord.model_validate_json(existing["details"])
            identity = _customer_identity(customer)
            stored_id = _save_customer(db, customer.customer_id, customer.company_name,
                                       identity, customer.model_dump(mode="json"))
            row = db.execute("SELECT details FROM customers WHERE id=?", (stored_id,)).fetchone()
            return CustomerRecord.model_validate_json(row["details"])


_INQUIRY_SELECT = """SELECT i.*,COALESCE(m.created_at,(SELECT created_at FROM audit_logs WHERE action='IMPORT_D01' AND entity_id=i.batch_id LIMIT 1)) AS created_at,m.source_channel,m.id AS metadata_id
FROM inquiries AS i LEFT JOIN inquiry_metadata AS m ON i.id=m.id"""


def _inquiry_record(row):
    if row is None:
        return None
    return InquiryRecord(
        inquiry_id=row["id"], customer_id=row["customer_id"], raw_text=row["raw_text"],
        source_channel=row["source_channel"] if row["metadata_id"] else row["source"] or None,
        normalized_hash=row["text_hash"], status=row["status"],
        duplicate_of_inquiry_id=row["duplicate_of"],
        created_at=row["created_at"],
    )


class SQLiteInquiryRepository(InquiryRepository):
    def __init__(self, database):
        self.database = database

    def create(self, inquiry: InquiryRecord) -> InquiryRecord:
        with _write(self.database) as db:
            duplicate = inquiry.duplicate_of_inquiry_id
            if duplicate is None:
                previous = db.execute(
                    """SELECT id FROM inquiries WHERE text_hash=? AND duplicate_of IS NULL
                    AND (customer_id IS ? OR customer_id IS NULL OR ? IS NULL)
                    ORDER BY rowid LIMIT 1""",
                    (inquiry.normalized_hash, inquiry.customer_id, inquiry.customer_id),
                ).fetchone()
                duplicate = previous["id"] if previous else None
            payload = inquiry.model_dump()
            if duplicate:
                payload.update(status="DUPLICATE", duplicate_of_inquiry_id=duplicate)
            stored = InquiryRecord.model_validate(payload)
            db.execute("INSERT INTO inquiries VALUES (?,?,?,?,?,?,?,?,?)",
                       (stored.inquiry_id, stored.customer_id, stored.source_channel or "",
                        stored.raw_text, stored.normalized_hash, stored.status,
                        stored.duplicate_of_inquiry_id, None, None))
            db.execute("INSERT INTO inquiry_metadata VALUES (?,?,?)",
                       (stored.inquiry_id, stored.created_at.isoformat(), stored.source_channel))
            return stored

    def get(self, inquiry_id: str) -> InquiryRecord | None:
        with closing(_connect(self.database)) as db:
            return _inquiry_record(db.execute(_INQUIRY_SELECT + " WHERE i.id=?", (inquiry_id,)).fetchone())

    def find_by_hash(self, normalized_hash: str) -> InquiryRecord | None:
        with closing(_connect(self.database)) as db:
            return _inquiry_record(db.execute(
                _INQUIRY_SELECT + " WHERE i.text_hash=? AND i.duplicate_of IS NULL ORDER BY i.rowid LIMIT 1",
                (normalized_hash,),
            ).fetchone())


_PROPERTY_SELECT = """SELECT p.*,c.record,c.profile,c.property_id,
 (SELECT created_at FROM property_versions WHERE code=p.code AND version=1) AS first_change,
 (SELECT created_at FROM property_versions WHERE code=p.code AND version=p.version) AS last_change
 FROM properties AS p LEFT JOIN property_contracts AS c ON p.code=c.storage_code"""
_PROPERTY_KEY = " WHERE c.property_id=? OR (c.property_id IS NULL AND p.code=?)"


def _property_record(row):
    if row["record"]:
        return PropertyRecord.model_validate_json(row["record"])
    return PropertyRecord(
        property_id=row["code"], property_code=row["code"], building_location=row["location"],
        area_sqm=str(row["area"]), workstations=row["desks"], space_type=row["space_type"],
        recommended_industries=[part.strip() for part in row["industry"].split("/")] if row["industry"] else [],
        features=json.loads(row["amenities"]) if row["amenities"] else {}, version=row["version"],
        status="ACTIVE" if row["status"] == "AVAILABLE" else row["status"],
        created_at=datetime.fromisoformat(row["first_change"]).replace(tzinfo=timezone.utc),
        updated_at=datetime.fromisoformat(row["last_change"]).replace(tzinfo=timezone.utc),
    )


def _pricing_record(db, row):
    if row["profile"]:
        return PropertyPricingProfile.model_validate_json(row["profile"])
    rate = db.execute("SELECT * FROM property_pricing_profiles WHERE code=?", (row["code"],)).fetchone()
    return PropertyPricingProfile(
        property_id=row["code"], rent_min_monthly=rate["rent_min_monthly"], rent_max_monthly=rate["rent_max_monthly"],
        base_rent_override=rate["base_rent_override"], authority_status=rate["authority_status"],
        version=rate["version"],
    )


class SQLitePropertyRepository(PropertyRepository):
    def __init__(self, database):
        self.database = database

    def list(self, filters: PropertyFilters | None = None) -> list[PropertyRecord]:
        filters = filters or PropertyFilters()
        with closing(_connect(self.database)) as db:
            records = [_property_record(row) for row in db.execute(_PROPERTY_SELECT)]
        return sorted(
            (record for record in records
             if (filters.status is None or record.status == filters.status)
             and (filters.space_type is None or record.space_type == filters.space_type)
             and (filters.industry is None or filters.industry in record.recommended_industries)),
            key=lambda record: record.property_code,
        )

    def get(self, property_id: str) -> PropertyRecord | None:
        with closing(_connect(self.database)) as db:
            row = db.execute(_PROPERTY_SELECT + _PROPERTY_KEY, (property_id, property_id)).fetchone()
            return _property_record(row) if row else None

    def upsert(
        self, property: PropertyRecord, pricing: PropertyPricingProfile, change_reason: str
    ) -> PropertyRecord:
        return self._upsert(property, pricing, change_reason, "local_operator")

    def _upsert(self, property, pricing, reason, actor, *, expected_version=None):
        if pricing.property_id != property.property_id or not reason.strip():
            raise ValueError("Pricing must reference the property and a change reason is required")
        with _write(self.database) as db:
            key = property.property_id
            row = db.execute(_PROPERTY_SELECT + _PROPERTY_KEY, (key, key)).fetchone()
            if expected_version is not None and (row is None or row['version'] != expected_version):
                raise ValueError('房源已变化，请刷新后重试')
            existing = _property_record(row) if row else None
            if existing and (property.version != existing.version or
                             pricing.version != _pricing_record(db, row).version):
                raise ValueError("Conflicting property or pricing version")
            duplicate = db.execute(
                _PROPERTY_SELECT + " WHERE COALESCE(c.property_code,p.code)=?",
                (property.property_code,),
            ).fetchone()
            if duplicate is not None and (row is None or duplicate["code"] != row["code"]):
                raise ValueError("Property code already exists")
            data = property.model_dump(mode="json", exclude={"version", "created_at", "updated_at"})
            price_data = pricing.model_dump(mode="json", exclude={"version"})
            old_price = _pricing_record(db, row) if row else None
            price_changed = not old_price or price_data != old_price.model_dump(mode="json", exclude={"version"})
            if existing and not price_changed and data == existing.model_dump(
                mode="json", exclude={"version", "created_at", "updated_at"}
            ):
                return existing
            now = utc_now()
            pricing_changes = {}
            if price_changed:
                pricing_changes = {field: price_data[field] for field in
                                   ("rent_min_monthly", "rent_max_monthly", "base_rent_override", "authority_status")}
                pricing_changes.update(authority_details=price_data, source=property.source_label,
                                       effective_at=now.isoformat())
            storage_code = row["code"] if row else key
            version = _save_property(
                db, storage_code, attributes=dict(
                    location=property.building_location, area=float(property.area_sqm),
                    desks=property.workstations, space_type=property.space_type,
                    industry=" / ".join(property.recommended_industries),
                    status=property.status, amenities=property.features,
                ),
                pricing=pricing_changes, actor=actor, reason=reason,
                expected_version=existing.version if existing else 0, force=True,
            )
            saved = PropertyRecord.model_validate(dict(data, version=version, updated_at=now,
                                                       created_at=existing.created_at if existing else property.created_at))
            price_version = old_price.version + int(price_changed) if old_price else 1
            saved_price = PropertyPricingProfile.model_validate(dict(price_data, version=price_version))
            db.execute(
                """INSERT INTO property_contracts VALUES (?,?,?,?,?) ON CONFLICT(storage_code)
                DO UPDATE SET property_code=excluded.property_code,record=excluded.record,profile=excluded.profile""",
                (storage_code, key, property.property_code, saved.model_dump_json(), saved_price.model_dump_json()),
            )
            snapshot = {"property": saved.model_dump(mode="json"), "pricing": saved_price.model_dump(mode="json")}
            db.execute("UPDATE property_versions SET snapshot=? WHERE code=? AND version=?",
                       (_json(snapshot), storage_code, version))
            db.execute(
                """UPDATE audit_logs SET before_value=?,after_value=?
                WHERE id=(SELECT MAX(id) FROM audit_logs WHERE action='SAVE_PROPERTY' AND entity_id=?)""",
                (_json({"property": existing.model_dump(mode="json"), "pricing": old_price.model_dump(mode="json")}
                       if existing else None), _json(snapshot), storage_code),
            )
            return saved





class SQLiteMatchRepository(MatchRepository):
    def __init__(self, database):
        self.database = database

    def save(self, match_run: MatchRun) -> MatchRun:
        with _write(self.database) as db:
            inventory = db.execute("SELECT value FROM system_meta WHERE key='inventory_version'").fetchone()[0]
            requirement = db.execute("SELECT MAX(version) FROM requirements WHERE inquiry_id=?",
                                     (match_run.inquiry_id,)).fetchone()[0]
            status = match_run.status
            if status == MatchRunStatus.CURRENT and (inventory != match_run.inventory_version or
                                                     requirement != match_run.requirement_version):
                status = MatchRunStatus.STALE
            saved = match_run.model_copy(update={"status": status})
            db.execute("INSERT INTO match_runs VALUES (?,?,?,?,?,?)",
                       (saved.run_id, saved.inquiry_id, saved.requirement_version, saved.inventory_version,
                        str(saved.budget_flex_amount), saved.status))
            db.execute("INSERT INTO match_metadata VALUES (?,?)", (saved.run_id, saved.created_at.isoformat()))
            db.execute("INSERT INTO match_rule_versions VALUES (?,?)", (saved.run_id, saved.rule_version))
            for candidate in saved.candidates:
                key = candidate.property.property_id
                row = db.execute(_PROPERTY_SELECT + _PROPERTY_KEY, (key, key)).fetchone()
                if row is None:
                    raise ValueError(f"Unknown candidate property: {key}")
                if saved.status == MatchRunStatus.CURRENT and candidate.property.version != row["version"]:
                    raise ValueError(f"Current run references an outdated property: {key}")
                db.execute("INSERT INTO match_candidates VALUES (?,?,?,?)",
                           (saved.run_id, row["code"], candidate.property.version, candidate.model_dump_json()))
            return saved

    def mark_stale_for_property(self, property_id: str, new_inventory_version: int) -> int:
        with _write(self.database) as db:
            row = db.execute(_PROPERTY_SELECT + _PROPERTY_KEY, (property_id, property_id)).fetchone()
            if row is None:
                return 0
            # Inventory is global: even runs that lacked this property need to refresh.
            return db.execute(
                """UPDATE match_runs SET status='STALE'
                WHERE status='CURRENT' AND inventory_version < ?""",
                (new_inventory_version,),
            ).rowcount


_QUOTE_SELECT = """SELECT q.*,l.issued_at FROM quotes q LEFT JOIN quote_lifecycle l ON q.id=l.id WHERE q.id=?"""


def _quote_record(row):
    if row is None:
        return None
    return QuoteRecord.model_validate(dict(json.loads(row["snapshot"]), status=row["status"], issued_at=row["issued_at"]))


class SQLiteQuoteRepository(QuoteRepository):
    def __init__(self, database):
        self.database = database

    def save(self, quote: QuoteRecord, *, connection=None) -> QuoteRecord:
        with (nullcontext(connection) if connection is not None else _write(self.database)) as db:
            row = db.execute(_QUOTE_SELECT, (quote.quote_id,)).fetchone()
            immutable = quote.model_dump(mode="json", exclude={"status", "issued_at"})
            if row:
                saved_snapshot = _quote_record(row).model_dump(mode="json", exclude={"status", "issued_at"})
                if saved_snapshot != immutable:
                    raise ValueError("Quote snapshot and calculation are immutable")
                if row["issued_at"] is not None and quote.issued_at != _quote_record(row).issued_at:
                    raise ValueError("Quote issuance time is immutable once recorded")
                db.execute("UPDATE quotes SET status=? WHERE id=?", (quote.status, quote.quote_id))
            else:
                prop = db.execute(_PROPERTY_SELECT + _PROPERTY_KEY, (quote.property_id, quote.property_id)).fetchone()
                version = quote.snapshot.property_snapshot.get("version")
                if prop is None or type(version) is not int:
                    raise ValueError("Quote snapshot must reference a stored property revision")
                db.execute("INSERT INTO quotes VALUES (?,?,?,?,?,?,?)",
                           (quote.quote_id, quote.inquiry_id, prop["code"], version, None,
                            quote.status, _json(immutable)))
            db.execute(
                """INSERT INTO quote_lifecycle VALUES (?,?) ON CONFLICT(id)
                DO UPDATE SET issued_at=excluded.issued_at""",
                (quote.quote_id, quote.issued_at.isoformat() if quote.issued_at else None),
            )
            return quote

    def get(self, quote_id: str) -> QuoteRecord | None:
        with closing(_connect(self.database)) as db:
            return _quote_record(db.execute(_QUOTE_SELECT, (quote_id,)).fetchone())


class SQLiteApprovalRepository(ApprovalRepository):
    def __init__(self, database):
        self.database = database

    def save(self, approval: ApprovalRecord, *, connection=None) -> ApprovalRecord:
        with (nullcontext(connection) if connection is not None else _write(self.database)) as db:
            row = db.execute("SELECT quote_id,payload FROM approvals WHERE id=?", (approval.approval_id,)).fetchone()
            if row and row["quote_id"] != approval.quote_id:
                raise ValueError("An approval cannot be moved to a different quote")
            db.execute(
                """INSERT INTO approvals VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                status=excluded.status,payload=excluded.payload,decided_by=excluded.decided_by,comment=excluded.comment""",
                (approval.approval_id, approval.quote_id, approval.status, approval.model_dump_json(),
                 approval.decision_by, approval.comment),
            )
            _audit(db, "SAVE_APPROVAL", approval.approval_id, approval.decision_by or "local_operator",
                   approval.comment or str(approval.status), json.loads(row["payload"]) if row else None,
                   approval.model_dump(mode="json"))
            return approval

    def get(self, approval_id: str) -> ApprovalRecord | None:
        with closing(_connect(self.database)) as db:
            row = db.execute("SELECT payload FROM approvals WHERE id=?", (approval_id,)).fetchone()
            return ApprovalRecord.model_validate_json(row["payload"]) if row else None


# The frozen protocols have no methods for these operations. Keep them inside the data layer
# for the application composition root to bind without expanding the shared protocols.
def _update_customer(database, customer: CustomerRecord):
    with _write(database) as db:
        row = db.execute("SELECT details FROM customers WHERE id=?", (customer.customer_id,)).fetchone()
        if row is None:
            raise LookupError(customer.customer_id)
        old = CustomerRecord.model_validate_json(row["details"])
        saved = customer.model_copy(update={"created_at": old.created_at, "updated_at": utc_now()})
        identity = _customer_identity(saved)
        result = _save_customer(db, saved.customer_id, saved.company_name, identity, saved.model_dump(mode="json"))
        if result != saved.customer_id:
            raise ValueError(f"Customer identity belongs to {result}")
        _audit(db, "UPDATE_CUSTOMER", result, "local_operator", "Update customer",
               old.model_dump(mode="json"), saved.model_dump(mode="json"))
        return saved


def _store_requirement(database, profile: RequirementProfile, status):
    with _write(database) as db:
        revision = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM requirements WHERE inquiry_id=?",
                              (profile.inquiry_id,)).fetchone()[0]
        if revision != profile.requirement_version:
            raise ValueError("Requirement version must equal the next stored revision")
        _save_requirement(db, profile.inquiry_id, profile.model_dump(mode="json"), status)
        return profile


def _load_requirement(database, inquiry_id):
    with closing(_connect(database)) as db:
        row = db.execute("SELECT payload FROM requirements WHERE inquiry_id=? ORDER BY version DESC LIMIT 1",
                         (inquiry_id,)).fetchone()
        return RequirementProfile.model_validate_json(row["payload"]) if row else None


def _load_pricing(database, property_id):
    with closing(_connect(database)) as db:
        row = db.execute(_PROPERTY_SELECT + _PROPERTY_KEY, (property_id, property_id)).fetchone()
        return _pricing_record(db, row) if row else None


def _inventory_version(database):
    with closing(_connect(database)) as db:
        return db.execute("SELECT value FROM system_meta WHERE key='inventory_version'").fetchone()[0]


def _deactivate_property(repository, property_id, reason, actor="local_operator"):
    property = repository.get(property_id)
    if property is None:
        raise LookupError(property_id)
    property.status = "INACTIVE"
    pricing = _load_pricing(repository.database, property_id)
    return repository._upsert(property, pricing, reason, actor)


def _load_d01_rules(database):
    with closing(_connect(database)) as db:
        rule = db.execute("SELECT * FROM pricing_rule_sets").fetchone()
        if rule is None:
            return None, []
        definitions = {fields[0]: fields[1] for _, fields in json.loads(rule["payload"])}
        rule_set = _d01_rule_set(definitions)
        benefits = []
        for row in db.execute("SELECT * FROM benefit_catalog WHERE rule_set_id=? ORDER BY rowid", (rule["id"],)):
            name = row["name"]
            benefits.append(BenefitCatalogItem(
                benefit_id=name, name=name, description=row["source_text"], unit=row["unit"],
                default_quantity=row["amount"] if name == "免费会议室时长" else None,
                unit_value=row["amount"] if name == "工位补贴" else None,
                currency="CNY" if name == "工位补贴" else None,
            ))
        return rule_set, benefits


def _d01_rule_set(definitions):
    # The frozen defaults implement these verified D01 statements. Require review when they change.
    expected = {
        "基准报价口径": "对外初步报价统一按月租区间中值计算（如 F01 取 10,400 元/月）。",
        "长期租赁折扣": "租期 1 年无折扣；租期 2 年可享受 95 折；租期 ≥3 年可享受 9 折特惠。",
        "转人工审批红线": "申请租金低于区间下限底价，或要求折扣低于 85 折，或要求挂载超过 3 项免费权益。",
        "信息缺失待确认": "客户咨询中若缺失面积、人数、预算、租期中任一项关键信息，必须标记为「待确认」。",
    }
    if any(definitions.get(name) != value for name, value in expected.items()):
        raise ValueError("D01 rule text changed and needs mapping review")
    return PricingRuleSet()




def load_inventory(database):
    with closing(_connect(database)) as db:
        db.execute("BEGIN")
        version = db.execute("SELECT value FROM system_meta WHERE key='inventory_version'").fetchone()[0]
        rows = db.execute(_PROPERTY_SELECT + " WHERE p.status='ACTIVE'").fetchall()
        inventory = [(_property_record(row), _pricing_record(db, row)) for row in rows]
    rules, _ = _load_d01_rules(database)
    if rules is None:
        raise ValueError("D01 rules must be imported before matching")
    return version, inventory, rules


def latest_match(database, inquiry_id, *, run_id=None):
    from ..contracts import CandidateRecord

    with closing(_connect(database)) as db:
        db.execute("BEGIN")
        row = db.execute("""
            SELECT r.*, m.created_at, req.current_version, COALESCE(v.rule_version,1) AS rule_version
            FROM match_runs r JOIN match_metadata m ON m.id=r.id
            LEFT JOIN match_rule_versions v ON v.run_id=r.id
            JOIN (SELECT MAX(version) AS current_version FROM requirements WHERE inquiry_id=?) req
            WHERE r.inquiry_id=? AND (? IS NULL OR r.id=?) ORDER BY r.rowid DESC LIMIT 1
        """, (inquiry_id, inquiry_id, run_id, run_id)).fetchone()
        if row is None:
            return None
        candidates = db.execute("SELECT payload FROM match_candidates WHERE run_id=? ORDER BY rowid",
                                 (row["id"],)).fetchall()
        return MatchRun(
            run_id=row["id"], inquiry_id=inquiry_id, inventory_version=row["inventory_version"],
            requirement_version=row["requirement_version"], budget_flex_amount=row["budget_flex_amount"],
            rule_version=row["rule_version"],
            status=row["status"] if row["requirement_version"] == row["current_version"] else MatchRunStatus.STALE,
            created_at=row["created_at"],
            candidates=[CandidateRecord.model_validate_json(item["payload"]) for item in candidates],
        )

def approval_rows(database, status=None):
    with closing(_connect(database)) as db:
        rows = db.execute("""
            SELECT a.payload, q.snapshot, q.status AS quote_status, c.name AS customer_name FROM approvals a
            JOIN quotes q ON q.id=a.quote_id JOIN inquiries i ON i.id=q.inquiry_id
            LEFT JOIN customers c ON c.id=i.customer_id
            WHERE (? IS NULL OR a.status=?) AND (q.status <> 'VOID' OR ? IS NULL) ORDER BY a.rowid DESC
        """, (status, status, status)).fetchall()
    result = []
    for row in rows:
        record = json.loads(row["payload"])
        quote = json.loads(row["snapshot"])
        calculation = quote["pricing"]
        record.update(
            property_code=quote["snapshot"]["property_snapshot"]["property_code"],
            customer_name=(quote["snapshot"].get("customer") or {}).get("company_name") or row["customer_name"],
            lease_months=calculation["lease_months"],
            effective_discount_rate=calculation["effective_discount_rate"],
            selected_benefits=[item["benefit_id"] for item in quote["selected_benefits"]],
            special_terms=quote["snapshot"]["pricing_snapshot"].get("special_terms", []),
            business_notes=quote["snapshot"].get("business_notes"),
            quote_status=row["quote_status"],
            current_monthly=calculation["proposed_monthly_rent"],
            original_monthly=calculation["standard_monthly_rent"],
            adjusted_monthly=calculation["proposed_monthly_rent"],
            reasons=[trigger["description"] for trigger in record["triggers"]],
            can_decide=row["quote_status"] == "PENDING_APPROVAL",
        )
        result.append(record)
    return result


def _verify_quote_current(db, quote, *, check_inventory):
    from ..contracts import ErrorCode, ServiceError
    snapshot = quote.snapshot
    if snapshot.valid_until and snapshot.valid_until < utc_now().date():
        raise ServiceError(ErrorCode.VALIDATION_FAILED, "报价已超过有效期。")
    row = db.execute(_PROPERTY_SELECT + _PROPERTY_KEY, (quote.property_id, quote.property_id)).fetchone()
    if row is None or _property_record(row).status.value != "ACTIVE":
        raise ServiceError(ErrorCode.STALE_MATCH_RESULT, "房源已停用、锁定、售出或不可用，请重新匹配。")
    property = _property_record(row)
    current = _pricing_record(db, row)
    old_price = PropertyPricingProfile.model_validate(snapshot.pricing_snapshot["profile"])
    if (property.version != snapshot.property_snapshot["version"]
            or (current.version, current.rent_min_monthly, current.rent_max_monthly)
            != (old_price.version, old_price.rent_min_monthly, old_price.rent_max_monthly)):
        raise ServiceError(ErrorCode.STALE_MATCH_RESULT, "房源版本或现价已变化，请重新匹配。")
    requirement = db.execute("SELECT MAX(version) FROM requirements WHERE inquiry_id=?",
                             (quote.inquiry_id,)).fetchone()[0]
    rules = db.execute("SELECT COALESCE(MAX(version),1) FROM leasing_rule_versions").fetchone()[0]
    inventory = db.execute("SELECT value FROM system_meta WHERE key='inventory_version'").fetchone()[0]
    if ((requirement, rules) != (snapshot.requirement_version, snapshot.pricing_rule_version)
            or (check_inventory and inventory != snapshot.inventory_version)):
        raise ServiceError(ErrorCode.STALE_MATCH_RESULT, "房源、需求或规则已更新，请重新匹配。")


def save_quote_with_approval(database, quote, approval=None, previous_status=None, *,
                             verify_current=False, supersedes=None):
    from ..contracts import ErrorCode, QuoteStatus, ServiceError
    quotes = SQLiteQuoteRepository(database)
    approvals = SQLiteApprovalRepository(database)
    with _write(database) as db:
        if previous_status is not None:
            row = db.execute("SELECT status FROM quotes WHERE id=?", (quote.quote_id,)).fetchone()
            if row is None or row["status"] != previous_status:
                raise ServiceError(ErrorCode.VALIDATION_FAILED, "报价状态已变化，请刷新后重试。")
        if previous_status is None or verify_current:
            _verify_quote_current(db, quote, check_inventory=previous_status is None)
        if supersedes is not None:
            changed = db.execute("UPDATE quotes SET status='VOID' WHERE id=? AND status=? AND status<>'VOID'",
                                 (supersedes.quote_id, supersedes.status)).rowcount
            if not changed:
                raise ServiceError(ErrorCode.VALIDATION_FAILED, "原报价已更新，请刷新后重试。")
            _audit(db, "SUPERSEDE_QUOTE", supersedes.quote_id, "local_operator", "Revision replaces quote",
                   {"status": supersedes.status}, {"status": QuoteStatus.VOID, "replacement": quote.quote_id})
        quotes.save(quote, connection=db)
        if approval is not None:
            approvals.save(approval, connection=db)
    return quote



def approval_for_quote(database, quote_id):
    with closing(_connect(database)) as db:
        row = db.execute("SELECT payload FROM approvals WHERE quote_id=?", (quote_id,)).fetchone()
    return ApprovalRecord.model_validate_json(row["payload"]) if row else None


def quote_rows(database, customer=False):
    with closing(_connect(database)) as db:
        rows = db.execute("""
            SELECT id, code, status FROM quotes
            WHERE (?=0 OR (status IN ('APPROVED','ISSUED') AND EXISTS (
                SELECT 1 FROM approvals a WHERE a.quote_id=quotes.id AND a.status='APPROVED')))
            ORDER BY rowid DESC
        """, (int(customer),)).fetchall()
    return [{"quote_id": row["id"], "property_code": row["code"], "status": row["status"]} for row in rows]


def property_versions(database, property_id):
    with closing(_connect(database)) as db:
        property_row = db.execute(_PROPERTY_SELECT + _PROPERTY_KEY, (property_id, property_id)).fetchone()
        if property_row is None:
            return []
        rows = db.execute("SELECT * FROM property_versions WHERE code=? ORDER BY version DESC",
                          (property_row["code"],)).fetchall()
    return [dict(row) for row in rows]


def list_imported_inquiries(database):
    with closing(_connect(database)) as db:
        rows = db.execute(
            "SELECT id, raw_text FROM inquiries WHERE batch_id IS NOT NULL ORDER BY source_row"
        ).fetchall()
    return {row["id"]: row["raw_text"] for row in rows}

def create_customer_inquiry(database, customer, inquiry_id, source, raw_text):
    with _write(database) as db:
        existing = db.execute("SELECT 1 FROM customers WHERE id=?", (customer.customer_id,)).fetchone()
        if existing is None:
            _save_customer(db, customer.customer_id, customer.company_name, None, customer.model_dump(mode="json"))
        _add_inquiry(db, inquiry_id, source, raw_text, customer_id=customer.customer_id, customer_only=True)
        db.execute("INSERT INTO crm_extractions VALUES (?,?,?,?)", (inquiry_id, "RECEIVED", None, utc_now().isoformat()))
        return _inquiry_record(db.execute(_INQUIRY_SELECT + " WHERE i.id=?", (inquiry_id,)).fetchone())


def complete_crm_extraction(database, inquiry_id, status, error_message):
    with _write(database) as db:
        db.execute("UPDATE inquiries SET status=? WHERE id=?", (status, inquiry_id))
        db.execute("UPDATE crm_extractions SET status=?, error_message=?, updated_at=? WHERE inquiry_id=?",
                   (status, error_message, utc_now().isoformat(), inquiry_id))


def get_customer(database, customer_id):
    with closing(_connect(database)) as db:
        row = db.execute("SELECT details FROM customers WHERE id=?", (customer_id,)).fetchone()
        return CustomerRecord.model_validate_json(row["details"]) if row else None


def customer_rows(database):
    with closing(_connect(database)) as db:
        rows = db.execute("""
            SELECT c.details, i.id AS inquiry_id, COALESCE(e.status, i.status) AS status, i.duplicate_of,
                   (SELECT payload FROM requirements WHERE inquiry_id=i.id ORDER BY version DESC LIMIT 1) AS requirement,
                   (SELECT status FROM match_runs WHERE inquiry_id=i.id ORDER BY rowid DESC LIMIT 1) AS match_status
            FROM customers c
            LEFT JOIN inquiries i ON i.id=(SELECT id FROM inquiries WHERE customer_id=c.id ORDER BY (duplicate_of IS NULL) DESC, rowid DESC LIMIT 1)
            LEFT JOIN crm_extractions e ON e.inquiry_id=i.id
            ORDER BY c.rowid DESC
        """).fetchall()
    return [{"customer": json.loads(row["details"]), "inquiry_id": row["inquiry_id"],
             "extraction_status": row["status"], "match_status": row["match_status"],
             "duplicate_of": row["duplicate_of"],
             "requirement": json.loads(row["requirement"]) if row["requirement"] else None} for row in rows]


def customer_history(database, customer_id):
    with closing(_connect(database)) as db:
        inquiries = [_inquiry_record(row).model_dump(mode="json") for row in db.execute(
            _INQUIRY_SELECT + " WHERE i.customer_id=? ORDER BY i.rowid DESC", (customer_id,))]
        extracts = {row["inquiry_id"]: dict(row) for row in db.execute("""
            SELECT e.inquiry_id, e.status, e.error_message FROM crm_extractions e
            JOIN inquiries i ON i.id=e.inquiry_id WHERE i.customer_id=?
        """, (customer_id,))}
        for inquiry in inquiries:
            extract = extracts.get(inquiry["inquiry_id"], {})
            inquiry["extraction_status"] = extract.get("status", inquiry["status"])
            inquiry["extraction_error"] = extract.get("error_message")
        matches = [dict(row) for row in db.execute("""
            SELECT r.id AS run_id, r.inquiry_id, r.status, m.created_at, COALESCE(v.rule_version, 1) AS rule_version,
                   (SELECT COUNT(*) FROM match_candidates WHERE run_id=r.id) AS candidates
            FROM match_runs r JOIN inquiries i ON i.id=r.inquiry_id
            LEFT JOIN match_metadata m ON m.id=r.id
            LEFT JOIN match_rule_versions v ON v.run_id=r.id WHERE i.customer_id=? ORDER BY r.rowid DESC
        """, (customer_id,))]
        quotes = [dict(row) for row in db.execute("""
            SELECT q.id AS quote_id, q.inquiry_id, q.code AS property_code, q.status,
                   json_extract(q.snapshot, '$.pricing.proposed_monthly_rent') AS monthly_rent,
                   json_extract(q.snapshot, '$.created_at') AS created_at
            FROM quotes q JOIN inquiries i ON i.id=q.inquiry_id WHERE i.customer_id=? ORDER BY q.rowid DESC
        """, (customer_id,))]
    return {"inquiries": inquiries, "matches": matches, "quotes": quotes}

def _rule_default(database):
    from ..contracts import LeasingRuleVersion
    pricing, benefits = _load_d01_rules(database)
    if pricing is None:
        raise ValueError("D01 rules must be imported first")
    return LeasingRuleVersion(
        rule_version=1, pricing=pricing, benefits=benefits,
        strategy="根据候选房源的实际条件比较优势、限制和产业适配。仅从正式目录推荐权益，租金和审批以 Python 规则为准。",
        budget_up=1000, budget_down=1000,
    )


def active_leasing_rules(database):
    from ..contracts import LeasingRuleVersion
    with closing(_connect(database)) as db:
        row = db.execute("SELECT payload FROM leasing_rule_versions ORDER BY version DESC LIMIT 1").fetchone()
    if row:
        return LeasingRuleVersion.model_validate_json(row["payload"])
    initial = _rule_default(database)
    with _write(database) as db:
        db.execute("INSERT OR IGNORE INTO leasing_rule_versions VALUES (?,?)", (1, initial.model_dump_json()))
        row = db.execute("SELECT payload FROM leasing_rule_versions ORDER BY version DESC LIMIT 1").fetchone()
        return LeasingRuleVersion.model_validate_json(row["payload"])


def publish_leasing_rules(database, expected_version, *, changes=None):
    from ..contracts import ErrorCode, LeasingRuleVersion, ServiceError
    with _write(database) as db:
        rows = db.execute("SELECT payload FROM leasing_rule_versions ORDER BY version DESC LIMIT 2").fetchall()
        current = LeasingRuleVersion.model_validate_json(rows[0]["payload"])
        if current.rule_version != expected_version:
            raise ServiceError(ErrorCode.VALIDATION_FAILED, "规则已更新，请刷新页面后重试。")
        if changes is None and len(rows) < 2:
            raise ServiceError(ErrorCode.VALIDATION_FAILED, "没有上一版本可恢复。")
        source = LeasingRuleVersion.model_validate_json(rows[1]["payload"]) if changes is None else current
        version = current.rule_version + 1
        data = source.model_dump()
        data.update(changes or {}, rule_version=version, updated_at=utc_now())
        data["pricing"]["version"] = version
        published = LeasingRuleVersion.model_validate(data)
        db.execute("INSERT INTO leasing_rule_versions VALUES (?,?)", (version, published.model_dump_json()))
        return published


def save_match_explanation(database, run_id, explanation, message):
    with _write(database) as db:
        db.execute("INSERT INTO match_explanations VALUES (?,?,?)",
                   (run_id, explanation.model_dump_json() if explanation else None, message))


def load_match_explanation(database, run_id):
    from ..contracts import RecommendationExplanation
    with closing(_connect(database)) as db:
        row = db.execute("SELECT payload, message FROM match_explanations WHERE run_id=?", (run_id,)).fetchone()
    if row is None:
        return None, None
    return (RecommendationExplanation.model_validate_json(row["payload"]) if row["payload"] else None,
            row["message"])


def set_pending_requirements(database, inquiry_id, requirement_version):
    with _write(database) as db:
        db.execute("""UPDATE inquiries SET status='NEEDS_CONFIRMATION' WHERE id=? AND
                   (SELECT MAX(version) FROM requirements WHERE inquiry_id=?)=?""",
                   (inquiry_id, inquiry_id, requirement_version))


def link_sample_to_customer(database, inquiry_id):
    """Attach the imported inquiry without changing its ID or duplicating history."""
    with _write(database) as db:
        sample = db.execute(
            "SELECT id, customer_id, status, duplicate_of FROM inquiries WHERE id=? AND batch_id IS NOT NULL",
            (inquiry_id,),
        ).fetchone()
        if sample is None:
            return None
        original = db.execute("SELECT id, customer_id, status FROM inquiries WHERE id=?",
                              (sample["duplicate_of"] or inquiry_id,)).fetchone()
        customer_id = original["customer_id"] or sample["customer_id"] or f'd01:{original["id"]}'
        customer = CustomerRecord(customer_id=customer_id, display_name=f'D01 样本 · {original["id"]}')
        db.execute("INSERT OR IGNORE INTO customers VALUES (?,?,?,?)",
                   (customer_id, None, None, customer.model_dump_json()))
        for row in (original, sample) if original["id"] != inquiry_id else (sample,):
            db.execute("UPDATE inquiries SET customer_id=? WHERE id=? AND customer_id IS NULL",
                       (customer_id, row["id"]))
            db.execute("INSERT OR IGNORE INTO crm_extractions VALUES (?,?,?,?)",
                       (row["id"], extraction_status_for_sample(row["status"]), None, utc_now().isoformat()))
        return _inquiry_record(db.execute(_INQUIRY_SELECT + " WHERE i.id=?", (inquiry_id,)).fetchone())


def extraction_status_for_sample(status):
    return "READY" if status == "EXTRACTED" else status


def analyzed_unlinked_samples(database):
    with closing(_connect(database)) as db:
        return [row[0] for row in db.execute("""
            SELECT i.id FROM inquiries i
            WHERE i.batch_id IS NOT NULL AND i.customer_id IS NULL
              AND EXISTS (SELECT 1 FROM requirements r WHERE r.inquiry_id=i.id)
            ORDER BY i.source_row
        """)]


def latest_quote_status(database, inquiry_id):
    with closing(_connect(database)) as db:
        row = db.execute("SELECT status FROM quotes WHERE inquiry_id=? ORDER BY rowid DESC LIMIT 1",
                         (inquiry_id,)).fetchone()
        return row["status"] if row else None

def save_advisor_decision(database, run_id, request, decision, model, error):
    with _write(database) as db:
        db.execute("INSERT INTO advisor_decisions VALUES (?,?,?,?,?)",
                   (run_id, request.model_dump_json(), decision.model_dump_json() if decision else None, model, error))


def load_advisor_decision(database, run_id):
    with closing(_connect(database)) as db:
        row = db.execute("SELECT response, error FROM advisor_decisions WHERE run_id=?", (run_id,)).fetchone()
    return dict(row) if row else None

def load_quote_review(database, quote_id):
    with closing(_connect(database)) as db:
        row = db.execute("SELECT status, explanation FROM quote_reviews WHERE quote_id=?", (quote_id,)).fetchone()
        report = db.execute("SELECT payload FROM quote_review_reports WHERE quote_id=?",(quote_id,)).fetchone()
    return {**dict(row),"report":json.loads(report["payload"]) if report else None} if row else None


def save_quote_review(database, quote_id, status, explanation, report=None):
    with _write(database) as db:
        db.execute("INSERT INTO quote_reviews VALUES (?,?,?) ON CONFLICT(quote_id) DO UPDATE SET status=excluded.status,explanation=excluded.explanation", (quote_id, status, explanation))
        if report is not None:
            db.execute("INSERT INTO quote_review_reports VALUES (?,?) ON CONFLICT(quote_id) DO UPDATE SET payload=excluded.payload",(quote_id,_json(report)))
    return load_quote_review(database, quote_id)


# Explicit demo reset; inventory, official samples and rule history remain intact.
def reset_customer_demo_data(database, backup_path):
    import sqlite3
    from contextlib import closing
    from pathlib import Path
    Path(backup_path).parent.mkdir(parents=True, exist_ok=True)
    with closing(_connect(database)) as source, closing(sqlite3.connect(backup_path)) as backup:
        source.backup(backup)
    with _write(database) as db:
        counts = {table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                  for table in ("customers", "quotes", "match_runs")}
        db.execute("DELETE FROM audit_logs WHERE entity_id IN (SELECT id FROM customers UNION SELECT id FROM inquiries UNION SELECT id FROM quotes UNION SELECT id FROM approvals UNION SELECT id FROM match_runs)")
        for table in ("intake_duplicate_reviews", "quote_customer_responses", "quote_exception_approvals", "quote_review_reports", "quote_reviews", "approvals", "quote_lifecycle", "quotes", "advisor_decisions",
                      "match_explanations", "match_rule_versions", "match_candidates", "match_metadata",
                      "match_runs", "crm_extractions", "requirements"):
            db.execute(f"DELETE FROM {table}")
        db.execute("DELETE FROM inquiry_metadata WHERE id IN (SELECT id FROM inquiries WHERE batch_id IS NULL)")
        db.execute("UPDATE inquiries SET customer_id=NULL")
        db.execute("UPDATE inquiries SET duplicate_of=NULL WHERE batch_id IS NULL")
        db.execute("DELETE FROM inquiries WHERE batch_id IS NULL")
        db.execute("UPDATE inquiries SET status=CASE WHEN duplicate_of IS NULL THEN 'RECEIVED' ELSE 'DUPLICATE' END")
        db.execute("DELETE FROM customers")
        return counts


def clone_database(source_path, destination_path):
    import sqlite3
    from contextlib import closing
    with closing(_connect(source_path)) as source, closing(sqlite3.connect(destination_path)) as target:
        source.backup(target)


def save_customer_quote_response(database,quote_id,decision,payload):
    with _write(database) as db:
        row=db.execute("SELECT status FROM quotes WHERE id=?",(quote_id,)).fetchone()
        if row is None or row["status"]!="DRAFT":
            raise ValueError("Only a current draft accepts customer feedback")
        db.execute("INSERT INTO quote_customer_responses(quote_id,decision,payload,created_at) VALUES (?,?,?,?)",
                   (quote_id,decision,_json(payload),utc_now().isoformat()))


def customer_quote_response(database,quote_id):
    with closing(_connect(database)) as db:
        row=db.execute("SELECT decision,payload,created_at FROM quote_customer_responses WHERE quote_id=? ORDER BY id DESC LIMIT 1",(quote_id,)).fetchone()
    return {"decision":row["decision"],"details":json.loads(row["payload"]),"created_at":row["created_at"]} if row else None


def quote_exception_approval(database,quote_id):
    with closing(_connect(database)) as db:
        row=db.execute("SELECT status,payload FROM quote_exception_approvals WHERE quote_id=?",(quote_id,)).fetchone()
    return {"status":row["status"],**json.loads(row["payload"])} if row else None


def ensure_quote_exception(database,quote_id):
    with _write(database) as db:
        db.execute("INSERT OR IGNORE INTO quote_exception_approvals VALUES (?,?,?)",(quote_id,"PENDING",_json({"decision_by":None,"comment":None})))


def decide_quote_exception(database,quote,approved,actor,comment):
    from ..contracts import ErrorCode,ServiceError
    with _write(database) as db:
        row=db.execute("SELECT status FROM quote_exception_approvals WHERE quote_id=?",(quote.quote_id,)).fetchone()
        state=db.execute("SELECT status FROM quotes WHERE id=?",(quote.quote_id,)).fetchone()
        if row is None or row["status"]!="PENDING" or state["status"]!="PENDING_APPROVAL":
            raise ServiceError(ErrorCode.VALIDATION_FAILED,"当前没有待处理的越权审批。")
        _verify_quote_current(db,quote,check_inventory=False)
        status="APPROVED" if approved else "REJECTED"
        db.execute("UPDATE quote_exception_approvals SET status=?,payload=? WHERE quote_id=?",(status,
            _json({"decision_by":actor,"comment":comment,"decision_at":utc_now().isoformat()}),quote.quote_id))
        if not approved:
            db.execute("UPDATE quotes SET status='REJECTED' WHERE id=?",(quote.quote_id,))
        _audit(db,"QUOTE_EXCEPTION_DECISION",quote.quote_id,actor,comment or status,None,{"status":status})
    return quote_exception_approval(database,quote.quote_id)


def intake_customer_candidates(database):
    # Imported test rows alone are not CRM customers. Compare actual saved customer touchpoints.
    with closing(_connect(database)) as db:
        rows=db.execute("""SELECT c.id AS customer_id,c.details,i.id AS inquiry_id,i.raw_text,
            (SELECT payload FROM requirements r WHERE r.inquiry_id=i.id ORDER BY version DESC LIMIT 1) AS requirement
            FROM customers c JOIN inquiries i ON i.customer_id=c.id
            WHERE i.duplicate_of IS NULL ORDER BY i.rowid DESC""").fetchall()
    return [{"customer_id":r["customer_id"],"inquiry_id":r["inquiry_id"],"customer":json.loads(r["details"]),
             "raw_text":r["raw_text"],"requirement":json.loads(r["requirement"]) if r["requirement"] else {}} for r in rows]


def save_intake_review(database,review_id,payload,status="PENDING"):
    with _write(database) as db:
        db.execute("INSERT INTO intake_duplicate_reviews VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at WHERE intake_duplicate_reviews.status='PENDING'",
            (review_id,status,_json(payload),utc_now().isoformat(),utc_now().isoformat()))


def load_intake_review(database,review_id):
    with closing(_connect(database)) as db:
        row=db.execute("SELECT status,payload FROM intake_duplicate_reviews WHERE id=?",(review_id,)).fetchone()
    return {**json.loads(row["payload"]),"review_id":review_id,"review_status":row["status"]} if row else None


def resolve_intake_review(database,command):
    from .. import contracts as c
    with _write(database) as db:
        row=db.execute("SELECT status,payload FROM intake_duplicate_reviews WHERE id=?",(command.review_id,)).fetchone()
        if row is None:raise c.ServiceError(c.ErrorCode.RECORD_NOT_FOUND,"待确认录入记录不存在。")
        payload=json.loads(row["payload"])
        if row["status"]=="RESOLVED":return payload["receipt"]
        if not payload.get("analysis_complete"):raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED,"需求分析尚未完成，请稍后再确认。")
        duplicate=None
        if command.decision=="SAME":
            candidate=next((x for x in payload["candidates"] if x["customer_id"]==command.customer_id),None)
            if candidate is None:raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED,"请选择查重清单中的已有客户。")
            target=db.execute("SELECT id,customer_id FROM inquiries WHERE id=?",(candidate["inquiry_id"],)).fetchone()
            if target is None or target["customer_id"]!=command.customer_id:raise c.ServiceError(c.ErrorCode.VALIDATION_FAILED,"客户档案已变化，请重新查重。")
            customer_id=command.customer_id;duplicate=target["id"]
        else:
            customer=c.CustomerRecord.model_validate(payload["customer"])
            customer_id=customer.customer_id
            # Human explicitly chose separate: never auto-merge even when identity or raw text matches.
            _save_customer(db,customer_id,customer.company_name,None,customer.model_dump(mode="json"))
        inquiry_id=payload["inquiry_id"]
        _add_inquiry(db,inquiry_id,payload["source_channel"],payload["raw_text"],customer_id=customer_id,customer_only=True)
        status=payload["extraction_status"]
        if duplicate:
            status="DUPLICATE"
            db.execute("UPDATE inquiries SET duplicate_of=?,status='DUPLICATE' WHERE id=?",(duplicate,inquiry_id))
        elif payload.get("profile"):
            _save_requirement(db,inquiry_id,payload["profile"],status)
        if not payload.get("profile") and not duplicate:db.execute("UPDATE inquiries SET status=? WHERE id=?",(status,inquiry_id))
        db.execute("INSERT INTO crm_extractions VALUES (?,?,?,?)",(inquiry_id,status,payload.get("extraction_error"),utc_now().isoformat()))
        receipt={"customer_id":customer_id,"inquiry_id":inquiry_id,"status":status,"duplicate_of":duplicate,"review_id":command.review_id}
        payload["receipt"]=receipt;payload["human_decision"]=command.model_dump(mode="json")
        db.execute("UPDATE intake_duplicate_reviews SET status='RESOLVED',payload=?,updated_at=? WHERE id=?",(_json(payload),utc_now().isoformat(),command.review_id))
        _audit(db,"RESOLVE_INTAKE_DUPLICATE",inquiry_id,"local_operator",command.decision,None,{"customer_id":customer_id,"review_id":command.review_id})
        return receipt


def pending_intake_reviews(database):
    with closing(_connect(database)) as db:
        rows=db.execute("SELECT id,payload FROM intake_duplicate_reviews WHERE status='PENDING' ORDER BY created_at DESC").fetchall()
    return [{"review_id":row["id"],"company_name":payload["customer"].get("company_name"),"source_channel":payload["source_channel"]}
            for row in rows if (payload:=json.loads(row["payload"])).get("analysis_complete")]


def intake_extraction_for_inquiry(database,inquiry_id):
    with closing(_connect(database)) as db:
        row=db.execute("SELECT payload FROM intake_duplicate_reviews WHERE json_extract(payload,'$.inquiry_id')=? AND status='RESOLVED' LIMIT 1",(inquiry_id,)).fetchone()
    return json.loads(row["payload"]) if row else None

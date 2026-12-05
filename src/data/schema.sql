CREATE TABLE IF NOT EXISTS customers (
 id TEXT PRIMARY KEY NOT NULL, name TEXT, identity_key TEXT UNIQUE, details TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS import_batches (
 sha256 TEXT PRIMARY KEY NOT NULL, filename TEXT NOT NULL, workbook BLOB NOT NULL, report TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inquiries (
 id TEXT PRIMARY KEY NOT NULL, customer_id TEXT REFERENCES customers(id),
 source TEXT NOT NULL, raw_text TEXT NOT NULL CHECK(length(raw_text)>0), text_hash TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('RECEIVED','EXTRACTED','NEEDS_CONFIRMATION','DUPLICATE','READY','ERROR')),
 duplicate_of TEXT REFERENCES inquiries(id),
 batch_id TEXT REFERENCES import_batches(sha256), source_row INTEGER
);
CREATE INDEX IF NOT EXISTS inquiries_hash ON inquiries(text_hash);
CREATE INDEX IF NOT EXISTS inquiries_customer ON inquiries(customer_id);
CREATE TABLE IF NOT EXISTS requirements (
 inquiry_id TEXT NOT NULL REFERENCES inquiries(id), version INTEGER NOT NULL CHECK(version>0),
 payload TEXT NOT NULL, PRIMARY KEY(inquiry_id, version)
);
CREATE TABLE IF NOT EXISTS properties (
 code TEXT PRIMARY KEY NOT NULL, location TEXT NOT NULL, area REAL NOT NULL CHECK(area>0),
 desks INTEGER NOT NULL CHECK(typeof(desks)='integer' AND desks>=0), space_type TEXT NOT NULL,
 industry TEXT, status TEXT NOT NULL, amenities TEXT,
 version INTEGER NOT NULL CHECK(version>0), batch_id TEXT REFERENCES import_batches(sha256), source_row INTEGER
);
CREATE TABLE IF NOT EXISTS property_pricing_profiles (
 code TEXT PRIMARY KEY NOT NULL REFERENCES properties(code), version INTEGER NOT NULL CHECK(version>0),
 rent_min_monthly TEXT NOT NULL, rent_max_monthly TEXT NOT NULL,
 base_rent_override TEXT, authority_status TEXT NOT NULL, authority_details TEXT,
 actor TEXT NOT NULL, source TEXT NOT NULL, effective_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS property_versions (
 code TEXT NOT NULL REFERENCES properties(code), version INTEGER NOT NULL,
 snapshot TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(code,version)
);
CREATE TABLE IF NOT EXISTS pricing_rule_sets (
 id TEXT PRIMARY KEY NOT NULL REFERENCES import_batches(sha256), payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS benefit_catalog (
 rule_set_id TEXT NOT NULL REFERENCES pricing_rule_sets(id), name TEXT NOT NULL,
 source_text TEXT NOT NULL, amount TEXT, unit TEXT, PRIMARY KEY(rule_set_id,name)
);
CREATE TABLE IF NOT EXISTS system_meta (
 key TEXT PRIMARY KEY NOT NULL, value INTEGER NOT NULL
);
INSERT OR IGNORE INTO system_meta VALUES ('inventory_version',0);
CREATE TABLE IF NOT EXISTS match_runs (
 id TEXT PRIMARY KEY NOT NULL, inquiry_id TEXT NOT NULL, requirement_version INTEGER NOT NULL,
 inventory_version INTEGER NOT NULL, budget_flex_amount TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('CURRENT','STALE','FAILED')),
 FOREIGN KEY(inquiry_id,requirement_version) REFERENCES requirements(inquiry_id,version)
);
CREATE INDEX IF NOT EXISTS match_runs_inquiry ON match_runs(inquiry_id);
CREATE TABLE IF NOT EXISTS match_candidates (
 run_id TEXT NOT NULL REFERENCES match_runs(id), code TEXT NOT NULL, property_version INTEGER NOT NULL,
 payload TEXT NOT NULL, PRIMARY KEY(run_id,code),
 FOREIGN KEY(code,property_version) REFERENCES property_versions(code,version)
);
CREATE TABLE IF NOT EXISTS quotes (
 id TEXT PRIMARY KEY NOT NULL, inquiry_id TEXT NOT NULL REFERENCES inquiries(id),
 code TEXT NOT NULL, property_version INTEGER NOT NULL, rule_set_id TEXT REFERENCES pricing_rule_sets(id),
 status TEXT NOT NULL CHECK(status IN ('DRAFT','PENDING_APPROVAL','APPROVED','REJECTED','ISSUED','VOID')),
 snapshot TEXT NOT NULL,
 FOREIGN KEY(code,property_version) REFERENCES property_versions(code,version)
);
CREATE INDEX IF NOT EXISTS quotes_inquiry ON quotes(inquiry_id);
CREATE TRIGGER IF NOT EXISTS quote_snapshot_immutable
BEFORE UPDATE OF snapshot, inquiry_id, code, property_version, rule_set_id ON quotes
BEGIN
 SELECT RAISE(ABORT,'Quote snapshot is immutable');
END;
CREATE TABLE IF NOT EXISTS approvals (
 id TEXT PRIMARY KEY NOT NULL, quote_id TEXT NOT NULL REFERENCES quotes(id),
 status TEXT NOT NULL CHECK(status IN ('NOT_REQUIRED','PENDING','APPROVED','REJECTED')),
 payload TEXT NOT NULL, decided_by TEXT, comment TEXT
);
CREATE INDEX IF NOT EXISTS approvals_quote ON approvals(quote_id);
CREATE TABLE IF NOT EXISTS audit_logs (
 id INTEGER PRIMARY KEY, action TEXT NOT NULL, entity_id TEXT NOT NULL,
 actor TEXT NOT NULL, reason TEXT NOT NULL, before_value TEXT, after_value TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS inquiry_metadata (
 id TEXT PRIMARY KEY REFERENCES inquiries(id), created_at TEXT NOT NULL, source_channel TEXT
);
CREATE TABLE IF NOT EXISTS property_contracts (
 storage_code TEXT PRIMARY KEY REFERENCES properties(code), property_id TEXT NOT NULL UNIQUE,
 property_code TEXT NOT NULL UNIQUE, record TEXT NOT NULL, profile TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quote_lifecycle (
 id TEXT PRIMARY KEY REFERENCES quotes(id), issued_at TEXT
);
CREATE TABLE IF NOT EXISTS match_metadata (
 id TEXT PRIMARY KEY REFERENCES match_runs(id), created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS match_candidates_property ON match_candidates(code,run_id);


CREATE TABLE IF NOT EXISTS crm_extractions (
 inquiry_id TEXT PRIMARY KEY REFERENCES inquiries(id),
 status TEXT NOT NULL CHECK(status IN ('RECEIVED','READY','NEEDS_CONFIRMATION','DUPLICATE','ERROR')),
 error_message TEXT,
 updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS leasing_rule_versions (
 version INTEGER PRIMARY KEY CHECK(version>=1), payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS match_rule_versions (
 run_id TEXT PRIMARY KEY REFERENCES match_runs(id), rule_version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS match_explanations (
 run_id TEXT PRIMARY KEY REFERENCES match_runs(id), payload TEXT, message TEXT
);

CREATE TABLE IF NOT EXISTS advisor_decisions (
 run_id TEXT PRIMARY KEY REFERENCES match_runs(id),
 request TEXT NOT NULL, response TEXT, model TEXT, error TEXT
);

CREATE TABLE IF NOT EXISTS quote_reviews (
 quote_id TEXT PRIMARY KEY REFERENCES quotes(id), status TEXT NOT NULL, explanation TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quote_review_reports (quote_id TEXT PRIMARY KEY REFERENCES quotes(id), payload TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS quote_customer_responses (
 id INTEGER PRIMARY KEY AUTOINCREMENT, quote_id TEXT NOT NULL REFERENCES quotes(id),
 decision TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quote_exception_approvals (
 quote_id TEXT PRIMARY KEY REFERENCES quotes(id), status TEXT NOT NULL, payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS intake_duplicate_reviews (
 id TEXT PRIMARY KEY, status TEXT NOT NULL, payload TEXT NOT NULL,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

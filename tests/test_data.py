import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.data.database import _write, initialize
from src.data.importer import import_workbook
from src.data.repositories import _add_inquiry, _save_customer, _save_property, _save_requirement


class DataTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.database = Path(temporary.name) / "test.sqlite"
        initialize(self.database)

    def test_customer_duplicate_foreign_key_and_rollback(self):
        with _write(self.database) as db:
            self.assertEqual(_save_customer(db, "C1", "A", "  Ａ１ ", {}), "C1")
            self.assertEqual(_save_customer(db, "C2", "B", "a1", {}), "C1")
            _save_customer(db, "C1", "Updated", "a1", {})
            _add_inquiry(db, "I1", "manual", "A", customer_id="C1")
            self.assertEqual(_save_requirement(db, "I1", {"budget": None}, "NEEDS_CONFIRMATION"), 1)
        with self.assertRaises(sqlite3.IntegrityError), _write(self.database) as db:
            _add_inquiry(db, "I2", "manual", "new text")
            _add_inquiry(db, "I3", "manual", "new text", customer_id="missing")
        with _write(self.database) as db:
            self.assertEqual(db.execute("SELECT name FROM customers").fetchone()[0], "Updated")
            self.assertEqual(db.execute("SELECT count(*) FROM inquiries").fetchone()[0], 1)

    def test_property_revision_stales_match_and_preserves_quote(self):
        with _write(self.database) as db:
            _add_inquiry(db, "I1", "manual", "sample")
            _save_requirement(db, "I1", {}, "READY")
            _save_property(db, "F1", attributes=dict(location="A", area=100, desks=10,
                                                     space_type="office", status="AVAILABLE"),
                           pricing=dict(rent_min_monthly="10", rent_max_monthly="20",
                                        authority_status="NOT_CONFIGURED", source="test", effective_at="test"),
                           actor="operator", reason="add", expected_version=0)
            db.execute("INSERT INTO match_runs VALUES ('M1','I1',1,1,'0','CURRENT')")
            db.execute("INSERT INTO quotes VALUES ('Q1','I1','F1',1,NULL,'DRAFT','{}')")
            self.assertEqual(_save_property(db, "F1", attributes={"status": "INACTIVE"}, pricing={},
                                            actor="operator", reason="deactivate", expected_version=1), 2)
            self.assertEqual(db.execute("SELECT status FROM match_runs").fetchone()[0], "STALE")
            self.assertEqual(db.execute("SELECT count(*) FROM property_versions").fetchone()[0], 2)
            self.assertEqual(tuple(db.execute("SELECT property_version,snapshot FROM quotes").fetchone()), (1, "{}"))
            self.assertEqual(db.execute("SELECT version FROM property_pricing_profiles").fetchone()[0], 1)
            with self.assertRaises(ValueError):
                _save_property(db, "F1", attributes={}, pricing={}, actor="operator",
                               reason="conflict", expected_version=1)
        with self.assertRaises(sqlite3.IntegrityError), _write(self.database) as db:
            db.execute("UPDATE quotes SET snapshot='[]' WHERE id='Q1'")

    @unittest.skipUnless(os.environ.get("D01_WORKBOOK"), "Set D01_WORKBOOK to verify the supplied workbook")
    def test_actual_d01_repeat_and_archive(self):
        workbook = Path(os.environ["D01_WORKBOOK"])
        result = import_workbook(workbook, self.database)
        self.assertEqual(result["workbook_actual_property_count"], 8)
        self.assertEqual(result["inquiries"], 8)
        self.assertEqual(result["rules"], 6)
        self.assertTrue(result["count_mismatch"])
        self.assertEqual(result["duplicates"], {"L03": "L01"})
        self.assertTrue(import_workbook(workbook, self.database)["already_imported"])
        with _write(self.database) as db:
            for table, count in (("properties", 8), ("inquiries", 8), ("benefit_catalog", 4),
                                 ("import_batches", 1), ("requirements", 0)):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], count)
            self.assertEqual(db.execute("SELECT workbook FROM import_batches").fetchone()[0], workbook.read_bytes())
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])



from src.contracts import (
    ApprovalRecord, CustomerRecord, InquiryRecord, MatchRun, PricingCalculation,
    PropertyFilters, QuoteRecord, QuoteSnapshot, RequirementProfile,
)
from src.data.repositories import (
    SQLiteApprovalRepository, SQLiteCustomerRepository, SQLiteInquiryRepository,
    SQLiteMatchRepository, SQLitePropertyRepository, SQLiteQuoteRepository,
    _deactivate_property, _inventory_version, _load_d01_rules, _load_pricing, _load_requirement,
    _store_requirement, _update_customer,
)


@unittest.skipUnless(os.environ.get("D01_WORKBOOK"), "Set D01_WORKBOOK to verify the supplied workbook")
class ContractRepositoryTests(unittest.TestCase):
    def test_repository_workflow_against_d01(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "test.sqlite"
            import_workbook(os.environ["D01_WORKBOOK"], database)
            properties = SQLitePropertyRepository(database)
            inquiries = SQLiteInquiryRepository(database)
            customers = SQLiteCustomerRepository(database)
            matches = SQLiteMatchRepository(database)
            quotes = SQLiteQuoteRepository(database)
            approvals = SQLiteApprovalRepository(database)

            self.assertEqual(len(properties.list()), 8)
            self.assertEqual([p.property_code for p in properties.list(PropertyFilters(industry="总部办公"))], ["F05"])
            duplicate = inquiries.get("L03")
            self.assertEqual(duplicate.duplicate_of_inquiry_id, "L01")
            self.assertEqual(inquiries.find_by_hash(duplicate.normalized_hash).inquiry_id, "L01")
            customer = customers.create_or_get(CustomerRecord(
                customer_id="X", company_name="A", contact_name="B", contact_channel="C",
            ))
            self.assertEqual(customers.create_or_get(customer.model_copy(update={"customer_id": "Y"})), customer)
            self.assertEqual(_update_customer(database, customer.model_copy(update={"notes": "updated"})).notes, "updated")
            inquiries.create(InquiryRecord(inquiry_id="I", customer_id="X", raw_text="sample", normalized_hash="hash"))
            profile = RequirementProfile(inquiry_id="I", budget_monthly="20000")
            _store_requirement(database, profile, "READY")
            self.assertEqual(_load_requirement(database, "I"), profile)

            prop = properties.get("F05")
            pricing = _load_pricing(database, prop.property_id)
            rules, benefits = _load_d01_rules(database)
            self.assertEqual([str(rule.discount_rate) for rule in rules.lease_discount_rules], ["1.00", "0.95", "0.90"])
            self.assertEqual(len(benefits), 4)
            inventory = _inventory_version(database)
            run = matches.save(MatchRun(run_id="M", inquiry_id="I",
                                         requirement_version=1, inventory_version=inventory))
            self.assertEqual(run.status, "CURRENT")
            quote = QuoteRecord(
                quote_id="Q", inquiry_id="I", property_id=prop.property_id, status="PENDING_APPROVAL",
                pricing=PricingCalculation(property_id=prop.property_id, rent_min_monthly=pricing.rent_min_monthly,
                                           rent_max_monthly=pricing.rent_max_monthly, base_rent_monthly="27300",
                                           lease_months=36),
                snapshot=QuoteSnapshot(property_snapshot=prop.model_dump(mode="json"),
                                       pricing_snapshot=pricing.model_dump(mode="json"),
                                       pricing_rules_snapshot=rules.model_dump(mode="json"),
                                       requirement_snapshot=profile.model_dump(mode="json"),
                                       inventory_version=inventory, pricing_rule_version=rules.version,
                                       requirement_version=profile.requirement_version),
            )
            quotes.save(quote)
            approval = ApprovalRecord(approval_id="A", quote_id="Q", status="PENDING")
            approvals.save(approval)
            self.assertEqual(approvals.get("A"), approval)
            updated = properties.upsert(prop.model_copy(update={"features": {"parking": 3}}), pricing, "Add parking")
            self.assertEqual(updated.version, prop.version + 1)
            self.assertEqual(properties.get("F05").features, {"parking": 3})
            self.assertEqual(_load_pricing(database, prop.property_id), pricing)
            self.assertEqual(matches.save(run.model_copy(update={"run_id": "M2"})).status, "STALE")
            self.assertEqual(quotes.get("Q"), quote)
            quote.status = "APPROVED"
            self.assertEqual(quotes.save(quote), quotes.get("Q"))
            self.assertEqual(_deactivate_property(properties, "F05", "Unavailable").status, "INACTIVE")
            self.assertEqual(len(properties.list()), 7)
            with _write(database) as db:
                self.assertEqual(db.execute("SELECT status FROM match_runs WHERE id='M'").fetchone()[0], "STALE")
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])


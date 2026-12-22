from __future__ import annotations

import csv
import json
import sys
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dealer_agent_protocol_reference import Gateway
from dealer_agent_protocol_reference.adapters import DealerComCsvAdapter
from dealer_agent_protocol_reference.errors import GatewayError
from dealer_agent_protocol_reference.pricing import build_total

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages/dealer-agent-client-python/src"))
from dealer_agent_client import total_presentation  # noqa: E402

TOOL = "dealeragent.pricing.get_disclosure"
OUTPUT = "pricing.schema.json#/$defs/pricingDisclosure"
FEE = {"included_in_advertised_price": False, "amount": {"amount_minor": 89900, "currency": "USD"}}
PRICE = {"amount": {"amount_minor": 3199500, "currency": "USD"}, "includes_required_dealer_charges": False}
CSV = """VIN,StockNumber,Year,Make,Model,NewUsed,VDPUrl,LastUpdated,Price,Status
1HGBH41JXMN109186,N26001,2026,Example,Northstar,N,https://dealer.example/N26001,2026-09-02T14:00:00Z,"$31,995.00",In Stock
"""


class PricingTotalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 9, 1, 14, 0, tzinfo=timezone.utc)
        self.gateway = Gateway(now=self.now, cursor_secret=b"deterministic-conformance-secret")
        self.arguments = {
            "organization_id": "org.example-motors",
            "rooftop_id": "roof.downtown",
            "vehicle_id": "veh.2026-001",
        }
        self.disclosure = self.gateway.call_tool(TOOL, self.arguments)

    def test_included_fee_is_not_counted_twice_and_rebate_is_not_deducted(self) -> None:
        self.assertEqual(
            {"status": "complete", "amount": self.disclosure["advertised_price"]["amount"]},
            self.disclosure["total_before_government_charges"],
        )

    def test_additional_fee_is_added(self) -> None:
        self.assertEqual(3289400, build_total(PRICE, [FEE], dealer_attests_complete=True)["amount"]["amount_minor"])

    def test_no_amount_without_dealer_attestation(self) -> None:
        total = build_total(PRICE, [FEE], dealer_attests_complete=False)
        self.assertEqual("incomplete", total["status"])
        self.assertNotIn("amount", total)

    def test_contradictory_or_mixed_currency_parts_are_rejected(self) -> None:
        cad = {**FEE, "amount": {"amount_minor": 1, "currency": "CAD"}}
        inclusive = {**PRICE, "includes_required_dealer_charges": True}
        for price, charges in ((PRICE, []), (inclusive, [FEE]), (PRICE, [cad])):
            with self.subTest(charges=charges), self.assertRaises(ValueError):
                build_total(price, charges, dealer_attests_complete=True)

    def test_gateway_refuses_to_publish_a_total_that_does_not_add_up(self) -> None:
        self.gateway.data["pricing"]["veh.2026-001"]["total_before_government_charges"]["amount"]["amount_minor"] -= 50000
        with self.assertRaises(GatewayError) as caught:
            self.gateway.call_tool(TOOL, self.arguments)
        self.assertEqual("dealeragent.internal", caught.exception.code)

    def test_stale_prices_never_carry_a_total(self) -> None:
        stale = [item for item in self.gateway.data["pricing"].values() if item["freshness"]["state"] == "stale"]
        self.assertTrue(stale)
        for disclosure in stale:
            self.assertEqual("incomplete", disclosure["total_before_government_charges"]["status"])
            self.assertNotIn("amount", disclosure["total_before_government_charges"])

    def test_schema_rejects_ambiguous_totals_but_total_stays_optional(self) -> None:
        amount = {"amount_minor": 1, "currency": "USD"}
        record = deepcopy(self.disclosure)
        del record["total_before_government_charges"]
        self.gateway.schemas.validate(OUTPUT, record)
        for bad in (
            {"status": "complete"},
            {"status": "incomplete"},
            {"status": "incomplete", "incomplete_reason": "x", "amount": amount},
            {"status": "complete", "incomplete_reason": "x", "amount": amount},
        ):
            record["total_before_government_charges"] = bad
            with self.subTest(bad=bad), self.assertRaises(GatewayError):
                self.gateway.schemas.validate(OUTPUT, record)

    def test_client_checks_the_total_before_showing_it(self) -> None:
        shown = total_presentation(self.disclosure, self.now)
        self.assertTrue(shown.may_present_total)
        self.assertIn("before taxes and government charges", shown.label)
        wrong = deepcopy(self.disclosure)
        wrong["total_before_government_charges"]["amount"]["amount_minor"] -= 1
        self.assertFalse(total_presentation(wrong, self.now).may_present_total)
        self.assertFalse(total_presentation(self.disclosure, self.now + timedelta(days=1)).may_present_total)
        absent = {key: value for key, value in self.disclosure.items() if key != "total_before_government_charges"}
        self.assertFalse(total_presentation(absent, self.now).may_present_total)

    def test_csv_total_requires_attestation_and_complete_charge_facts(self) -> None:
        fee = {"label": "Documentation fee", "amount_minor": 89900, "included_in_advertised_price": False}
        plain = DealerComCsvAdapter("o", "r", required_dealer_charges=[fee]).convert(CSV)[0]
        self.assertEqual("", plain["total_before_government_charges_minor"])
        attested = DealerComCsvAdapter(
            "o", "r", required_dealer_charges=[fee], dealer_attests_charges_complete=True
        ).convert(CSV)[0]
        self.assertEqual("3289400", attested["total_before_government_charges_minor"])
        with self.assertRaises(ValueError):
            DealerComCsvAdapter(
                "o", "r", required_dealer_charges=[{"label": "Fee", "amount_minor": 1}], dealer_attests_charges_complete=True
            )

    def test_example_feed_totals_match_their_parts(self) -> None:
        with (ROOT / "spec/v0.1/examples/csv/example-inventory.csv").open(encoding="utf-8", newline="") as handle:
            rows = [row for row in csv.DictReader(handle) if row["total_before_government_charges_minor"]]
        self.assertTrue(rows)
        for row in rows:
            extra = sum(
                charge["amount_minor"]
                for charge in json.loads(row["required_dealer_charges_json"])
                if not charge["included_in_advertised_price"]
            )
            self.assertEqual(int(row["advertised_price_minor"]) + extra, int(row["total_before_government_charges_minor"]))


if __name__ == "__main__":
    unittest.main()

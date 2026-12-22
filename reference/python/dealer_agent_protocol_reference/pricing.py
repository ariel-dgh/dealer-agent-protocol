"""Build and check the dealer-attested total before government charges."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional


def _disclosed_sum(advertised_price: Mapping[str, Any], charges: List[Mapping[str, Any]]) -> Dict[str, Any]:
    base = advertised_price["amount"]
    additional = [charge for charge in charges if not charge["included_in_advertised_price"]]
    if any(charge["amount"]["currency"] != base["currency"] for charge in additional):
        raise ValueError("dealer charges and advertised price use different currencies")
    if advertised_price["includes_required_dealer_charges"] and additional:
        raise ValueError("advertised price claims to include charges that are itemized as additional")
    if not advertised_price["includes_required_dealer_charges"] and not additional:
        raise ValueError("advertised price excludes required charges but none are itemized as additional")
    return {
        "amount_minor": base["amount_minor"] + sum(charge["amount"]["amount_minor"] for charge in additional),
        "currency": base["currency"],
    }


def build_total(
    advertised_price: Mapping[str, Any],
    charges: List[Mapping[str, Any]],
    *,
    dealer_attests_complete: bool,
    incomplete_reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Return a complete total only when the dealer attests that nothing is missing."""
    if not dealer_attests_complete:
        return {
            "status": "incomplete",
            "incomplete_reason": incomplete_reason or "The dealer has not confirmed that every required charge is listed.",
        }
    return {"status": "complete", "amount": _disclosed_sum(advertised_price, charges)}


def check_total(disclosure: Mapping[str, Any]) -> None:
    """Raise ValueError when a published complete total does not match its parts."""
    total = disclosure.get("total_before_government_charges")
    if not total or total["status"] != "complete":
        return
    expected = _disclosed_sum(disclosure["advertised_price"], disclosure["required_dealer_charges"])
    if total["amount"] != expected:
        raise ValueError("total before government charges does not equal its itemized parts")

"""San Jose tax, taxable bookstore delivery, and the strict over-$30 offer."""
from decimal import Decimal
import json
from unittest.mock import MagicMock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

import pytest

from app import commerce, sales_tax
from app.db import get_db
from commerce_helpers import checkout_form, execute, post_form, scalar
from conftest import sign_in
from tax_helpers import tax_response


@pytest.mark.parametrize("subtotal,kind,shipping,tax,total", [
    ("0.05", "pickup", "0.00", "0.01", "0.06"),
    ("12.50", "pickup", "0.00", "1.25", "13.75"),
    ("12.50", "delivery", "10.00", "2.25", "24.75"),
    ("29.99", "delivery", "10.00", "4.00", "43.99"),
    ("30.00", "delivery", "10.00", "4.00", "44.00"),
    ("30.01", "delivery", "0.00", "3.00", "33.01"),
    ("31.00", "delivery", "0.00", "3.10", "34.10"),
    ("60.02", "delivery", "0.00", "6.00", "66.02"),
    ("30.00", "pickup", "0.00", "3.00", "33.00"),
])
def test_default_san_jose_prices_and_exact_threshold(app, subtotal, kind, shipping, tax, total):
    with app.app_context():
        result = commerce.totals_for({"subtotal": Decimal(subtotal)}, kind)
    assert result["tax_rate"] == Decimal("0.10")
    assert result["shipping_cost"] == Decimal(shipping)
    assert result["tax_amount"] == Decimal(tax) and result["total_cost"] == Decimal(total)
    assert result["taxable_delivery"] == (kind == "delivery" and Decimal(shipping) > 0)


@pytest.mark.parametrize("price,shipping,tax,total", [
    ("29.99", "10.00", "4.00", "43.99"),
    ("30.00", "10.00", "4.00", "44.00"),
    ("30.01", "0.00", "3.00", "33.01"),
])
def test_real_checkout_persists_the_delivery_offer_and_tax_snapshot(client, database, price, shipping, tax, total):
    execute(database, "UPDATE Books SET price=? WHERE book_id=1", (price,))
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    form = checkout_form(client, "delivery")
    response = client.post("/checkout/", data=form)
    assert response.status_code == 302
    assert Decimal(str(scalar(database, "SELECT shipping_cost FROM Orders"))) == Decimal(shipping)
    assert Decimal(str(scalar(database, "SELECT tax_amount FROM Orders"))) == Decimal(tax)
    assert Decimal(str(scalar(database, "SELECT total_cost FROM Orders"))) == Decimal(total)
    assert Decimal(str(scalar(database, "SELECT tax_rate FROM Orders"))) == Decimal("0.10")
    assert scalar(database, "SELECT tax_jurisdiction FROM Orders") == "San Jose, CA"
    receipt = client.get(response.location)
    assert receipt.status_code == 200 and "10.00%" in receipt.text and "$" + total in receipt.text


def test_checkout_shows_both_server_calculated_totals_and_the_free_delivery_rule(client):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    response = client.get("/checkout/")
    assert "$13.75 total" in response.text and "$24.75 total" in response.text
    assert "over $30.00 before tax" in response.text and "paid bookstore delivery" in response.text
    assert 'name="delivery_city" value="San Jose"' in response.text
    assert 'name="delivery_state" value="CA"' in response.text


@pytest.mark.parametrize("field,value", [
    ("delivery_city", "Santa Clara"), ("delivery_city", ""),
    ("delivery_state", "NY"), ("delivery_state", ""),
    ("delivery_zip", ""), ("delivery_zip", "9511"), ("delivery_zip", "951123"),
    ("delivery_zip", "abcde"), ("delivery_zip", "９５１１２"),
])
def test_invalid_delivery_location_never_reaches_the_lookup(client, app, database, field, value):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    form = checkout_form(client, "delivery", **{field: value})
    lookup = MagicMock(side_effect=AssertionError("Lookup must not be called"))
    app.config["DELIVERY_TAX_LOOKUP"] = lookup
    assert client.post("/checkout/", data=form).status_code == 400
    lookup.assert_not_called()
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 0
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20


def test_pickup_does_not_require_delivery_fields_or_a_network_lookup(client, app):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    form = checkout_form(client)
    for name in ("delivery_city", "delivery_state", "delivery_zip", "fulfillment_address"):
        del form[name]
    app.config["DELIVERY_TAX_LOOKUP"] = MagicMock(side_effect=AssertionError("No pickup lookup"))
    assert client.post("/checkout/", data=form).status_code == 302


def test_delivery_lookup_happens_without_an_open_inventory_transaction(client, app):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    form = checkout_form(client, "delivery")
    called = []
    def lookup(address, city, zipcode):
        assert not get_db().in_transaction
        called.append(address)
        return tax_response(address, zipcode)
    app.config["DELIVERY_TAX_LOOKUP"] = lookup
    assert client.post("/checkout/", data=form).status_code == 302 and called == ["22 Reader Lane"]


def test_duplicate_delivery_retry_returns_original_receipt_during_lookup_outage(client, app, database):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    form = checkout_form(client, "delivery")
    first = client.post("/checkout/", data=form)
    assert first.status_code == 302
    app.config["DELIVERY_TAX_LOOKUP"] = MagicMock(side_effect=AssertionError("Completed retry must not call CDTFA"))
    repeated = client.post("/checkout/", data=form)
    assert repeated.status_code == 302 and repeated.location == first.location
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 1
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 19


@pytest.mark.parametrize("setting,value", [("FREE_DELIVERY_OVER", "31.00"), ("DELIVERY_TAXABLE", False)])
def test_pricing_policy_changes_invalidate_an_open_quote(client, app, database, setting, value):
    execute(database, "UPDATE Books SET price=30.01 WHERE book_id=1")
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    form = checkout_form(client, "delivery")
    app.config[setting] = value
    assert client.post("/checkout/", data=form).status_code == 409
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 0


def test_historical_receipt_keeps_its_original_tax_rate_and_amounts(client, app, database):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    placed = client.post("/checkout/", data=checkout_form(client, "delivery"))
    assert placed.status_code == 302
    app.config.update(CHECKOUT_TAX_RATE="0.50", DELIVERY_FEE="50.00", FREE_DELIVERY_OVER="100.00")
    response = client.get(placed.location)
    assert "10.00%" in response.text and "$24.75" in response.text
    assert "50.00%" not in response.text


@pytest.mark.parametrize("setting,value", [("FREE_DELIVERY_OVER", "NaN"), ("FREE_DELIVERY_OVER", "-1"),
                                          ("FREE_DELIVERY_OVER", "100000000"), ("DELIVERY_TAXABLE", "false"),
                                          ("CHECKOUT_TAX_RATE", "0.123456")])
def test_invalid_pricing_configuration_fails_safely(client, app, setting, value):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    app.config[setting] = value
    assert client.get("/checkout/").status_code == 503


def delivery_values():
    return dict(fulfillment_address="1 Washington Sq", delivery_city="San Jose", delivery_zip="95192")


def test_cdtfa_address_lookup_uses_a_fixed_https_host_and_encodes_customer_input(monkeypatch):
    response = MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps(tax_response(), default=str).encode()
    opener = MagicMock(return_value=response)
    monkeypatch.setattr(sales_tax, "urlopen", opener)
    result = sales_tax.lookup_address("1 Main & 2nd #4", "San Jose", "95192")
    request = opener.call_args.args[0]
    url = urlparse(request.full_url)
    assert url.scheme == "https" and url.netloc == "services.maps.cdtfa.ca.gov"
    assert parse_qs(url.query) == {"address": ["1 Main & 2nd #4"], "city": ["San Jose"], "zip": ["95192"]}
    assert opener.call_args.kwargs["timeout"] == 6 and result["taxRateInfo"]


@pytest.mark.parametrize("error,status", [(TimeoutError(), 503), (URLError("private network details"), 503),
    (HTTPError("https://example.test", 400, "bad address", {}, None), 400),
    (HTTPError("https://example.test", 503, "unavailable", {}, None), 503)])
def test_cdtfa_http_failures_are_translated_to_safe_messages(monkeypatch, error, status):
    monkeypatch.setattr(sales_tax, "urlopen", MagicMock(side_effect=error))
    with pytest.raises(sales_tax.TaxAddressError) as caught:
        sales_tax.lookup_address("1 Washington Sq", "San Jose", "95192")
    assert caught.value.status == status and "private network details" not in caught.value.message


@pytest.mark.parametrize("data", [b"not JSON", b"", b"x" * 65537])
def test_invalid_or_oversized_cdtfa_responses_are_rejected(monkeypatch, data):
    response = MagicMock()
    response.__enter__.return_value.read.return_value = data
    monkeypatch.setattr(sales_tax, "urlopen", MagicMock(return_value=response))
    with pytest.raises(sales_tax.TaxAddressError) as caught:
        sales_tax.lookup_address("1 Washington Sq", "San Jose", "95192")
    assert caught.value.status == 503


@pytest.mark.parametrize("kind,status", [("other_city", 400), ("low_confidence", 400), ("bad_match", 400),
    ("wrong_zip", 400), ("no_results", 400), ("boundary", 400), ("rate_changed", 503),
    ("nan_rate", 503), ("bad_payload", 503)])
def test_delivery_requires_a_precise_san_jose_result_at_the_configured_rate(app, kind, status):
    payload = tax_response()
    if kind == "other_city":
        payload["taxRateInfo"][0].update(city="SANTA CLARA", jurisdiction="SANTA CLARA")
    elif kind == "low_confidence": payload["geocodeInfo"]["confidence"] = "Low"
    elif kind == "bad_match": payload["geocodeInfo"]["matchCodes"] = ["Partial"]
    elif kind == "wrong_zip": payload["geocodeInfo"]["formattedAddress"] = "1 Washington Sq, San Jose, CA 95112"
    elif kind == "no_results": payload["taxRateInfo"] = []
    elif kind == "boundary":
        payload["taxRateInfo"].append(dict(payload["taxRateInfo"][0], rate=Decimal("0.0975")))
    elif kind == "rate_changed": payload["taxRateInfo"][0]["rate"] = "0.1025"
    elif kind == "nan_rate": payload["taxRateInfo"][0]["rate"] = "NaN"
    else: payload = None
    app.config["DELIVERY_TAX_LOOKUP"] = lambda *args: payload
    with app.app_context(), pytest.raises(sales_tax.TaxAddressError) as caught:
        sales_tax.verify_delivery(delivery_values(), Decimal("0.10"))
    assert caught.value.status == status


def test_equivalent_san_jose_tax_areas_are_accepted(app):
    payload = tax_response()
    payload["taxRateInfo"].append(dict(payload["taxRateInfo"][0], tac="another-area"))
    app.config["DELIVERY_TAX_LOOKUP"] = lambda *args: payload
    with app.app_context():
        assert sales_tax.verify_delivery(delivery_values(), Decimal("0.10")) == "San Jose, CA"


@pytest.mark.parametrize("outcome,status", [("outage", 503), ("outside", 400), ("new_rate", 503)])
def test_failed_delivery_verification_keeps_the_cart_and_every_database_record(client, app, database, outcome, status):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    form = checkout_form(client, "delivery")
    def lookup(address, city, zipcode):
        if outcome == "outage":
            raise sales_tax.TaxAddressError("Verification is unavailable. Choose pickup or retry.", 503)
        return tax_response(address, zipcode, rate="0.1025" if outcome == "new_rate" else "0.10",
                            city="SANTA CLARA" if outcome == "outside" else "SAN JOSE")
    app.config["DELIVERY_TAX_LOOKUP"] = lookup
    response = client.post("/checkout/", data=form)
    assert response.status_code == status and "pickup" in response.text.lower()
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 0
    assert scalar(database, "SELECT COUNT(*) FROM OrderLine") == 0
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20
    assert scalar(database, "SELECT quantity FROM CartItems WHERE member_id=1") == 1


def test_invalid_quote_is_rejected_before_sending_an_address_to_cdtfa(client, app):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    data = checkout_form(client, "delivery", quote_token="tampered")
    lookup = MagicMock(side_effect=AssertionError("Invalid quote must not call lookup"))
    app.config["DELIVERY_TAX_LOOKUP"] = lookup
    assert client.post("/checkout/", data=data).status_code == 409
    lookup.assert_not_called()

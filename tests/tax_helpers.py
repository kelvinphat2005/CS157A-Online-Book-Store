"""Deterministic CDTFA-shaped responses for tests that do not exercise HTTP."""
from decimal import Decimal


def tax_response(address="1 Washington Sq", zipcode="95192", rate="0.10", city="SAN JOSE"):
    return {
        "taxRateInfo": [{"rate": Decimal(str(rate)), "jurisdiction": city, "city": city,
                         "county": "SANTA CLARA", "tac": "43060D260000"}],
        "geocodeInfo": {"matchCodes": ["Good"], "confidence": "High", "calcMethod": "Rooftop",
                        "formattedAddress": f"{address}, San Jose, CA {zipcode}"},
    }


def install_tax_lookup(app):
    app.config["DELIVERY_TAX_LOOKUP"] = lambda address, city, zipcode: tax_response(
        address, zipcode, app.config["CHECKOUT_TAX_RATE"])

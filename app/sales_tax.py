#verify san jose delivery addresses against the configured tax rate
from decimal import Decimal, InvalidOperation
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from flask import current_app

LOOKUP_URL = "https://services.maps.cdtfa.ca.gov/api/taxrate/GetRateByAddress"


class TaxAddressError(Exception):
    def __init__(self, message, status=400, field="fulfillment_address"):
        super().__init__(message)
        self.message, self.status, self.field = message, status, field


#request a bounded address lookup and handle network or response errors
def lookup_address(address, city, zipcode):
    query = urlencode({"address": address, "city": city, "zip": zipcode})
    request = Request(LOOKUP_URL + "?" + query, headers={"User-Agent": "BooksBooksAndBooks/1.0", "Accept": "application/json"})
    try:
        with urlopen(request, timeout=6) as response:
            data = response.read(65537)
        if len(data) > 65536:
            raise ValueError("Oversized tax response")
        return json.loads(data, parse_float=Decimal)
    except HTTPError as error:
        if error.code == 400:
            raise TaxAddressError("We couldn't verify that street address. Check the street and ZIP code, or choose pickup.") from None
        raise TaxAddressError("Delivery address verification is temporarily unavailable. Please retry or choose pickup.", 503) from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise TaxAddressError("Delivery address verification is temporarily unavailable. Please retry or choose pickup.", 503) from None


#require a precise san jose address match and the expected tax rate
def verify_delivery(values, expected_rate):
    #tests replace this lookup with a fixed response
    lookup = current_app.config.get("DELIVERY_TAX_LOOKUP") or lookup_address
    result = lookup(values["fulfillment_address"], values["delivery_city"], values["delivery_zip"])
    try:
        info = result["geocodeInfo"]
        areas = result["taxRateInfo"]
        if not areas or info.get("confidence") != "High" or "Good" not in info.get("matchCodes", []):
            raise TaxAddressError("That address could not be verified precisely. Check it or choose pickup.")
        matched_zip = re.search(r"\b([0-9]{5})(?:-[0-9]{4})?$", info.get("formattedAddress", "").strip())
        if not matched_zip or matched_zip.group(1) != values["delivery_zip"]:
            raise TaxAddressError("Check the ZIP code; it does not match the verified street address.", field="delivery_zip")
        #check every returned jurisdiction so boundary addresses cannot bypass the delivery area
        rates = set()
        for area in areas:
            if (area.get("jurisdiction", "").strip().upper() != "SAN JOSE"
                    or area.get("city", "").strip().upper() != "SAN JOSE"
                    or area.get("county", "").strip().upper() != "SANTA CLARA"):
                raise TaxAddressError("Delivery is available only within the City of San Jose. Choose a San Jose address or pickup.")
            rate = Decimal(str(area["rate"]))
            if not rate.is_finite() or not 0 <= rate <= 1:
                raise ValueError("Invalid rate")
            rates.add(rate)
        if len(rates) != 1:
            raise TaxAddressError("The address is near a tax boundary. Check the address or choose pickup.")
        if rates.pop() != expected_rate:
            raise TaxAddressError("The current tax rate needs to be updated before delivery checkout. Please contact the bookstore.", 503)
    except TaxAddressError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation):
        raise TaxAddressError("Delivery address verification is temporarily unavailable. Please retry or choose pickup.", 503) from None
    return "San Jose, CA"

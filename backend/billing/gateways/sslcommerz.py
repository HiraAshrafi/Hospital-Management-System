"""
SSLCommerz (Bangladesh) hosted payment page: cards, bKash, Nagad, Rocket, internet banking.

Flow: the backend opens a session (store credentials never leave the server) and sends the browser to the
gateway page. SSLCommerz then calls our IPN endpoint server-to-server and redirects the browser back. A payment
is only marked paid after we confirm it with SSLCommerz's validation API (and the amount, currency and our
transaction id all match), so a forged redirect or IPN can't mark an invoice paid.

Settings (.env): SSLCOMMERZ_STORE_ID, SSLCOMMERZ_STORE_PASSWORD, SSLCOMMERZ_SANDBOX (True for testing),
PUBLIC_API_URL (this backend as the gateway can reach it), FRONTEND_URL (where to send the browser back).
"""
import hashlib
import json
import urllib.parse
import urllib.request

from django.conf import settings

SANDBOX_BASE = "https://sandbox.sslcommerz.com"
LIVE_BASE = "https://securepay.sslcommerz.com"
TIMEOUT = 20


class GatewayError(Exception):
    pass


def is_configured() -> bool:
    return bool(settings.SSLCOMMERZ_STORE_ID and settings.SSLCOMMERZ_STORE_PASSWORD)


def _base() -> str:
    return SANDBOX_BASE if settings.SSLCOMMERZ_SANDBOX else LIVE_BASE


def _post(url, data: dict) -> dict:
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as res:  # noqa: S310 - fixed https gateway URL
        return json.loads(res.read().decode())


def _get(url, params: dict) -> dict:
    with urllib.request.urlopen(f"{url}?{urllib.parse.urlencode(params)}", timeout=TIMEOUT) as res:  # noqa: S310
        return json.loads(res.read().decode())


def create_session(*, tran_id, amount, invoice, customer) -> str:
    """Open a payment session and return the gateway page URL for the browser."""
    if not is_configured():
        raise GatewayError("Online payment is not set up. Add SSLCommerz store credentials to backend/.env.")
    api = settings.PUBLIC_API_URL.rstrip("/")
    data = {
        "store_id": settings.SSLCOMMERZ_STORE_ID,
        "store_passwd": settings.SSLCOMMERZ_STORE_PASSWORD,
        "total_amount": f"{amount:.2f}",
        "currency": "BDT",
        "tran_id": tran_id,
        "success_url": f"{api}/payments/sslcommerz/return/success/",
        "fail_url": f"{api}/payments/sslcommerz/return/fail/",
        "cancel_url": f"{api}/payments/sslcommerz/return/cancel/",
        "ipn_url": f"{api}/payments/sslcommerz/ipn/",
        "cus_name": customer.get("name") or "Patient",
        "cus_email": customer.get("email") or "no-email@example.com",
        "cus_phone": customer.get("phone") or "01700000000",
        "cus_add1": customer.get("address") or "N/A",
        "cus_city": customer.get("city") or "Dhaka",
        "cus_country": "Bangladesh",
        "shipping_method": "NO",
        "num_of_item": 1,
        "product_name": f"Hospital invoice {invoice}",
        "product_category": "Healthcare",
        "product_profile": "non-physical-goods",
        "value_a": str(invoice),
    }
    try:
        res = _post(f"{_base()}/gwprocess/v4/api.php", data)
    except Exception as exc:  # network / JSON errors
        raise GatewayError(f"Could not reach SSLCommerz: {exc}") from exc
    if res.get("status") != "SUCCESS" or not res.get("GatewayPageURL"):
        raise GatewayError(res.get("failedreason") or "SSLCommerz refused the payment session.")
    return res["GatewayPageURL"]


def validate(val_id: str) -> dict:
    """Ask SSLCommerz whether this payment is genuine. Returns its record; status is VALID or VALIDATED when paid."""
    if not is_configured():
        raise GatewayError("SSLCommerz is not configured.")
    try:
        return _get(f"{_base()}/validator/api/validationserverAPI.php", {
            "val_id": val_id, "store_id": settings.SSLCOMMERZ_STORE_ID,
            "store_passwd": settings.SSLCOMMERZ_STORE_PASSWORD, "format": "json", "v": 1,
        })
    except Exception as exc:
        raise GatewayError(f"Could not validate with SSLCommerz: {exc}") from exc


def verify_signature(data: dict) -> bool:
    """Check verify_sign on IPN/redirect data (md5 over the listed keys plus md5 of the store password)."""
    keys = [k for k in str(data.get("verify_key", "")).split(",") if k]
    sign = data.get("verify_sign")
    if not keys or not sign:
        return False
    fields = {k: data.get(k, "") for k in keys}
    fields["store_passwd"] = hashlib.md5(settings.SSLCOMMERZ_STORE_PASSWORD.encode()).hexdigest()  # noqa: S324 - gateway spec
    message = "&".join(f"{k}={fields[k]}" for k in sorted(fields))
    return hashlib.md5(message.encode()).hexdigest() == sign  # noqa: S324 - gateway spec

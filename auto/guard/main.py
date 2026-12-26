"""Cloud Billing Pub/Sub event -> monthly launch gate. No billing write permissions."""
import base64
import datetime as dt
from decimal import Decimal
import json
import os
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")


def timestamp(value):
    instant = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        raise ValueError("Timestamp needs an offset")
    return instant.astimezone(PACIFIC)


def decision(message, cfg):
    attrs = message.get("attributes", {})
    if (attrs.get("billingAccountId") != cfg["ACCOUNT"] or
            attrs.get("budgetId") != cfg["BUDGET_ID"]):
        return None
    data = json.loads(base64.b64decode(message["data"], validate=True))
    start = timestamp(data["costIntervalStart"])
    published = timestamp(message["publishTime"])
    amount = Decimal(str(data["costAmount"]))
    cap = Decimal(cfg["LIMIT_JPY"])
    if (data.get("currencyCode") != "JPY" or not amount.is_finite() or
            not cap.is_finite() or cap <= 0 or Decimal(str(data["budgetAmount"])) != cap or
            start.day != 1 or start.time() != dt.time() or published < start):
        raise ValueError("Unexpected budget period, amount or currency")
    prefix = cfg["BUDGET_ID"] + "/" + start.strftime("%Y-%m") + "/"
    return prefix, int(published.timestamp()*1000), amount >= cap


def record(bucket, result):
    prefix, published, stop = result
    # A late low-cost message must never reverse a stop.
    if stop:
        bucket.blob(prefix + "stop").upload_from_string('{"stop":true}', content_type="application/json")
    bucket.blob(prefix + "latest").upload_from_string(
        json.dumps({"published": published}), content_type="application/json")


def receive(event):
    from google.cloud import storage
    result = decision(event.data["message"], os.environ)
    if result:
        record(storage.Client().bucket(os.environ["GUARD_BUCKET"]), result)
        print("Launch stop recorded" if result[2] else "Budget notification recorded")


if __name__ != "__main__":
    # Keep pure policy tests independent of the deployment SDK.
    if os.environ.get("FUNCTION_TARGET") == "receive":
        import functions_framework
        receive = functions_framework.cloud_event(receive)

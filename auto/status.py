"""Read-only deployment checks. Never print Cloud Run environment or secret values."""
import datetime as dt
from dataclasses import dataclass
import http.client
import json
import os
import re
import subprocess
from urllib.parse import urlencode
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Deployment:
    target: str
    enabled: str
    zone: str
    concurrency: str
    month: str
    used: int
    cap: int


def read(*args):
    return subprocess.check_output(["gcloud", *args, "--quiet"], text=True)


def object_names(bucket, prefix, token):
    """List one month, including nested names and empty ledgers."""
    query = urlencode({"prefix": prefix, "fields": "items(name),nextPageToken"})
    conn = http.client.HTTPSConnection("storage.googleapis.com", timeout=20)
    try:
        conn.request("GET", f"/storage/v1/b/{bucket}/o?{query}",
                     headers={"Authorization": "Bearer " + token})
        response = conn.getresponse()
        if response.status != 200:
            raise SystemExit(f"Cannot list {bucket} (HTTP {response.status})")
        data = json.load(response)
    finally:
        conn.close()
    # As in the controller, never infer remaining slots from a partial page.
    if data.get("nextPageToken"):
        raise SystemExit(f"Incomplete listing for {bucket}")
    return {obj["name"] for obj in data.get("items", [])}


def check(project, *, now=None, require_free_slot=True):
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project):
        raise SystemExit("Invalid PROJECT")
    now = now or dt.datetime.now(dt.timezone.utc)
    number = read("projects", "describe", project, "--format=value(projectNumber)").strip()
    svc = json.loads(read("run", "services", "describe", "sarm", "--region=us-central1",
                          "--project="+project, "--format=json"))
    cfg = {v["name"]:v.get("value") for v in svc["spec"]["template"]["spec"]["containers"][0]["env"]}
    print("Project:", project, "Enabled:", cfg.get("ENABLED"), "Deadline:", cfg.get("STOP_AT"))
    if (not re.fullmatch(r"[0-9]+", number)
            or cfg.get("PROJECT") != project or cfg.get("SERVICE_URL") != svc["status"]["url"]
            or cfg.get("LEDGER_BUCKET") != "sarm-ledger-"+number
            or cfg.get("GUARD_BUCKET") != "sarm-guard-"+number
            or not re.fullmatch(r"[1-9][0-9]{0,2}",cfg.get("MONTHLY_STARTS",""))
            or not re.fullmatch(r"[a-zA-Z0-9-]+",cfg.get("BUDGET_ID",""))):
        raise SystemExit("Incomplete deployment")
    if dt.datetime.fromisoformat(cfg["STOP_AT"].replace("Z","+00:00")) <= now+dt.timedelta(minutes=30):
        raise SystemExit("Provisioning window closed")
    period = now.astimezone(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m")
    month = now.astimezone(ZoneInfo("Asia/Tokyo")).strftime("%Y-%m")
    token = read("auth", "print-access-token", "--project="+project).strip()
    ledger = cfg["LEDGER_BUCKET"]
    cap = int(cfg["MONTHLY_STARTS"])
    used = object_names(ledger, month + "/", token)
    slots = sum(f"{month}/{i}" in used for i in range(1,cap+1))
    print("Launch slots used (JST):",slots,"/",cap)
    if slots >= cap and require_free_slot:
        raise SystemExit("Monthly slots exhausted")
    guard = cfg["GUARD_BUCKET"]
    prefix = f"{cfg['BUDGET_ID']}/{period}/"
    keys = object_names(guard, prefix, token)
    if prefix+"stop" in keys:
        raise SystemExit("Budget stop")
    if prefix+"latest" not in keys:
        raise SystemExit(f"No billing notification stored for {period} (Pacific time)")
    pulse = json.loads(read("storage", "cat", f"gs://{guard}/{prefix}latest", "--project="+project))
    published = pulse.get("published") if isinstance(pulse, dict) else None
    if type(published) is not int or published <= 0:
        raise SystemExit("Invalid notification timestamp")
    if not -60_000 <= now.timestamp()*1000 - published <= 86_400_000:
        raise SystemExit("Stale notification")
    instant = dt.datetime.fromtimestamp(published/1000, ZoneInfo("America/Los_Angeles"))
    print("Budget signal published (JST):", instant.astimezone(ZoneInfo("Asia/Tokyo")).isoformat())
    if instant.strftime("%Y-%m") != period:
        raise SystemExit("Stale notification")
    print("Budget signal current. No changes made.")
    return Deployment(cfg.get("TARGET", ""), cfg.get("ENABLED", ""), cfg.get("ZONE", ""),
                      cfg.get("MAX_RUNNERS", ""), month, slots, cap)


if __name__ == "__main__":
    check(os.environ["PROJECT"])

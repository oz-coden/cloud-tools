"""Read-only deployment checks. Never print Cloud Run environment or secret values."""
import datetime as dt
import json
import os
import re
import subprocess
from zoneinfo import ZoneInfo


def read(*args):
    return subprocess.check_output(["gcloud", *args, "--quiet"], text=True)


def check(project):
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project):
        raise SystemExit("Invalid PROJECT")
    now = dt.datetime.now(dt.timezone.utc)
    number = read("projects", "describe", project, "--format=value(projectNumber)").strip()
    svc = json.loads(read("run", "services", "describe", "sarm", "--region=us-central1",
                          "--project="+project, "--format=json"))
    cfg = {v["name"]:v.get("value") for v in svc["spec"]["template"]["spec"]["containers"][0]["env"]}
    print("Project:", project, "Enabled:", cfg.get("ENABLED"), "Deadline:", cfg.get("STOP_AT"))
    if (cfg.get("PROJECT") != project or cfg.get("SERVICE_URL") != svc["status"]["url"]
            or cfg.get("LEDGER_BUCKET") != "sarm-ledger-"+number
            or cfg.get("GUARD_BUCKET") != "sarm-guard-"+number
            or not re.fullmatch(r"[1-9][0-9]{0,2}",cfg.get("MONTHLY_STARTS",""))
            or not re.fullmatch(r"[a-zA-Z0-9-]+",cfg.get("BUDGET_ID",""))):
        raise SystemExit("Incomplete deployment")
    if dt.datetime.fromisoformat(cfg["STOP_AT"].replace("Z","+00:00")) <= now+dt.timedelta(minutes=30):
        raise SystemExit("Provisioning window closed")
    period = now.astimezone(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m")
    month = now.astimezone(ZoneInfo("Asia/Tokyo")).strftime("%Y-%m")
    def objects(bucket):
        return set(read("storage","objects","list","--uri","gs://"+bucket,
                        "--project="+project).splitlines())
    ledger = cfg["LEDGER_BUCKET"]
    cap = int(cfg["MONTHLY_STARTS"])
    used = objects(ledger)
    slots = sum(f"gs://{ledger}/{month}/{i}" in used for i in range(1,cap+1))
    print("Launch slots used (JST):",slots,"/",cap)
    if slots >= cap:
        raise SystemExit("Monthly slots exhausted")
    guard = cfg["GUARD_BUCKET"]
    prefix = f"gs://{guard}/{cfg['BUDGET_ID']}/{period}/"
    keys = objects(guard)
    if prefix+"stop" in keys:
        raise SystemExit("Budget stop")
    if prefix+"latest" not in keys:
        raise SystemExit("Waiting for a billing notification")
    pulse = json.loads(read("storage","cat",prefix+"latest","--project="+project))
    instant = dt.datetime.fromtimestamp(pulse["published"]/1000,ZoneInfo("America/Los_Angeles"))
    if instant.strftime("%Y-%m") != period or not -60 <= (now-instant).total_seconds() <= 86400:
        raise SystemExit("Stale notification")
    print("Budget signal current. No changes made.")


if __name__ == "__main__":
    check(os.environ["PROJECT"])

"""Stage one trusted private repository on a new Runner project, without activating it."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

if __package__:
    from .configure_hook import request, token
else:
    from configure_hook import request, token

ROOT = Path(__file__).resolve().parent


def read(*args):
    return subprocess.check_output(["gcloud", *args, "--quiet"], text=True).strip()


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def verify_app(cfg):
    key, secret = Path(cfg["PEM"]), Path(cfg["HOOK_FILE"])
    for path in (key, secret):
        require(path.is_absolute() and path.is_file() and not path.is_symlink()
                and path.stat().st_uid == os.getuid() and not path.stat().st_mode & 0o077,
                "Use an absolute, owner-only regular file for the App key and hook secret")
    require(re.fullmatch(b"[a-f0-9]{64}", secret.read_bytes()), "Unexpected hook file format")
    app_id = int(cfg["APP_ID"])
    headers = {"Authorization": "Bearer " + token(app_id, key),
               "User-Agent": "self-actions-runner-manager", "Accept": "application/vnd.github+json"}
    app = request("api.github.com", "/app", headers)
    require(app["id"] == app_id, "Wrong GitHub App")
    install = request("api.github.com", "/repos/" + cfg["TARGET"] + "/installation", headers)
    require(install.get("app_id") == app_id and not install.get("suspended_at"),
            "Check GitHub App installation")
    permissions = install.get("permissions", {})
    require(permissions.get("administration") == "write" and
            all(permissions.get(p) in ("read","write") for p in ("actions","contents")),
            "Check installed App permissions")
    print("App:", app["slug"], "workflow_job subscription:", "workflow_job" in app.get("events", []))


def billing(project):
    return json.loads(read("billing", "projects", "describe", project, "--format=json"))


def plan(cfg):
    project, guard = cfg["PROJECT"], cfg["GUARD"]
    require(project != guard and all(re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", p)
                                     for p in (project,guard)), "Expected two distinct project IDs")
    require(re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+",cfg["TARGET"]), "Expected owner/repo")
    require(re.fullmatch(r"[1-9][0-9]{0,2}",cfg["MONTHLY_STARTS"])
            and re.fullmatch(r"[1-9][0-9]*",cfg["LIMIT_JPY"])
            and cfg["MAX_RUNNERS"] in ("1","2")
            and cfg["RUNNER_TYPE"] in ("e2-standard-2","e2-standard-4"), "Invalid Runner limits")
    try:
        until = dt.datetime.fromisoformat(cfg["STOP_AT"].replace("Z","+00:00"))
        require(until.tzinfo is not None and until > dt.datetime.now(dt.timezone.utc)+dt.timedelta(minutes=30),
                "Set STOP_AT at least 30 minutes ahead, including a time zone")
    except ValueError:
        raise SystemExit("Invalid STOP_AT")
    for p in (project,guard):
        meta = json.loads(read("projects","describe",p,"--format=json"))
        require(meta.get("projectId")==p and meta.get("lifecycleState",meta.get("state"))=="ACTIVE", "Inactive project")
        print("Project:", p, meta["projectNumber"])
    guard_info, runner_info = billing(guard), billing(project)
    account = guard_info.get("billingAccountName","")
    require(guard_info.get("billingEnabled") is True and
            re.fullmatch(r"billingAccounts/[A-Z0-9-]+",account), "Guard billing unavailable")
    require(runner_info.get("billingAccountName","") in ("",account), "Refusing to switch billing accounts")
    require(runner_info.get("billingEnabled") is False or
            (runner_info.get("billingEnabled") is True and runner_info.get("billingAccountName")==account),
            "Unknown Runner billing state")
    verify_app(cfg)
    return account if not runner_info["billingEnabled"] else None


def provision(cfg, apply, link):
    account = plan(cfg)
    print("Billing:", "link required" if account else "already linked",
          "Target:",cfg["TARGET"], "VM:",cfg["RUNNER_TYPE"], "Concurrency:",cfg["MAX_RUNNERS"],
          "Slots:",cfg["MONTHLY_STARTS"], "Budget JPY:",cfg["LIMIT_JPY"], flush=True)
    if not apply:
        print("Preflight only. No changes made.")
        return
    project = cfg["PROJECT"]
    require(apply == project, "Pass the Runner project ID after --apply")
    if account:
        require(link, "Add --link-from-guard to use the Guard billing account")
        subprocess.run(["gcloud","billing","projects","link",project,
                        "--billing-account="+account.split("/")[1],"--quiet"],
                       check=True,stdout=subprocess.DEVNULL)
        for _ in range(12):
            info = billing(project)
            if info.get("billingEnabled") and info.get("billingAccountName") == account:
                break
            time.sleep(5)
        else:
            raise SystemExit("Billing not ready; retry after propagation")
    for script in ("deploy.sh","budget.sh","guard.sh"):
        print("Staging:",script,flush=True)
        subprocess.run(["bash",str(ROOT/script)],env=cfg,check=True)
    print("Staged. Provisioning is disabled. Check the webhook and run python3 auto/status.py.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply",metavar="RUNNER_PROJECT_ID")
    parser.add_argument("--link-from-guard",action="store_true")
    args = parser.parse_args()
    os.environ["CLOUDSDK_CORE_DISABLE_PROMPTS"] = "1"
    cfg = os.environ.copy()
    for key in ("PROJECT","GUARD","TARGET","APP_ID","PEM","HOOK_FILE","STOP_AT"):
        require(cfg.get(key), "Set "+key)
    for key, value in dict(MONTHLY_STARTS="20",LIMIT_JPY="900",MAX_RUNNERS="1",
                           RUNNER_TYPE="e2-standard-2").items():
        cfg.setdefault(key,value)
    try:
        provision(cfg,args.apply,args.link_from_guard)
    except subprocess.CalledProcessError as err:
        sys.exit(f"{err.cmd[0]} failed ({err.returncode}); later stages were not run")

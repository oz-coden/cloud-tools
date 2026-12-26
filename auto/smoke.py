"""Exercise the two-node matrix on a staged, single-repository deployment."""
import argparse
import base64
import json
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import quote

if __package__:
    from . import status
else:
    import status

WORKFLOW = "runner-check.yml"
TEMPLATE = Path(__file__).resolve().parents[1] / WORKFLOW
ZONE = "us-central1-a"


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def github(repo, path, *args):
    command = ["gh", "api", "--hostname", "github.com", "-H",
               "X-GitHub-Api-Version: 2026-03-10", "repos/" + repo + path, *args]
    return json.loads(subprocess.check_output(command, timeout=45) or b"{}")


def preflight(repo):
    info = github(repo, "")
    require(info["full_name"] == repo and info["private"] is True, "Expected a private repository")
    branch = info["default_branch"]
    workflow = "/actions/workflows/" + WORKFLOW
    require(github(repo, workflow)["state"] == "active", "Workflow disabled")
    file = github(repo, "/contents/.github/workflows/" + WORKFLOW + "?ref=" + quote(branch, safe=""))
    require(base64.b64decode(file["content"]) == TEMPLATE.read_bytes(),
            "Check workflow differs from the local template")
    recent = github(repo, workflow + "/runs?per_page=100")["workflow_runs"]
    require(all(run["status"] == "completed" for run in recent), "Another check is pending")
    return info["id"], branch


def resources(project):
    found = []
    for kind in ("instances", "disks"):
        result = subprocess.run(["gcloud", "compute", kind, "list", "--project=" + project,
                                 "--zones=" + ZONE, "--format=json(name)", "--quiet"],
                                capture_output=True, check=True, timeout=45, text=True)
        require(not re.search(r"WARNING|ERROR", result.stderr, re.I),
                f"Cannot verify {kind}: check gcloud warnings")
        found.extend(kind + "/" + row["name"] for row in json.loads(result.stdout)
                     if row["name"].startswith("sarm-auto-"))
    return found


def configure(project, enabled, cap):
    values = f"ENABLED={str(enabled).lower()},MONTHLY_STARTS={cap}"
    print("Updating", values, flush=True)
    subprocess.run(["gcloud", "run", "services", "update", "sarm", "--region=us-central1",
                    "--project=" + project, "--update-env-vars=" + values, "--quiet"],
                   check=True, stdout=subprocess.DEVNULL)


def test_run(repo, repo_id, branch):
    result = github(repo, "/actions/workflows/" + WORKFLOW + "/dispatches",
                    "-X", "POST", "-f", "ref=" + branch)
    run_id = result.get("workflow_run_id")
    require(type(run_id) is int and run_id > 0, "Missing run ID. Inspect Actions before retrying.")
    print(f"https://github.com/{repo}/actions/runs/{run_id}", flush=True)
    path = "/actions/runs/" + str(run_id)
    started = time.monotonic()
    last = None
    while True:
        time.sleep(10)
        run = github(repo, path)
        require(run["run_attempt"] == 1, "Unexpected rerun")
        jobs = github(repo, path + "/jobs")["jobs"]
        rows = sorted((j["name"], j.get("conclusion") or j["status"], j.get("runner_name") or "-")
                      for j in jobs)
        if rows != last:
            print("Jobs:", rows, flush=True)
            last = rows
        if run["status"] == "completed":
            break
        elapsed = time.monotonic() - started
        unassigned = len(jobs) < 2 or any(not j.get("runner_name") for j in jobs)
        if elapsed > 1320 or (elapsed > 420 and unassigned):
            github(repo, path + "/cancel", "-X", "POST")
            raise SystemExit("Timed out. Cancellation requested.")
    require(run["conclusion"] == "success" and len(jobs) == 2
            and {j["name"] for j in jobs} == {"sarm-node-24", "sarm-node-26"}
            and all(j["conclusion"] == "success" and
                    j["runner_name"] == f"sarm-auto-{repo_id}-{j['id']}" for j in jobs),
            "Check failed or jobs did not use the expected runners")


def smoke(project, repo, apply=False, enable_on_success=False):
    require(re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", repo), "Invalid repository")
    initial = status.check(project)
    require(initial.target == repo and initial.enabled == "false" and initial.zone == ZONE
            and initial.concurrency == "2", "Expected a disabled, dedicated two-runner deployment")
    limit = initial.used + 2
    require(limit <= initial.cap, "Two free slots required")
    require(not enable_on_success or limit < initial.cap,
            "No slots would remain after testing. Omit --enable-on-success.")
    repo_id, branch = preflight(repo)
    require(not resources(project), "Runner instances or disks already present")
    if not apply:
        print("Preflight passed. Use --apply to dispatch one billable check.")
        return
    print("Original cap:", initial.cap, "Restore ENABLED=false if interrupted.", flush=True)
    try:
        configure(project, True, limit)
        test_run(repo, repo_id, branch)
    finally:
        configure(project, False, initial.cap)
    for _ in range(12):
        left = resources(project)
        if not left:
            break
        print("Waiting for cleanup:", left, flush=True)
        time.sleep(10)
    require(not left, "Runner resources still present")
    final = status.check(project, require_free_slot=enable_on_success)
    require(final.month == initial.month and final.used == limit and final.cap == initial.cap
            and final.enabled == "false" and final.target == repo, "Check ledger and deployment")
    if enable_on_success:
        configure(project, True, initial.cap)
    print("PASS: both jobs succeeded, two slots consumed, runner VMs and disks gone.", flush=True)
    print("Enabled:", enable_on_success, "Monthly cap:", initial.cap, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--apply", action="store_true", help="Temporarily allow two starts and run CI")
    parser.add_argument("--enable-on-success", action="store_true", help="Enable normal use after verification")
    smoke(**vars(parser.parse_args()))

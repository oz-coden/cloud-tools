"""Refresh the code of an existing sarm service. Never enable new VM starts."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

if __package__:
    from .deadline import deadline
else:
    from deadline import deadline

ROOT = Path(__file__).resolve().parent
REGION = "us-central1"


def describe(project):
    data = subprocess.check_output([
        "gcloud", "run", "services", "describe", "sarm", "--project=" + project,
        "--region=" + REGION, "--format=json",
    ])
    service = json.loads(data)
    status = service["status"]
    revision = status.get("latestReadyRevisionName")
    if not revision or status.get("latestCreatedRevisionName") != revision:
        raise SystemExit("Check the latest revision before updating sarm.")
    live = [route for route in status.get("traffic", []) if route.get("percent")]
    routing = [route for route in service["spec"].get("traffic", live) if route.get("percent")]
    if (len(live) != 1 or live[0].get("revisionName") != revision or live[0]["percent"] != 100
            or len(routing) != 1 or routing[0].get("latestRevision") is not True
            or routing[0]["percent"] != 100):
        raise SystemExit("Traffic is split or pinned. Review Cloud Run routing.")
    template = service["spec"]["template"]["spec"]
    container, = template["containers"]
    env = {item["name"]: item for item in container["env"]}
    cfg = {name: item.get("value") for name, item in env.items()}
    if (cfg.get("PROJECT") != project or cfg.get("SERVICE_URL") != status["url"]
            or not cfg.get("TARGET") or cfg.get("ENABLED") not in ("true", "false")):
        raise SystemExit("Incomplete or mismatched sarm configuration.")
    print("Project:", project, "Revision:", revision, "Target:", cfg["TARGET"],
          "Enabled:", cfg["ENABLED"], "Deadline:", cfg.get("STOP_AT"), flush=True)
    deadline(cfg.get("STOP_AT"))
    return revision, dict(env=env, volumes=template.get("volumes"), mounts=container.get("volumeMounts"),
                          identity=template.get("serviceAccountName"))


def upgrade(project, *, check=False, preserve_enabled=False):
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project):
        raise SystemExit("Set PROJECT to the existing runner project ID.")
    previous, expected = describe(project)
    if check:
        print("Preflight only. No changes made.")
        return

    options = []
    if not preserve_enabled:
        options.append("--update-env-vars=ENABLED=false")
        expected["env"]["ENABLED"] = {"name": "ENABLED", "value": "false"}
    builder = f"projects/{project}/serviceAccounts/sarm-build@{project}.iam.gserviceaccount.com"
    with tempfile.TemporaryDirectory() as temp:
        for src in (ROOT / "Dockerfile", ROOT / "service.mjs", ROOT.parent / "boot.sh"):
            shutil.copyfile(src, Path(temp) / src.name)
        subprocess.run([
            "gcloud", "run", "deploy", "sarm", "--project=" + project, "--region=" + REGION,
            "--source=" + temp, "--build-service-account=" + builder, *options, "--quiet",
        ], check=True)

    current, actual = describe(project)
    if current == previous or actual != expected:
        raise SystemExit("Deployment was submitted. Verify the live revision and environment before retrying.")
    print("Verified live revision:", current, "Previous revision:", previous)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Inspect the current service without deploying")
    mode.add_argument("--preserve-enabled", action="store_true", help="Deploy without changing ENABLED")
    upgrade(os.environ.get("PROJECT", ""), **vars(parser.parse_args()))

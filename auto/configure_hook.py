"""Verify Cloud Run and configure a dedicated GitHub App's webhook."""
import argparse
import base64
import hashlib
import hmac
import http.client
import json
from pathlib import Path
import re
import subprocess
import time


def request(host, path, headers, method="GET", body=None, expected=200):
    conn = http.client.HTTPSConnection(host, timeout=20)
    try:
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        if response.status != expected:
            rid = response.getheader("X-GitHub-Request-Id", "-")
            raise SystemExit(f"{method} {path}: HTTP {response.status} (request ID {rid})")
        return json.loads(response.read() or b"{}")
    finally:
        conn.close()


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def token(app_id, key):
    now = int(time.time())
    header = encode(b'{"alg":"RS256","typ":"JWT"}')
    claims = encode(json.dumps(dict(iss=app_id, iat=now-60, exp=now+480)).encode())
    message = header + b"." + claims
    signature = subprocess.check_output(
        ["openssl", "dgst", "-sha256", "-sign", str(key)], input=message)
    return (message + b"." + encode(signature)).decode()


def controller(project, args):
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project):
        raise SystemExit("Invalid project ID")
    raw = subprocess.check_output([
        "gcloud", "run", "services", "describe", "sarm", "--region=us-central1",
        "--project=" + project, "--format=json"])
    service = json.loads(raw)
    container = service["spec"]["template"]["spec"]["containers"][0]
    values = {v["name"]: v.get("value") for v in container["env"]}
    if (values.get("PROJECT") != project or values.get("APP_ID") != str(args.app_id)
            or args.repo not in values.get("TARGET", "").split(";")):
        raise SystemExit("Cloud Run PROJECT, APP_ID or TARGET mismatch")
    url = service["status"]["url"].rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9-]+(?:[.]a)?[.]run[.]app|https://sarm-[0-9]+[.]us-central1[.]run[.]app",url) or values.get("SERVICE_URL") != url:
        raise SystemExit("Cloud Run URL mismatch")
    urls = {url + "/github"}
    number = service.get("metadata",{}).get("namespace","")
    if re.fullmatch("[0-9]+",number):
        urls.add("https://sarm-" + number + ".us-central1.run.app/github")
    return url, urls, values.get("ENABLED")


def select_hook(existing, desired, old_urls):
    if len(existing) >= 100:
        raise SystemExit("Review paginated hook list manually")
    matches = [h for h in existing if h["config"].get("url","").rstrip("/") in old_urls | {desired}]
    if len(matches) > 1:
        raise SystemExit("Multiple matching hooks. No changes made.")
    if not matches:
        if old_urls:
            raise SystemExit("No exact old or new hook match. Migration never creates a hook.")
        return None
    hook = matches[0]
    if hook.get("name") != "web" or hook["events"] != ["workflow_job"]:
        raise SystemExit("Expected a dedicated workflow_job hook. No changes made.")
    if old_urls and not hook.get("active"):
        raise SystemExit("Existing hook is inactive. No changes made.")
    return hook


def repository_hook(args, headers, desired, secret, old_urls):
    root = "/repos/" + args.repo
    installation = request("api.github.com", root + "/installation", headers)
    if installation.get("app_id") != args.app_id or installation.get("suspended_at"):
        raise SystemExit("Check the GitHub App installation on the target repository")
    print("GitHub App installation verified")
    try:
        auth = subprocess.check_output(["gh", "auth", "token", "--hostname", "github.com"],
                                       text=True, stderr=subprocess.DEVNULL).strip()
    except (FileNotFoundError,subprocess.CalledProcessError):
        raise SystemExit("GitHub CLI login unavailable. No hook changes made. Use repository Settings > Webhooks.")
    user = dict(headers, Authorization="Bearer " + auth)
    repo = request("api.github.com", root, user)
    if not repo["private"] or not repo["permissions"]["admin"]:
        raise SystemExit("Private repository and administrator required")
    path = root + "/hooks"
    existing = request("api.github.com", path + "?per_page=100", user)
    hook = select_hook(existing, desired["url"], old_urls)
    if hook:
        print("Verified repository hook",hook["id"],"at",hook["config"]["url"])
    if not args.apply:
        print("Repository preflight OK. No changes made.")
        return
    config = dict(desired, secret=secret.decode())
    data = dict(config=config, active=True, events=["workflow_job"])
    if hook:
        path += "/" + str(hook["id"])
        current = request("api.github.com", path, user)
        if (current["id"] != hook["id"] or current["config"].get("url") != hook["config"]["url"]
                or current.get("updated_at") != hook.get("updated_at")):
            raise SystemExit("Webhook changed during preflight. Nothing updated.")
        select_hook([current],desired["url"],old_urls)
        request("api.github.com", path, user, "PATCH", json.dumps(data).encode())
    else:
        added = request("api.github.com", path, user, "POST",
                        json.dumps(dict(data, name="web")).encode(), 201)
        path += "/" + str(added["id"])
    saved = request("api.github.com", path, user)
    if (not saved["active"] or saved["events"] != ["workflow_job"] or
            not all(str(saved["config"].get(k)) == v for k, v in desired.items())):
        raise SystemExit("Review repository webhook settings")
    request("api.github.com", path + "/pings", user, "POST", b"{}", 204)
    print("Repository webhook verified. Ping requested. Check Recent Deliveries.")


def configure(args):
    if not re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", args.repo):
        raise SystemExit("Expected owner/repository")
    url, new_urls, enabled = controller(args.project,args)
    old_urls = set()
    if args.migrate_from:
        if not args.repository_hook or args.project == args.migrate_from or enabled != "false":
            raise SystemExit("Migration needs two projects and a disabled destination repository controller")
        _, old_urls, _ = controller(args.migrate_from,args)
        if old_urls & new_urls:
            raise SystemExit("Controllers have overlapping URLs")
        print("Previous endpoint(s):", *sorted(old_urls))
        print("New endpoint:",url+"/github")
        old_urls |= new_urls
    secret = args.hook_file.read_bytes()
    if not re.fullmatch(b"[0-9a-f]{64}", secret):
        raise SystemExit("Unexpected secret format")
    headers = {"Authorization": "Bearer " + token(args.app_id, args.key),
               "User-Agent": "self-actions-runner-manager", "Content-Type": "application/json",
               "Accept": "application/vnd.github+json"}
    app = request("api.github.com", "/app", headers)
    if app["id"] != args.app_id or app["slug"] != args.slug:
        raise SystemExit("GitHub App identity mismatch")
    print("App verified. workflow_job subscribed:", "workflow_job" in app.get("events", []))
    body = b'{"zen":"sarm preflight"}'
    sig = hmac.new(secret, body, hashlib.sha256).hexdigest()
    request(url[8:], "/github", {"X-Hub-Signature-256": "sha256=" + sig,
            "X-GitHub-Event": "ping", "Content-Type": "application/json"},
            "POST", body, 204)
    print("Signed local ping: HTTP 204")
    path = "/app/hook/config"
    desired = dict(url=url + "/github", content_type="json", insecure_ssl="0")
    if args.repository_hook:
        if args.migrate_from and "workflow_job" in app.get("events", []):
            raise SystemExit("Check App-level workflow_job subscription before migrating")
        return repository_hook(args, headers, desired, secret, old_urls)
    old = request("api.github.com", path, headers)
    if old.get("url") and old["url"].rstrip("/") != desired["url"]:
        raise SystemExit("Different existing webhook URL. No changes made.")
    if not args.apply:
        print("Read-only check complete. Use --apply to set the URL and secret.")
        return
    payload = json.dumps(dict(desired, secret=secret.decode())).encode()
    request("api.github.com", path, headers, "PATCH", payload)
    saved = request("api.github.com", path, headers)
    if not all(str(saved.get(k)) == v for k, v in desired.items()):
        raise SystemExit("Webhook updated but readback differs. Inspect settings.")
    print("GitHub webhook URL, JSON and TLS verified. Check Active and Workflow job in GitHub.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-id", type=int, required=True)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--hook-file", type=Path, default=Path.home()/".sarm-hook")
    parser.add_argument("--repository-hook", action="store_true")
    parser.add_argument("--migrate-from", help="Old sarm project; update an existing repository hook only")
    parser.add_argument("--apply", action="store_true")
    configure(parser.parse_args())

import base64
from dataclasses import replace
import io
import json
import unittest
from unittest.mock import Mock, call, patch
from urllib.parse import parse_qs, urlsplit
from auto import smoke as s

REPO = "org/project"
PROJECT = "runner-project"
START = s.status.Deployment(REPO, "false", s.ZONE, "2", "2026-12", 0, 20)
END = replace(START, used=2)


class SmokeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.enterContext(patch.object(s.time, "sleep"))
        self.check = self.enterContext(patch.object(s.status, "check", side_effect=[START, END]))
        self.configure = self.enterContext(patch.object(s, "configure"))
        self.resources = self.enterContext(patch.object(s, "resources", return_value=[]))
        self.github = self.enterContext(patch.object(s, "github"))
        self.file = {"content": base64.b64encode(s.TEMPLATE.read_bytes())}
        self.before = [dict(id=77, full_name=REPO, private=True, default_branch="main"),
                       dict(state="active"), self.file, dict(workflow_runs=[])]
        self.jobs = [dict(id=i, name=f"sarm-node-{version}", runner_name=f"sarm-auto-77-{i}",
                          conclusion="success") for i, version in enumerate((24, 26), start=1)]
        self.done = [dict(workflow_run_id=99), dict(run_attempt=1, status="completed",
                     conclusion="success"), dict(jobs=self.jobs)]
        self.github.side_effect = self.before + self.done
        self.cycle = [call(PROJECT, True, 2), call(PROJECT, False, 20)]

    def test_default_read_only(self):
        s.smoke(PROJECT, REPO)
        self.configure.assert_not_called()
        self.assertEqual(self.github.call_count, 4)

    def test_one_dispatch_with_cleanup_before_enabling(self):
        self.resources.side_effect = [[], ["disks/sarm-auto-77-2"], []]
        s.smoke(PROJECT, REPO, True, True)
        self.assertEqual(self.configure.call_args_list, self.cycle+[call(PROJECT, True, 20)])
        self.assertEqual(self.resources.call_count, 3)
        self.assertEqual(self.github.call_args_list[4:], [
            call(REPO, "/actions/workflows/runner-check.yml/dispatches", "-X", "POST", "-f", "ref=main"),
            call(REPO, "/actions/runs/99"), call(REPO, "/actions/runs/99/jobs")])

    def test_only_two_additional_slots_and_default_disabled(self):
        self.check.side_effect = [replace(START, used=5), replace(END, used=7)]
        s.smoke(PROJECT, REPO, True)
        self.assertEqual(self.configure.call_args_list, [call(PROJECT, True, 7), call(PROJECT, False, 20)])

    def test_staging_requirements(self):
        for bad in (dict(enabled="true"), dict(used=19), dict(target="other/repo"), dict(concurrency="1")):
            self.check.side_effect = [replace(START, **bad)]
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                s.smoke(PROJECT, REPO, True, True)
        self.github.assert_not_called()
        self.configure.assert_not_called()

    def test_preflight_mismatch(self):
        self.file["content"] = b""
        with self.assertRaisesRegex(SystemExit, "template"):
            s.smoke(PROJECT, REPO, True, True)
        self.configure.assert_not_called()

    def test_wrong_runner_restores_disabled(self):
        self.jobs[0]["runner_name"] = "another-runner"
        with self.assertRaisesRegex(SystemExit, "expected runners"):
            s.smoke(PROJECT, REPO, True, True)
        self.assertEqual(self.configure.call_args_list, self.cycle)

    def test_lost_dispatch_response_never_retries(self):
        self.github.side_effect = self.before + [{}]
        with self.assertRaisesRegex(SystemExit, "Missing run ID"):
            s.smoke(PROJECT, REPO, True, True)
        self.assertEqual(self.github.call_count, 5)
        self.assertEqual(self.configure.call_args_list, self.cycle)

    def test_queue_timeout_cancels_only_this_run(self):
        self.github.side_effect = self.before + [dict(workflow_run_id=99),
            dict(run_attempt=1, status="queued"), dict(jobs=[]), {}]
        with patch.object(s.time, "monotonic", side_effect=[0, 421]), self.assertRaisesRegex(SystemExit, "Timed out"):
            s.smoke(PROJECT, REPO, True, True)
        self.github.assert_called_with(REPO, "/actions/runs/99/cancel", "-X", "POST")
        self.assertEqual(self.configure.call_args_list, self.cycle)

    def test_remaining_disk_blocks_activation(self):
        self.resources.side_effect = [[]]+[["disks/sarm-auto-77-2"]]*12
        with self.assertRaisesRegex(SystemExit, "still present"):
            s.smoke(PROJECT, REPO, True, True)
        self.assertEqual(self.configure.call_args_list, self.cycle)

    def test_wrong_ledger_blocks_activation(self):
        self.check.side_effect = [START, START]
        with self.assertRaisesRegex(SystemExit, "ledger"):
            s.smoke(PROJECT, REPO, True, True)
        self.assertEqual(self.configure.call_args_list, self.cycle)


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(s.status, "read", return_value="mock-token\n"))
        self.connect = self.enterContext(patch.object(s.http.client, "HTTPSConnection"))
        self.conn = self.connect.return_value

    @staticmethod
    def reply(data, code=200):
        response = Mock(status=code)
        response.read.return_value = json.dumps(data).encode()
        return response

    def test_empty_inventories_are_valid(self):
        self.conn.getresponse.side_effect = [
            self.reply({"kind": "compute#instanceList", "warning": {"code": "NO_RESULTS_ON_PAGE"}}),
            self.reply({"kind": "compute#diskList", "items": []})]
        self.assertEqual(s.resources(PROJECT), [])
        self.assertEqual(self.conn.close.call_count, 2)
        self.connect.assert_called_with("compute.googleapis.com", timeout=30)
        for request, kind in zip(self.conn.request.call_args_list, ("instances", "disks")):
            method, url = request.args
            self.assertEqual(method, "GET")
            self.assertEqual(urlsplit(url).path, f"/compute/v1/projects/{PROJECT}/zones/{s.ZONE}/{kind}")
            self.assertEqual(parse_qs(urlsplit(url).query),
                             {"fields": ["kind,items(name),nextPageToken,warning(code)"]})
            self.assertEqual(request.kwargs["headers"], {"Authorization": "Bearer mock-token"})

    def test_only_runner_resources_reported(self):
        self.conn.getresponse.side_effect = [
            self.reply({"kind": "compute#instanceList", "items": [{"name": "sarm-auto-77-1"}]}),
            self.reply({"kind": "compute#diskList", "items": [{"name": "other"}, {"name": "sarm-auto-77-2"}]})]
        self.assertEqual(s.resources(PROJECT), ["instances/sarm-auto-77-1", "disks/sarm-auto-77-2"])

    def test_partial_or_malformed_never_passes(self):
        for bad in ({"nextPageToken": "page2"}, {"warning": {"code": "UNREACHABLE"}},
                    {"items": [{}]}, {"items": None}, {"kind": "compute#diskList"},
                    {"warning": {"code": "NO_RESULTS_ON_PAGE"}, "items": [{"name": "sarm-auto-77-1"}]}):
            self.conn.getresponse.return_value = self.reply({"kind": "compute#instanceList", **bad})
            with self.subTest(bad=bad), self.assertRaisesRegex(SystemExit, "Cannot verify instances"):
                s.resources(PROJECT)

    def test_disk_api_error_identifies_reason(self):
        self.conn.getresponse.side_effect = [
            self.reply({"kind": "compute#instanceList"}),
            self.reply({"error": {"message": "private", "status": "PERMISSION_DENIED",
                                  "errors": [{"reason": "forbidden"}],
                                  "details": [{"reason": "BILLING_DISABLED"}]}}, 403)]
        with self.assertRaisesRegex(SystemExit, "disks.*HTTP 403 PERMISSION_DENIED forbidden BILLING_DISABLED") as exc:
            s.resources(PROJECT)
        self.assertNotIn("private", str(exc.exception))
        self.assertNotIn("mock-token", str(exc.exception))

    def test_failed_network_closes_connection(self):
        self.conn.getresponse.side_effect = TimeoutError("private")
        with self.assertRaisesRegex(SystemExit, "instances.*TimeoutError"):
            s.resources(PROJECT)
        self.conn.close.assert_called_once()

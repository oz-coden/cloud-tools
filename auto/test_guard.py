import base64
import datetime as dt
import io
import json
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from auto import status
from auto.guard.main import decision, record

CFG = dict(ACCOUNT="account", BUDGET_ID="runner", LIMIT_JPY="900")


def event(cost=899, **overrides):
    data = dict(currencyCode="JPY", costAmount=cost, budgetAmount=900,
                costIntervalStart="2026-12-01T08:00:00Z")
    data.update(overrides)
    return dict(attributes=dict(billingAccountId="account", budgetId="runner"),
                publishTime="2026-12-26T01:00:00.000Z",
                data=base64.b64encode(json.dumps(data).encode()))


class GuardTests(unittest.TestCase):
    def test_scope(self):
        for key in ("ACCOUNT", "BUDGET_ID"):
            self.assertIsNone(decision(event(), {**CFG, key:"other"}))

    def test_threshold_and_late_delivery(self):
        bucket = Mock()
        for cost in (900, 1):
            record(bucket, decision(event(cost), CFG))
        self.assertEqual([call.args[0] for call in bucket.blob.call_args_list],
                         ["runner/2026-12/stop", "runner/2026-12/latest", "runner/2026-12/latest"])
        bucket.blob.return_value.delete.assert_not_called()

    def test_bad_notification(self):
        for kwargs in (dict(currencyCode="USD"), dict(budgetAmount=999),
                       dict(cost="NaN"), dict(costIntervalStart="2026-12-02T08:00:00Z")):
            with self.assertRaises(ValueError):
                decision(event(**kwargs), CFG)

    def test_dst(self):
        self.assertEqual(decision(event(costIntervalStart="2026-07-01T07:00:00Z"), CFG)[0],
                         "runner/2026-07/")


class StatusTests(unittest.TestCase):
    # The ledger is in January JST while billing is still in December Pacific.
    now = dt.datetime.fromisoformat("2027-01-01T02:00:00+00:00")
    prefix = "id/2026-12/"

    def setUp(self):
        cfg = dict(PROJECT="runner-test", SERVICE_URL="https://example",
                   STOP_AT="2099-01-01T00:00:00Z", LEDGER_BUCKET="sarm-ledger-123",
                   GUARD_BUCKET="sarm-guard-123", BUDGET_ID="id", MONTHLY_STARTS="20",
                   ENABLED="false")
        container = {"env": [dict(name=k, value=v) for k, v in cfg.items()]}
        service = dict(status=dict(url=cfg["SERVICE_URL"]),
                       spec=dict(template=dict(spec=dict(containers=[container]))))
        self.published = int(self.now.timestamp()*1000)
        self.read = self.enterContext(patch.object(status, "read"))
        self.conn = self.enterContext(patch.object(status.http.client, "HTTPSConnection")).return_value
        self.output = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.service = json.dumps(service)

    def check(self, ledger=(), guard=("latest",), *, published=None):
        self.read.side_effect = ["123", self.service, "mock-token",
                                 json.dumps({"published": self.published if published is None else published})]
        def listing(names):
            data = {"items": [{"name": k} for k in names]} if names else {}
            response = Mock(status=200)
            response.read.return_value = json.dumps(data).encode()
            return response
        self.conn.getresponse.side_effect = [listing(ledger), listing([self.prefix+k for k in guard])]
        status.check("runner-test", now=self.now)

    def test_nested_objects_and_month_boundaries(self):
        self.check(["2027-01/1", "2027-01/3", "2027-01/21", "2026-12/2"])
        self.assertIn("2 / 20", self.output.getvalue())
        self.assertIn("Budget signal current", self.output.getvalue())
        self.assertNotIn("mock-token", self.output.getvalue())
        self.assertEqual(self.conn.request.call_count, 2)
        for call, bucket, prefix in zip(self.conn.request.call_args_list,
                                        ["sarm-ledger-123", "sarm-guard-123"],
                                        ["2027-01/", self.prefix]):
            method, path = call.args
            self.assertEqual(method, "GET")
            self.assertEqual(urlsplit(path).path, "/storage/v1/b/"+bucket+"/o")
            self.assertEqual(parse_qs(urlsplit(path).query),
                             {"prefix": [prefix], "fields": ["items(name),nextPageToken"]})
            self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer mock-token")
        self.read.assert_called_with("storage", "cat", "gs://sarm-guard-123/id/2026-12/latest",
                                     "--project=runner-test")

    def test_empty_ledger(self):
        self.check()
        self.assertIn("0 / 20", self.output.getvalue())

    def test_full_ledger(self):
        with self.assertRaisesRegex(SystemExit, "Monthly slots exhausted"):
            self.check([f"2027-01/{i}" for i in range(1, 21)])

    def test_stop_overrides_latest(self):
        with self.assertRaisesRegex(SystemExit, "Budget stop"):
            self.check(guard=["latest", "stop"])
        self.assertEqual(self.read.call_count, 3)

    def test_no_record(self):
        with self.assertRaisesRegex(SystemExit, "No billing notification stored for 2026-12"):
            self.check(guard=[])

    def test_bad_pulse(self):
        for value in ("0", self.published-86_400_001, self.published+60_001):
            with self.subTest(value=value), self.assertRaisesRegex(SystemExit, "notification"):
                self.check(published=value)

    def test_failed_or_partial_list_never_passes(self):
        for code in (403, 200):
            response = Mock(status=code)
            response.read.return_value = b'{"nextPageToken": "next"}'
            self.conn.getresponse.return_value = response
            with self.subTest(code=code), self.assertRaisesRegex(SystemExit, "HTTP 403|Incomplete"):
                status.object_names("sarm-guard-123", self.prefix, "mock-token")

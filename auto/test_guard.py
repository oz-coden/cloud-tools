import base64
import json
import unittest
from unittest.mock import Mock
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
    def test_empty_ledger_and_stop(self):
        from auto import status
        from unittest.mock import patch
        import time
        cfg = dict(PROJECT="runner-test", SERVICE_URL="https://example", STOP_AT="2099-01-01T00:00:00Z",
                   LEDGER_BUCKET="sarm-ledger-123", GUARD_BUCKET="sarm-guard-123",
                   BUDGET_ID="id", MONTHLY_STARTS="20", ENABLED="false")
        container = {"env":[dict(name=k,value=v) for k,v in cfg.items()]}
        service = dict(status=dict(url=cfg["SERVICE_URL"]),
                       spec=dict(template=dict(spec=dict(containers=[container]))))
        period = status.dt.datetime.now(status.ZoneInfo("America/Los_Angeles")).strftime("%Y-%m")
        prefix = "gs://sarm-guard-123/id/"+period+"/"
        with patch.object(status,"read",side_effect=["123",json.dumps(service),"",prefix+"latest",
                json.dumps(dict(published=int(time.time()*1000)))]):
            status.check("runner-test")
        with patch.object(status,"read",side_effect=["123",json.dumps(service),"",prefix+"stop"]):
            with self.assertRaisesRegex(SystemExit,"Budget stop"):
                status.check("runner-test")

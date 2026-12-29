import datetime as dt
import json
import unittest
from unittest.mock import patch

from auto import provision as p


class ProvisionTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(PROJECT="runner-test", GUARD="guard-test", TARGET="owner/repo",
                        RUNNER_TYPE="e2-standard-2", LIMIT_JPY="900", MONTHLY_STARTS="20",
                        MAX_RUNNERS="2", STOP_AT="2099-01-01T00:00:00Z")
        self.linked = dict(billingAccountName="billingAccounts/ABC-DEF",billingEnabled=True)
        self.off = dict(billingEnabled=False)
        self.project = self.cfg["PROJECT"]
        for key in ("read","billing","verify_app"):
            mock = patch.object(p,key)
            setattr(self,key,mock.start())
            self.addCleanup(mock.stop)
        self.read.side_effect=lambda *args: json.dumps(dict(projectId=args[2],lifecycleState="ACTIVE",projectNumber="123"))
        mock = patch.object(p.subprocess,"run")
        self.run = mock.start()
        self.addCleanup(mock.stop)

    def test_preflight_is_read_only(self):
        self.billing.side_effect=[self.linked,self.off]
        p.provision(self.cfg,None,False)
        self.verify_app.assert_called_once()
        self.run.assert_not_called()

    def test_explicit_link_and_order(self):
        self.billing.side_effect=[self.linked,self.off,self.linked]
        p.provision(self.cfg,self.project,True)
        commands=[v.args[0] for v in self.run.call_args_list]
        self.assertEqual(commands[0][1:5],["billing","projects","link",self.project])
        self.assertEqual([v[-1].split("/")[-1] for v in commands[1:]],
                         ["deploy.sh","budget.sh","guard.sh"])

    def test_link_is_opt_in_and_scoped(self):
        for target,link,info in [(self.project,False,self.off),("other-id",True,self.off),
              (self.project,True,dict(self.linked,billingAccountName="billingAccounts/OTHER"))]:
            self.billing.side_effect=[self.linked,info]
            with self.assertRaises(SystemExit):
                p.provision(self.cfg,target,link)
            self.run.assert_not_called()

    def test_bad_config_does_not_link(self):
        for override in (dict(GUARD=self.project),dict(STOP_AT="2023-01-01T00:00:00Z"),
                         dict(STOP_AT="2099-01-01 12:00:00+00:00"),
                         dict(STOP_AT="2099-01-01T12:00:00"),
                         dict(MAX_RUNNERS="3"),dict(MONTHLY_STARTS="0")):
            with self.assertRaises(SystemExit):
                p.provision(dict(self.cfg,**override),self.project,True)
        self.run.assert_not_called()
        self.read.assert_not_called()

    def test_exact_deadline_and_time_zone(self):
        now = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
        for bad in (None, "2027-01-01T00:30:00Z", "2027-01-01T09:30:00+09:00",
                    "2027-02-31T09:00:00Z", "2027-01-01T09:32:00+08:60"):
            with self.subTest(bad=bad), self.assertRaisesRegex(SystemExit, "STOP_AT"):
                p.deadline(bad, now=now)
        self.assertEqual(p.deadline("2027-01-01T09:30:01+09:00", now=now),
                         now + dt.timedelta(minutes=30, seconds=1))
        for raw in ("2027-01-01T09:31+09:00", "2027-01-01T00:31Z"):
            self.assertEqual(p.deadline(raw, now=now), now + dt.timedelta(minutes=31))
        with self.assertRaisesRegex(SystemExit, "STOP_AT"):
            p.deadline("2027-01-01T00:30Z", now=now)

    def test_retry_skips_link_and_stops_on_failed_stage(self):
        self.billing.side_effect=[self.linked,self.linked]
        self.run.side_effect=p.subprocess.CalledProcessError(1,"bash")
        with self.assertRaises(p.subprocess.CalledProcessError):
            p.provision(self.cfg,self.project,True)
        self.run.assert_called_once()
        self.assertTrue(self.run.call_args.args[0][-1].endswith("deploy.sh"))

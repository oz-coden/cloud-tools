import json
from pathlib import Path
import unittest
from unittest.mock import patch

from auto import upgrade as u


PROJECT = "example-project"


def service(revision="sarm-00001-abc", enabled="true", target="owner/one", **settings):
    url = "https://example.run.app"
    config = dict(PROJECT=PROJECT, TARGET=target, SERVICE_URL=url, ENABLED=enabled,
                  STOP_AT="2099-01-01T09:00+09:00", MONTHLY_STARTS="20")
    config.update(settings)
    env = [dict(name=k, value=v) for k, v in config.items()]
    env.append(dict(name="HOOK_KEY", valueFrom={"secretKeyRef":{"name":"mock", "key":"latest"}}))
    return dict(spec=dict(template=dict(spec=dict(containers=[dict(env=env)]))),
                status=dict(url=url, latestReadyRevisionName=revision,
                            latestCreatedRevisionName=revision, traffic=[
                                dict(revisionName=revision, latestRevision=True, percent=100)]))


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.fetch = self.enterContext(patch.object(u.subprocess, "check_output"))
        self.deploy = self.enterContext(patch.object(u.subprocess, "run"))
        self.output = self.enterContext(patch("builtins.print"))

    def test_preflight_is_read_only_and_does_not_print_secret_references(self):
        self.fetch.return_value = json.dumps(service())
        u.upgrade(PROJECT, check=True)
        self.assertEqual(self.fetch.call_count, 1)
        self.assertIn("describe", self.fetch.call_args.args[0])
        self.deploy.assert_not_called()
        self.assertNotIn("HOOK_KEY", str(self.output.call_args_list))

    def test_manual_routing_or_bad_configuration_blocks_deploy(self):
        pinned, partial = service(), service()
        pinned["spec"]["traffic"] = [dict(revisionName="sarm-00001-abc", percent=100)]
        partial["status"]["traffic"][0]["percent"] = 50
        for bad in (pinned, partial, service(enabled=""), service(PROJECT="another-project"),
                    service(target=""), service(STOP_AT="2000-01-01T00:00Z")):
            self.fetch.return_value = json.dumps(bad)
            with self.assertRaises(SystemExit):
                u.upgrade(PROJECT, preserve_enabled=True)
        self.deploy.assert_not_called()

    def test_preserves_both_states_and_only_stages_controller_files(self):
        def verify(args, check):
            self.assertTrue(check)
            self.assertIn("--project=" + PROJECT, args)
            self.assertIn("--region=us-central1", args)
            self.assertTrue(any(a.startswith("--build-service-account=projects/"+PROJECT+"/") for a in args))
            self.assertFalse(any("env-vars" in a or "secrets" in a for a in args))
            source, = [Path(a.split("=", 1)[1]) for a in args if a.startswith("--source=")]
            self.assertEqual({p.name for p in source.iterdir()}, {"boot.sh", "Dockerfile", "service.mjs"})
            self.assertEqual((source/"boot.sh").read_bytes(), (u.ROOT.parent/"boot.sh").read_bytes())
        self.deploy.side_effect = verify
        for state in ("true", "false"):
            self.fetch.side_effect = [json.dumps(service(enabled=state)),
                                      json.dumps(service("sarm-00002-def", enabled=state))]
            u.upgrade(PROJECT, preserve_enabled=True)
        self.assertEqual(self.deploy.call_count, 2)

    def test_default_disables_starts(self):
        self.fetch.side_effect = [json.dumps(service()), json.dumps(service("sarm-00002-def", "false"))]
        u.upgrade(PROJECT)
        self.assertIn("--update-env-vars=ENABLED=false", self.deploy.call_args.args[0])

    def test_post_deploy_detects_no_rollout_or_setting_drift(self):
        drift = service("sarm-00002-def")
        drift["spec"]["template"]["spec"]["volumes"] = [{"secret": {"secretName": "other"}}]
        for after in (service(), drift, service("sarm-00002-def", target="owner/other"),
                      service("sarm-00002-def", MONTHLY_STARTS="21")):
            self.fetch.side_effect = [json.dumps(service()), json.dumps(after)]
            with self.assertRaisesRegex(SystemExit, "submitted"):
                u.upgrade(PROJECT, preserve_enabled=True)

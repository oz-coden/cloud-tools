"""All GitHub and Cloud Run responses are simulated."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from auto import configure_hook as hooks

OLD = 'https://sarm-old-uc.a.run.app/github'
NEW = 'https://sarm-new-uc.a.run.app/github'


def hook(url):
    return dict(name="web",id=71,active=True,events=["workflow_job"],
                config=dict(url=url,content_type="json",insecure_ssl="0"))


class MigrationTests(unittest.TestCase):
    def test_only_existing_matching_hook(self):
        for endpoint in (OLD,NEW):
            self.assertEqual(hooks.select_hook([hook('https://example.org'),hook(endpoint)],NEW,{OLD})["id"],71)
        self.assertIsNone(hooks.select_hook([],NEW,set()))

    def test_ambiguous_or_unrelated(self):
        for existing in ([],[hook(OLD),hook(NEW)],[hook(OLD+"?other")],
                         [dict(hook(OLD),active=False)],[dict(hook(OLD),events=["push","workflow_job"])],
                         [hook(NEW)]*100):
            with self.assertRaises(SystemExit):
                hooks.select_hook(existing,NEW,{OLD})

    def test_cloud_run_alias_and_project_binding(self):
        args=SimpleNamespace(app_id=1,repo="owner/example")
        values=dict(PROJECT="runner-test",APP_ID="1",TARGET=args.repo,ENABLED="false",SERVICE_URL=NEW[:-7])
        container={"env":[dict(name=k,value=v) for k,v in values.items()]}
        service=dict(metadata=dict(namespace="123"),status=dict(url=values["SERVICE_URL"]),
                     spec=dict(template=dict(spec=dict(containers=[container]))))
        with patch.object(hooks.subprocess,"check_output",return_value=json.dumps(service)):
            self.assertEqual(hooks.controller("runner-test",args)[1],
                             {NEW,"https://sarm-123.us-central1.run.app/github"})
            with self.assertRaises(SystemExit):
                hooks.controller("another-project",args)

    @patch.object(hooks.subprocess,"check_output",return_value="test")
    def test_updates_original_id_without_creating_a_hook(self,_):
        args=SimpleNamespace(repo="owner/example",app_id=1,apply=True)
        for current in (hook(OLD),hook("https://example.org")):
            responses=[dict(app_id=1),dict(private=True,permissions=dict(admin=True)),
                       [hook(OLD)],current,{},hook(NEW),{}]
            with patch.object(hooks,"request",side_effect=responses) as request:
                if current["config"]["url"] != OLD:
                    with self.assertRaises(SystemExit):
                        hooks.repository_hook(args,{},hook(NEW)["config"],b"test",{OLD})
                    self.assertEqual(request.call_count,4)
                else:
                    hooks.repository_hook(args,{},hook(NEW)["config"],b"test",{OLD})
                    writes=[(c.args[1],c.args[3]) for c in request.call_args_list if len(c.args)>3]
                    self.assertEqual(writes,[("/repos/owner/example/hooks/71","PATCH"),
                                             ("/repos/owner/example/hooks/71/pings","POST")])

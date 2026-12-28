"""Offline tests for the project-selected application transport."""

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/bottack/skills/lark-issue-tracker/scripts"
with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
    import feishu_api
    import lark_bot


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / ".bottack").mkdir()
        self.config = self.root / ".bottack/config.json"
        self.app = dict(appIdEnv="${TEST_ID}", appSecretEnv="${TEST_SECRET}")
        self.env_file = ".env.local"
        (self.root / ".env.local").write_text("TEST_ID=app\nTEST_SECRET=private_sentinel\n")
        self.tracker = dict(provider="lark-base", identity="bot", app=self.app)
        self.base = ["--base-token", "sample", "--table-id", "tblExample"]
        self.auth = dict(code=0, tenant_access_token="tenant_sentinel", expire=7200)
        for target in (patch.dict(os.environ, {"TEST_ID": "other", "TEST_SECRET": "other"}),
                       patch("subprocess.run", side_effect=AssertionError("Unexpected CLI"))):
            target.start()
            self.addCleanup(target.stop)
        network = patch("http.client.HTTPSConnection")
        self.connection = network.start().return_value
        self.addCleanup(network.stop)

    def invoke(self, args, responses, success=True):
        self.config.write_text(json.dumps({"envFile": self.env_file, "issueTracker": self.tracker}))
        response = self.connection.getresponse.return_value
        response.status = 200
        response.read.side_effect = [r if isinstance(r, Exception) else json.dumps(r) for r in responses]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            status = lark_bot.main(["--project", str(self.root), *args])
        self.assertEqual(status == 0, success, out.getvalue())
        self.assertNotIn("sentinel", out.getvalue())
        result = json.loads(out.getvalue())
        self.assertEqual(result["ok"], success)
        return result

    def test_template_uses_app_when_tracking_is_enabled(self):
        template = json.loads((SCRIPTS.parents[2] / "config.json").read_text())
        self.env_file = template["envFile"]
        self.tracker = template["issueTracker"]
        self.assertEqual(self.tracker["provider"], "none")
        self.tracker["provider"] = "lark-base"
        (self.root / ".bottack/.env").write_text("FEISHU_APP_ID=local\nFEISHU_APP_SECRET=private_sentinel\n")
        with patch.dict(os.environ, FEISHU_APP_ID="other", FEISHU_APP_SECRET="other"):
            self.invoke(["base", "+table-get", *self.base], [self.auth, dict(code=0, data={})])
        self.assertEqual(json.loads(self.connection.request.call_args_list[0].args[2])["app_id"], "local")
        self.assertEqual(self.connection.request.call_count, 2)

    def test_invalid_app_never_falls_back(self):
        for app in [None, {}, False, dict(self.app, envFile=None), {"appIdEnv": "TEST_ID"},
                    dict(self.app, appSecretEnv="${UNSET_TEST_KEY}"),
                    dict(self.app, appIdEnv="TEST_ID"), dict(self.app, envFile="missing.env")]:
            self.tracker["app"] = app
            self.assertEqual(self.invoke(["base", "+table-get", *self.base], [], False)
                             ["error"]["type"], "configuration")
        self.tracker.pop("app")
        self.assertEqual(self.invoke(["base", "+table-get", *self.base], [], False)
                         ["error"]["type"], "configuration")
        self.connection.request.assert_not_called()

    def test_custom_file_and_history(self):
        result = self.invoke(["base", "+record-history-list", *self.base, "--record-id", "rec1",
                              "--max-version", "42"], [self.auth, dict(code=0, data={"items": []})])
        self.assertEqual(result["identity"], "bot")
        auth, history = self.connection.request.call_args_list
        self.assertEqual(json.loads(auth.args[2]), dict(app_id="app", app_secret="private_sentinel"))
        self.assertIn("/record_history?", history.args[1])
        self.assertIn("max_version=42", history.args[1])
        self.assertEqual(history.args[3]["Authorization"], "Bearer tenant_sentinel")

    def test_view_hierarchy_uses_v1_and_preserves_view_get(self):
        hierarchy = dict(code=0, data=dict(view=dict(
            view_id="vew1", view_type="grid",
            property=dict(hierarchy_config=dict(field_id="fldParent")))))
        result = self.invoke(
            ["base", "+view-get-hierarchy", *self.base, "--view-id", "vew1"],
            [self.auth, hierarchy])
        self.assertEqual(result["data"]["view"]["property"]["hierarchy_config"]["field_id"],
                         "fldParent")
        calls = self.connection.request.call_args_list
        self.assertEqual(calls[-1].args[:2], (
            "GET", "/open-apis/bitable/v1/apps/sample/tables/tblExample/views/vew1"))
        self.assertIsNone(calls[-1].args[2])
        self.invoke(["base", "+view-get", *self.base, "--view-id", "vew1"],
                    [self.auth, dict(code=0, data=dict(view_id="vew1"))])
        calls = self.connection.request.call_args_list
        self.assertEqual(calls[-1].args[:2], (
            "GET", "/open-apis/base/v3/bases/sample/tables/tblExample/views/vew1"))

    def test_auth_failure_is_terminal(self):
        self.invoke(["base", "+table-get", *self.base], [dict(code=101, msg="private_sentinel")], False)
        self.assertEqual(self.connection.request.call_count, 1)

    def test_uncertain_update_is_not_retried(self):
        result = self.invoke(["base", "+record-upsert", *self.base, "--record-id", "rec1",
                              "--json", '{"fldA":"done"}'], [self.auth, TimeoutError()], False)
        self.assertTrue(result["error"]["write_may_have_occurred"])
        self.assertEqual(self.connection.request.call_count, 2)
        self.assertEqual(self.connection.request.call_args.args[0], "PATCH")

    def test_record_list_filter_projection(self):
        payload = {
            "logic": "and",
            "conditions": [
                ["fldStatus", "intersects", ["待处理", "待执行"]],
                ["fldType", "intersects", ["任务"]],
            ],
        }
        result = self.invoke(
            ["base", "+record-list", *self.base, "--offset", "3", "--limit", "10",
             "--filter-json", json.dumps(payload, ensure_ascii=False),
             "--field-id", "fldStatus", "--field-id", "fldType"],
            [self.auth, dict(code=0, data={"records": []})])
        self.assertEqual(result["identity"], "bot")
        record_call = self.connection.request.call_args_list[-1]
        from urllib.parse import parse_qs, urlsplit
        parsed = urlsplit(record_call.args[1])
        self.assertEqual(
            parsed.path, "/open-apis/base/v3/bases/sample/tables/tblExample/records")
        query = parse_qs(parsed.query)
        self.assertEqual(query["offset"], ["3"])
        self.assertEqual(query["limit"], ["10"])
        self.assertNotIn("view_id", query)
        self.assertEqual(query["field_id"], ["fldStatus", "fldType"])
        self.assertEqual(json.loads(query["filter"][0]), payload)

        result = self.invoke(
            ["base", "+field-list-v1", *self.base, "--page-size", "100",
             "--page-token", "nextPage"],
            [self.auth, dict(code=0, data={"items": [], "has_more": False})])
        v1_call = self.connection.request.call_args_list[-1]
        from urllib.parse import parse_qs, urlsplit
        parsed = urlsplit(v1_call.args[1])
        self.assertEqual(
            parsed.path, "/open-apis/bitable/v1/apps/sample/tables/tblExample/fields")
        self.assertEqual(parse_qs(parsed.query), {"page_size": ["100"],
                                                  "page_token": ["nextPage"]})

        result = self.invoke(
            ["base", "+record-list", *self.base, "--filter-json", "{}"],
            [], False)
        self.assertEqual(result["error"]["type"], "invalid_arguments")

    def test_record_list_rejects_bad_filter_json_before_request(self):
        for raw in ("{}", '{"logic":"xor","conditions":[]}',
                    '{"logic":"and","conditions":[["","intersects",["x"]]]}',
                    '{"logic":"and","conditions":[["fldStatus","intersects",{"id":"x"}]]}',
                    '{"logic":"and","conditions":[["fldStatus","unknown",["x"]]]}',
                    '{"logic":"and","conditions":[{"logic":"or","conditions":[]}]}',
                    '@filter.json'):
            with self.subTest(raw=raw):
                result = self.invoke(
                    ["base", "+record-list", *self.base, "--filter-json", raw],
                    [], False)
                self.assertEqual(result["error"]["type"], "invalid_arguments")
                self.connection.request.assert_not_called()
        valid = '{"logic":"and","conditions":[["fldStatus","==","待验证"]]}'
        for extra in (
                ["--filter-json", valid, "--filter-json", valid],
                ["--filter-json=" + valid],
                ["--field-id=fldStatus"],
                ["--view-id", "vew1"],
                ["--view-id=vew1"],
                ["--filter-json", valid, "--view-id", "vew1"]):
            with self.subTest(extra=extra):
                result = self.invoke(
                    ["base", "+record-list", *self.base, *extra], [], False)
                self.assertEqual(result["error"]["type"], "invalid_arguments")
                self.connection.request.assert_not_called()

    def test_comment_anchor_and_reply(self):
        content = json.dumps([dict(type="mention_user", mention_user="ou_test"),
                              dict(type="text", text="\nHello")])
        self.invoke(["drive", "+add-comment", "--doc", "sample", "--type", "bitable",
                     "--block-id", "tblA!recA!vewA", "--content", content],
                    [self.auth, dict(code=0, data={"comment_id": "123"})])
        payload = json.loads(self.connection.request.call_args.args[2])
        self.assertEqual(payload["anchor"]["base_record_id"], "recA")
        self.assertEqual(payload["reply_elements"], json.loads(content))
        self.invoke(["drive", "+add-reply", "--token", "sample", "--type", "bitable",
                     "--comment-id", "123", "--content", content],
                    [self.auth, dict(code=0, data={"reply_id": "456"})])
        elements = json.loads(self.connection.request.call_args.args[2])["content"]["elements"]
        self.assertEqual(elements[0]["person"]["user_id"], "ou_test")
        self.assertEqual(elements[1]["text_run"]["text"], "\nHello")

    def test_multipart_append_reuses_token(self):
        path = self.root / "file.txt"
        path.write_bytes(b"abc")
        with patch.object(feishu_api, "PART_THRESHOLD", 2):
            self.invoke(["base", "+record-upload-attachment", *self.base, "--record-id", "rec1",
                         "--field-id", "fld1", "--file", str(path)],
                        [self.auth, dict(code=0, data=dict(type="attachment")),
                         dict(code=0, data=dict(upload_id="id", block_size=2, block_num=2)),
                         dict(code=0), dict(code=0), dict(code=0, data=dict(file_token="token")),
                         dict(code=0, data={})])
        calls = self.connection.request.call_args_list
        self.assertEqual(len(calls), 7)
        self.assertIn(b"\r\nab\r\n", calls[3].args[2])
        self.assertTrue(calls[-1].args[1].endswith("/append_attachments"))
        self.assertEqual(json.loads(calls[-1].args[2])["attachments"]["rec1"]["fld1"],
                         [{"file_token": "token"}])

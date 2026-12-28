"""Offline tests for lark_bot argument checks, configuration and direct output."""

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
    import lark_bot


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self.body = body if isinstance(body, bytes) else body.encode()

    def read(self):
        return self.body


class FakeConnection:
    handler = None

    def __init__(self, *args, **kwargs):
        self.response = None

    def request(self, method, path, body=None, headers=None):
        self.response = FakeConnection.handler(method, path, body, headers)

    def getresponse(self):
        status, body = self.response
        return FakeResponse(status, body)

    def close(self):
        pass


class DirectWrapperTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / ".bottack").mkdir()
        (self.root / ".env.local").write_text(
            "APP_ID=app\nAPP_SECRET=private_sentinel\n")
        self.config = {
            "envFile": ".env.local",
            "issueTracker": {
                "provider": "lark-base",
                "identity": "bot",
                "app": {"appIdEnv": "${APP_ID}", "appSecretEnv": "${APP_SECRET}"},
                "baseToken": "base",
                "tableId": "tbl",
            },
        }
        self.write_config()
        self.requests = []
        self.auth = dict(code=0, tenant_access_token="tenant_sentinel", expire=7200)

        def handler(method, path, body, headers):
            self.requests.append((method, path, body, headers))
            if path == "/open-apis/auth/v3/tenant_access_token/internal":
                return 200, json.dumps(self.auth)
            return 200, json.dumps(self.responses.pop(0))

        FakeConnection.handler = staticmethod(handler)
        self.responses = []
        for target in (
                patch("http.client.HTTPSConnection", FakeConnection),
                patch("subprocess.run", side_effect=AssertionError("Unexpected subprocess")),
                patch.dict(os.environ, APP_ID="global", APP_SECRET="global")):
            target.start()
            self.addCleanup(target.stop)

    def write_config(self):
        (self.root / ".bottack/config.json").write_text(json.dumps(self.config))

    def invoke(self, arguments, responses=None):
        self.responses = list(responses or [])
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = lark_bot.main(["--project", str(self.root), *arguments])
        self.assertNotIn("private_sentinel", stdout.getvalue() + stderr.getvalue())
        self.assertNotIn("tenant_sentinel", stdout.getvalue() + stderr.getvalue())
        return status, stdout.getvalue(), stderr.getvalue()

    def local_error(self, status, stdout, stderr, expected):
        self.assertEqual(status, expected)
        self.assertEqual(stdout, "")
        envelope = json.loads(stderr)
        self.assertIs(envelope["ok"], False)
        self.assertIsNone(envelope["identity"])
        return envelope

    def test_direct_request_uses_bot_token_and_preserves_payload(self):
        payload = '{"name": "spaces \\"quotes\\"; $(touch /bad) & | >"}'
        arguments = ["base", "+record-upsert", "--base-token", "base",
                     "--table-id", "tbl", "--json", payload]
        status, stdout, stderr = self.invoke(
            arguments, [dict(code=0, data={"record_id": "recNew"})])
        self.assertEqual((status, stderr), (0, ""))
        envelope = json.loads(stdout)
        self.assertEqual((envelope["ok"], envelope["identity"]), (True, "bot"))
        self.assertEqual(envelope["data"], {"record_id": "recNew"})
        auth, write = self.requests
        self.assertEqual(
            auth[:2], ("POST", "/open-apis/auth/v3/tenant_access_token/internal"))
        self.assertEqual(json.loads(auth[2]), {"app_id": "app", "app_secret": "private_sentinel"})
        self.assertEqual(write[:2], ("POST", "/open-apis/base/v3/bases/base/tables/tbl/records"))
        self.assertEqual(json.loads(write[2]), {"name": 'spaces "quotes"; $(touch /bad) & | >'})
        self.assertEqual(write[3]["Authorization"], "Bearer tenant_sentinel")

    def test_json_payload_values_are_not_interpreted_as_options(self):
        for payload in ('{"name":"--as"}', '{"--format":"json","--jq":".data"}',
                        '{"argv":["--as","user"],"name":"a b"}'):
            with self.subTest(payload=payload):
                self.requests.clear()
                arguments = ["base", "+record-upsert", "--base-token", "base",
                             "--table-id", "tbl", "--json", payload]
                status, stdout, stderr = self.invoke(arguments, [dict(code=0, data={})])
                self.assertEqual((status, stderr), (0, ""), stderr)
                self.assertEqual(json.loads(self.requests[-1][2]), json.loads(payload))

    def test_top_level_json_string_is_rejected_before_network(self):
        arguments = ["base", "+record-upsert", "--base-token", "base",
                     "--table-id", "tbl", "--json", '"--as"']
        status, stdout, stderr = self.invoke(arguments, [dict(code=0, data={})])
        envelope = self.local_error(status, stdout, stderr, 2)
        self.assertEqual(envelope["error"]["type"], "invalid_arguments")
        self.assertIn("nonempty JSON object", envelope["error"]["message"])
        self.assertEqual(self.requests, [])

    def test_missing_or_changed_config_fails_before_network(self):
        cases = []
        config = json.loads(json.dumps(self.config))
        config["issueTracker"].pop("app")
        cases.append((config, None, "issueTracker.app"))
        config = json.loads(json.dumps(self.config))
        config["issueTracker"]["app"] = None
        cases.append((config, None, "issueTracker.app"))
        config = json.loads(json.dumps(self.config))
        config.pop("envFile")
        cases.append((config, None, "envFile"))
        config = json.loads(json.dumps(self.config))
        config["issueTracker"]["provider"] = "none"
        cases.append((config, None, "issueTracker.app"))
        config = json.loads(json.dumps(self.config))
        config["issueTracker"]["identity"] = "user"
        cases.append((config, None, "issueTracker.app"))
        for config, digest, text in cases:
            with self.subTest(config=config):
                self.config = config
                self.write_config()
                arguments = ["base", "+table-get", "--base-token", "base",
                             "--table-id", "tbl"]
                if digest:
                    arguments = ["--config-sha256", digest, *arguments]
                status, stdout, stderr = self.invoke(arguments)
                envelope = self.local_error(status, stdout, stderr, 2)
                self.assertEqual(envelope["error"]["type"], "configuration")
                self.assertIn(text, envelope["error"]["message"])
                self.assertEqual(self.requests, [])

        self.config = json.loads(json.dumps(self.config))
        del self.config["issueTracker"]["app"]
        self.write_config()
        arguments = ["base", "+table-get", "--base-token", "base", "--table-id", "tbl"]
        status, stdout, stderr = self.invoke(["--config-sha256", "changed", *arguments])
        envelope = self.local_error(status, stdout, stderr, 2)
        self.assertIn("changed", envelope["error"]["message"])
        self.assertEqual(self.requests, [])

        (self.root / ".bottack/config.json").unlink()
        status, stdout, stderr = self.invoke(arguments)
        self.local_error(status, stdout, stderr, 2)
        self.assertEqual(self.requests, [])

    def test_forbidden_arguments_do_not_reach_network(self):
        cases = [
            [], ["base"], ["auth", "login"], ["config", "set"],
            ["profile", "use"], ["api", "request"], ["task", "+list"],
            ["base", "--help"], ["base", "+list", "--"],
            ["--", "--", "base", "+list"],
        ]
        flags = [
            ["--as", "bot"], ["--as", "user"], ["--as=bot"],
            ["--as=user"], ["--as="], ["-q", ".data"], ["-q.data"],
            ["--jq", ".data"], ["--jq=.data"], ["--jq="],
            ["--format", "json"], ["--format=json"], ["--format=text"],
            ["--output", "target"], ["--output=target"],
            ["--output-dir", "target"], ["--output-dir=target"],
            ["--output-file", "target"], ["--output-file=target"],
            ["--output-path", "target"], ["-o", "target"], ["-otarget"],
        ]
        cases.extend(["base", "+list", *flag] for flag in flags)
        for arguments in cases:
            with self.subTest(arguments=arguments):
                status, stdout, stderr = self.invoke(arguments)
                envelope = self.local_error(status, stdout, stderr, 2)
                self.assertEqual(envelope["error"]["type"], "invalid_arguments")
        self.assertEqual(self.requests, [])

    def test_record_list_validation_and_projection(self):
        payload = json.dumps({
            "logic": "and",
            "conditions": [["fldStatus", "intersects", ["待执行"]],
                           ["fldType", "intersects", ["任务"]]],
        }, ensure_ascii=False, separators=(",", ":"))
        arguments = [
            "base", "+record-list", "--base-token", "base", "--table-id", "tbl",
            "--offset", "3", "--limit", "10", "--filter-json", payload,
            "--field-id", "fldStatus", "--field-id", "fldType",
        ]
        status, stdout, stderr = self.invoke(arguments, [dict(code=0, data={"records": []})])
        self.assertEqual((status, stderr), (0, ""))
        path = self.requests[-1][1]
        from urllib.parse import parse_qs, urlsplit
        parsed = urlsplit(path)
        query = parse_qs(parsed.query)
        self.assertEqual(parsed.path, "/open-apis/base/v3/bases/base/tables/tbl/records")
        self.assertEqual(query["offset"], ["3"])
        self.assertEqual(query["field_id"], ["fldStatus", "fldType"])
        self.assertEqual(json.loads(query["filter"][0]), json.loads(payload))
        self.assertNotIn("view_id", query)
        before = len(self.requests)
        for invalid in (
                ["--filter-json", "{}"],
                ["--filter-json", "@payload.json"],
                ["--filter-json=" + payload],
                ["--filter-json", payload, "--filter-json", payload],
                ["--field-id=fldStatus"],
                ["--view-id", "vew"],
                ["--view-id=vew"],
                ["--filter-json", payload, "--view-id", "vew"],
                ["--filter-json", '{"logic":"and","conditions":[["fld","bad op",["x"]]]}'],
                ["--filter-json", payload, "--field-id", "../bad"]):
            with self.subTest(invalid=invalid):
                arguments = ["base", "+record-list", "--base-token", "base",
                             "--table-id", "tbl", *invalid]
                status, stdout, stderr = self.invoke(arguments)
                self.local_error(status, stdout, stderr, 2)
        self.assertEqual(len(self.requests), before)

    def test_view_hierarchy_and_v1_field_list_use_direct_paths(self):
        status, stdout, stderr = self.invoke(
            ["base", "+view-get-hierarchy", "--base-token", "base",
             "--table-id", "tbl", "--view-id", "vew"],
            [dict(code=0, data=dict(view=dict(view_id="vew")))])
        self.assertEqual((status, stderr), (0, ""))
        self.assertEqual(self.requests[-1][1],
                         "/open-apis/bitable/v1/apps/base/tables/tbl/views/vew")

        status, stdout, stderr = self.invoke(
            ["base", "+field-list-v1", "--base-token", "base", "--table-id", "tbl",
             "--page-size", "100", "--page-token", "nextPage"],
            [dict(code=0, data={"items": [], "has_more": False})])
        self.assertEqual((status, stderr), (0, ""))
        from urllib.parse import parse_qs, urlsplit
        parsed = urlsplit(self.requests[-1][1])
        self.assertEqual(parsed.path, "/open-apis/bitable/v1/apps/base/tables/tbl/fields")
        self.assertEqual(parse_qs(parsed.query),
                         {"page_size": ["100"], "page_token": ["nextPage"]})

        before = len(self.requests)
        invalid = [
            ["base", "+view-get-hierarchy", "--base-token", "base", "--table-id", "tbl",
             "--view-id", "vew", "--view-id", "other"],
            ["base", "+view-get-hierarchy", "--base-token", "base/../other",
             "--table-id", "tbl", "--view-id", "vew"],
            ["base", "+view-get-hierarchy", "--base-token", "base", "--table-id", "tbl",
             "--view-id", "vew", "--json", "{}"],
            ["base", "+view-get-hierarchy", "--base-token", "base", "--table-id", "tbl",
             "--view-id", "vew/other"],
            ["base", "+field-list-v1", "--base-token", "base",
             "--table-id", "tbl", "--page-size", "0"],
            ["base", "+field-list-v1", "--base-token", "base",
             "--table-id", "tbl", "--page-token", "bad token"],
            ["base", "+field-list-v1", "--base-token", "base",
             "--table-id", "tbl", "--page-token", "@file"],
        ]
        for arguments in invalid:
            with self.subTest(arguments=arguments):
                status, stdout, stderr = self.invoke(arguments)
                envelope = self.local_error(status, stdout, stderr, 2)
                self.assertEqual(envelope["error"]["type"], "invalid_arguments")
        for arguments in (
                ["base", "+view-get-hierarchy", "--base-token", "base", "--table-id", "tbl"],
                ["base", "+field-list-v1", "--base-token", "base"]):
            with self.subTest(arguments=arguments):
                status, stdout, stderr = self.invoke(arguments)
                envelope = self.local_error(status, stdout, stderr, 1)
                self.assertEqual(envelope["error"]["type"], "api_error")
        self.assertEqual(len(self.requests), before)

    def test_sensitive_fields_and_bearer_strings_are_redacted(self):
        secret_keys = ["appSecret", "app_secret", "accessToken", "access_token",
                       "refreshToken", "refresh_token", "Authorization", "client_secret"]
        data = {key: "sensitive_sentinel_" + key for key in secret_keys}
        data.update({
            "base_token": "base_resource_token", "file_token": "file_resource_token",
            "nested": [{"appSecret": "nested_sentinel"}],
            "message": "Request Authorization: Bearer bearer_sentinel failed",
            "other": "Authorization Bearer second_sentinel",
            "argv": ["argument_sentinel"], "env": {"X": "environment_sentinel"},
        })
        status, stdout, stderr = self.invoke(
            ["base", "+table-get", "--base-token", "base", "--table-id", "tbl"],
            [dict(code=0, data=data)])
        self.assertEqual((status, stderr), (0, ""))
        self.assertNotIn("sentinel", stdout)
        actual = json.loads(stdout)["data"]
        for key in secret_keys:
            self.assertEqual(actual[key], "[REDACTED]")
        self.assertEqual(actual["base_token"], "base_resource_token")
        self.assertEqual(actual["file_token"], "file_resource_token")
        self.assertEqual(actual["message"], "Request Authorization: Bearer [REDACTED] failed")

        self.assertEqual(
            lark_bot.sanitize("Authorization Bearer secret_value"),
            "Authorization Bearer [REDACTED]")

    def test_invalid_upstream_responses_never_report_success(self):
        cases = [
            ("secret_sentinel", "network_error"),
            ("[]", "api_error"),
            ('{"code":7,"msg":"secret_sentinel"}', "api_error"),
            ('{"msg":"secret_sentinel"}', "api_error"),
        ]
        for raw, kind in cases:
            with self.subTest(raw=raw):
                self.responses = []
                def handler(method, path, body, headers, raw=raw):
                    self.requests.append((method, path, body, headers))
                    if path == "/open-apis/auth/v3/tenant_access_token/internal":
                        return 200, json.dumps(self.auth)
                    return 200, raw
                FakeConnection.handler = staticmethod(handler)
                status, stdout, stderr = self.invoke(
                    ["base", "+table-get", "--base-token", "base", "--table-id", "tbl"])
                envelope = self.local_error(status, stdout, stderr, 1)
                self.assertEqual(envelope["error"]["type"], kind)
                self.assertNotIn("secret_sentinel", stderr)

    def test_auth_failure_is_terminal(self):
        def handler(method, path, body, headers):
            self.requests.append((method, path, body, headers))
            return 200, json.dumps({"code": 101, "msg": "secret_sentinel"})
        FakeConnection.handler = staticmethod(handler)
        status, stdout, stderr = self.invoke(
            ["base", "+table-get", "--base-token", "base", "--table-id", "tbl"])
        envelope = self.local_error(status, stdout, stderr, 1)
        self.assertEqual(envelope["error"]["type"], "api_error")
        self.assertEqual(len(self.requests), 1)
        self.assertNotIn("secret_sentinel", stderr)

    def test_confirmation_failure_is_not_retried_and_yes_is_required(self):
        arguments = ["base", "+field-delete", "--base-token", "base",
                     "--table-id", "tbl", "--field-id", "fld1"]
        status, stdout, stderr = self.invoke(arguments)
        envelope = self.local_error(status, stdout, stderr, 10)
        self.assertEqual(envelope["error"]["type"], "confirmation")
        self.assertNotIn("write_may_have_occurred", envelope["error"])
        self.assertEqual(self.requests, [])

        status, stdout, stderr = self.invoke([*arguments, "--yes"], [dict(code=0, data={})])
        self.assertEqual((status, stderr), (0, ""))
        self.assertEqual([request[:2] for request in self.requests], [
            ("POST", "/open-apis/auth/v3/tenant_access_token/internal"),
            ("DELETE", "/open-apis/base/v3/bases/base/tables/tbl/fields/fld1"),
        ])

    def test_uncertain_update_is_not_retried(self):
        def handler(method, path, body, headers):
            self.requests.append((method, path, body, headers))
            if path == "/open-apis/auth/v3/tenant_access_token/internal":
                return 200, json.dumps(self.auth)
            raise OSError("secret_sentinel")
        FakeConnection.handler = staticmethod(handler)
        status, stdout, stderr = self.invoke(
            ["base", "+record-upsert", "--base-token", "base", "--table-id", "tbl",
             "--record-id", "rec1", "--json", '{"fldA":"done"}'])
        envelope = self.local_error(status, stdout, stderr, 1)
        self.assertTrue(envelope["error"]["write_may_have_occurred"])
        self.assertIn("did not retry", envelope["error"]["hint"])
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[-1][0], "PATCH")
        self.assertNotIn("secret_sentinel", stderr)

        def failing_read(method, path, body, headers):
            self.requests.append((method, path, body, headers))
            if path == "/open-apis/auth/v3/tenant_access_token/internal":
                return 200, json.dumps(self.auth)
            raise OSError("secret_sentinel")
        FakeConnection.handler = staticmethod(failing_read)
        status, stdout, stderr = self.invoke(
            ["base", "+table-get", "--base-token", "base", "--table-id", "tbl"])
        envelope = self.local_error(status, stdout, stderr, 1)
        self.assertNotIn("write_may_have_occurred", envelope["error"])


if __name__ == "__main__":
    unittest.main()

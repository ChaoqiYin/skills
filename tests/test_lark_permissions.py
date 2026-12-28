"""Offline application permission checks for the issue tracker."""

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/bottack/skills/lark-issue-tracker/scripts"
with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
    import check_permissions as permissions


class PermissionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / ".bottack").mkdir()
        self.config = self.root / ".bottack/config.json"
        self.tracker = dict(provider="lark-base", identity="bot",
                            app=dict(appIdEnv="${APP_ID}", appSecretEnv="${APP_SECRET}"))
        (self.root / ".env").write_text("APP_ID=cli_example\nAPP_SECRET=sentinel\n")
        self.scopes = [dict(scope=name, token_types=["tenant"]) for name in permissions.REQUIRED]
        self.data = {"app": {"scopes": self.scopes}}
        mock = patch("http.client.HTTPSConnection")
        self.addCleanup(mock.stop)
        self.HTTPSConnection = mock.start()

    def invoke(self, expected, *flags):
        self.config.write_text(json.dumps(dict(issueTracker=self.tracker, envFile=".env")))
        original = self.config.read_bytes()
        response = self.HTTPSConnection.return_value.getresponse.return_value
        response.status = 200
        response.read.side_effect = [
            json.dumps(dict(code=0, tenant_access_token="sentinel")),
            json.dumps(dict(code=0, data=self.data)),
        ]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            status = permissions.main(["--project", str(self.root), *flags])
        self.assertEqual(status, expected, out.getvalue())
        self.assertNotIn("sentinel", out.getvalue())
        self.assertEqual(original, self.config.read_bytes())
        return json.loads(out.getvalue())

    def test_success_only_reads_application(self):
        self.assertEqual(self.invoke(0)["status"], "ok")
        auth, read = self.HTTPSConnection.return_value.request.call_args_list
        self.assertEqual(auth.args[:2], ("POST", "/open-apis/auth/v3/tenant_access_token/internal"))
        self.assertEqual(read.args[:2], ("GET", "/open-apis/application/v6/applications/cli_example?lang=zh_cn"))
        self.assertEqual(self.HTTPSConnection.return_value.request.call_count, 2)

    def test_missing_scopes_include_only_requested_operations(self):
        self.scopes[:] = [item for item in self.scopes if item["scope"] != "base:record:update"]
        self.scopes.append(dict(scope="base:record:update", token_types=["user"]))
        self.assertEqual(self.invoke(1)["missing_scopes"], ["base:record:update"])
        self.assertCountEqual(self.invoke(1, "--reset", "--wiki")["missing_scopes"], [
            "base:record:update", "wiki:node:read", "base:field:create", "base:field:update", "base:field:delete"])

    def test_comments_and_replies_require_both_operations(self):
        read, create = "docs:document.comment:read", "docs:document.comment:create"
        write = "docs:document.comment:write_only"
        other = [item for item in self.scopes if item["scope"] not in (read, create)]
        for granted, missing in [
            ([], [read, create]),
            ([write], [read, create]),
            (["drive:drive"], [create]),
            ([write, "drive:drive"], []),
            ([write, "drive:drive:readonly"], []),
            ([write, "docs:doc"], [read]),
            ([read, write, "sheets:spreadsheet"], []),
        ]:
            with self.subTest(granted=granted):
                self.scopes[:] = other + [dict(scope=name, token_types=["tenant"]) for name in granted]
                self.assertEqual(self.invoke(1 if missing else 0)["missing_scopes"], missing)
        self.scopes[-1].pop("token_types")
        self.assertEqual(self.invoke(2)["unverified_scopes"], [create])

    def test_untyped_permissions_do_not_count_as_granted_or_missing(self):
        self.tracker["url"] = "https://example.feishu.cn/wiki/sample"
        self.assertEqual(self.invoke(0, "--base")["status"], "ok")
        self.scopes[0].pop("token_types")
        result = self.invoke(2)
        self.assertEqual(result["unverified_scopes"], ["base:table:read"])
        self.assertEqual(result["missing_scopes"], ["wiki:node:read"])

    def test_disabled_tracker_needs_no_credentials_and_missing_config_is_unverified(self):
        self.tracker["provider"] = "none"
        self.assertEqual(self.invoke(0)["status"], "skipped")
        self.HTTPSConnection.assert_not_called()
        self.tracker["provider"] = "lark-base"
        (self.root / ".env").unlink()
        self.assertEqual(self.invoke(2)["error"], "configuration")
        self.HTTPSConnection.assert_not_called()
        (self.root / ".env").write_text("APP_ID=cli_example\nAPP_SECRET=sentinel\n")
        self.tracker.pop("app")
        self.assertEqual(self.invoke(2)["error"], "configuration")
        self.HTTPSConnection.assert_not_called()

    def test_user_attachment_download_scope_only_applies_when_mapped(self):
        scope = "docs:document.media:download"
        self.tracker["fields"] = dict(attachments="fldDelivery")
        self.assertEqual(self.invoke(0)["status"], "ok")
        self.tracker["fields"]["userAttachments"] = "fldUser"
        self.assertEqual(self.invoke(1)["missing_scopes"], [scope])
        self.scopes.append(dict(scope=scope))
        result = self.invoke(2)
        self.assertEqual(result["unverified_scopes"], [scope])
        self.scopes[-1] = dict(scope=scope, token_types=["tenant"])
        self.assertEqual(self.invoke(0)["status"], "ok")
        for alternative in ("drive:drive:readonly", "drive:drive"):
            self.scopes[-1] = dict(scope=alternative, token_types=["tenant"])
            self.assertEqual(self.invoke(0)["status"], "ok")
        self.tracker["fields"]["userAttachments"] = None
        self.scopes.pop()
        self.assertEqual(self.invoke(0)["status"], "ok")

    def test_invalid_response_and_network_failure_are_not_missing_permissions(self):
        for data in ({"error": "sentinel"}, {"app": {"scopes": "sentinel"}}):
            self.data = data
            result = self.invoke(2)
            self.assertEqual(result["status"], "unverified")
            self.assertNotIn("missing_scopes", result)
        self.HTTPSConnection.return_value.request.side_effect = OSError("sentinel")
        self.assertEqual(self.invoke(2)["error"], "network_error")

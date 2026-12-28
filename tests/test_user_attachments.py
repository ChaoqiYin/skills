"""Offline tests for user attachment metadata, downloads, and run cache writes."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins/bottack/skills/lark-issue-tracker/scripts"
RESOURCES = ROOT / "plugins/bottack/skills/cleanup/scripts/resources.py"
with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
    import user_attachments as attachments


class FakeResponse:
    def __init__(self, status, body=b"", headers=None):
        self.status = status
        self.body = body
        self.headers = headers or {}
        self.position = 0

    def read(self, amount=None):
        if amount is None:
            data = self.body[self.position:]
            self.position = len(self.body)
            return data
        data = self.body[self.position:self.position + amount]
        self.position += len(data)
        return data

    def getheader(self, name, default=None):
        for key, value in self.headers.items():
            if key.lower() == name.lower():
                return value
        return default


class FakeConnection:
    handler = None

    def __init__(self, *args, **kwargs):
        self.response = None

    def request(self, method, path, body=None, headers=None):
        self.response = FakeConnection.handler(method, path, body, headers)

    def getresponse(self):
        status, body, *rest = self.response
        return FakeResponse(status, body, rest[0] if rest else None)

    def close(self):
        pass


class UserAttachmentTests(unittest.TestCase):
    TASK = "base/tbl1/rec1"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / ".bottack").mkdir()
        (self.root / ".env.local").write_text("APP_ID=app\nAPP_SECRET=private_sentinel\n")
        self.run = None
        self.files = [
            dict(file_token="tokA", name="first.png", size=3, extra_info='{"a":"extra-A"}'),
            dict(file_token="tokB", name="second.pdf", size=4, extra_info='{"b":"extra-B"}'),
        ]
        self.other_fields = {"fldDelivery": [
            dict(file_token="tokDelivery", name="delivery.mp4", size=2, extra_info="delivery-extra")
        ]}
        self.auth_calls = 0
        self.media_calls = []
        self.metadata_calls = []
        self.lock = threading.Lock()

    def configure(self, fields=None):
        tracker = dict(provider="lark-base", identity="bot", baseToken="base", tableId="tbl1",
                       fields=fields or dict(attachments="fldDelivery", userAttachments="fldUser"),
                       app=dict(appIdEnv="${APP_ID}", appSecretEnv="${APP_SECRET}"))
        config = dict(issueTracker=tracker, envFile=".env.local")
        (self.root / ".bottack/config.json").write_text(json.dumps(config))

    def init_run(self, task=None, seal=False, version="v1"):
        task = task or self.TASK
        result = subprocess.run(
            [sys.executable, "-B", str(RESOURCES), "--project", str(self.root), "init", task],
            capture_output=True, text=True, check=True)
        record = json.loads(result.stdout)
        run = Path(record["directory"])
        if seal:
            subprocess.run(
                [sys.executable, "-B", str(RESOURCES), "--project", str(self.root),
                 "seal", run.name, task, version], capture_output=True, text=True, check=True)
        return run

    def network(self, media_handler=None):
        test = self

        def handle(method, path, body, headers):
            if path == "/open-apis/auth/v3/tenant_access_token/internal":
                with test.lock:
                    test.auth_calls += 1
                return 200, json.dumps(dict(code=0, tenant_access_token="tenant_sentinel",
                                            expire=7200)).encode()
            if path == "/open-apis/base/v3/bases/base/tables/tbl1/get_attachments":
                payload = json.loads(body)
                with test.lock:
                    test.metadata_calls.append((method, path, payload, headers))
                cells = dict(fldUser=test.files, **test.other_fields)
                data = dict(attachments={"rec1": cells})
                return 200, json.dumps(dict(code=0, data=data)).encode()
            parsed = urlsplit(path)
            if parsed.path.startswith("/open-apis/drive/v1/medias/") and parsed.path.endswith("/download"):
                token = parsed.path.split("/")[-2]
                query = parse_qs(parsed.query, keep_blank_values=True)
                with test.lock:
                    test.media_calls.append((token, query.get("extra"), headers))
                if media_handler:
                    return media_handler(token, query, headers)
                content = {"tokA": b"abc", "tokB": b"wxyz"}.get(token, b"")
                return 200, content
            raise AssertionError(f"Unexpected request: {method} {path}")

        FakeConnection.handler = staticmethod(handle)
        patcher = patch("http.client.HTTPSConnection", FakeConnection)
        patcher.start()
        self.addCleanup(patcher.stop)

    def invoke(self, arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = attachments.main(["--project", str(self.root), *arguments])
        self.assertNotIn("private_sentinel", stdout.getvalue() + stderr.getvalue())
        self.assertNotIn("tenant_sentinel", stdout.getvalue() + stderr.getvalue())
        return status, stdout.getvalue(), stderr.getvalue()

    def download_args(self, *tokens, task=None, run=None, extra=()):
        arguments = ["download", "--record-id", "rec1", "--task", task or self.TASK,
                     "--run", (run or self.run).name]
        for token in tokens:
            arguments.extend(["--file-token", token])
        arguments.extend(extra)
        return arguments

    def test_metadata_direct_reads_configured_field_and_hides_extra(self):
        self.configure()
        self.network()
        status, stdout, stderr = self.invoke(["metadata", "--record-id", "rec1", "--field-id", "fldUser"])
        self.assertEqual(status, 0, stderr)
        data = json.loads(stdout)["data"]
        self.assertEqual(data["fieldId"], "fldUser")
        self.assertEqual([item["fileToken"] for item in data["files"]], ["tokA", "tokB"])
        self.assertEqual([item["name"] for item in data["files"]], ["first.png", "second.pdf"])
        self.assertNotIn("extra-A", stdout)
        self.assertNotIn("extra_info", stdout)
        self.assertNotIn("tokDelivery", stdout)
        method, path, payload, headers = self.metadata_calls[0]
        self.assertEqual((method, path), (
            "POST", "/open-apis/base/v3/bases/base/tables/tbl1/get_attachments"))
        self.assertEqual(payload, {"record_id_list": ["rec1"]})
        self.assertEqual(headers["Authorization"], "Bearer tenant_sentinel")
        self.assertEqual(self.media_calls, [])

    def test_metadata_rejects_delivery_or_unconfigured_field_arguments(self):
        self.configure()
        self.network()
        status, stdout, stderr = self.invoke(
            ["metadata", "--record-id", "rec1", "--field-id", "fldDelivery"])
        self.assertEqual(status, 2)
        self.assertEqual(stdout, "")
        self.assertIn("userAttachments", stderr)
        self.assertEqual(self.metadata_calls, [])
        self.configure(fields=dict(attachments="fldDelivery", userAttachments="fldDelivery"))
        status, stdout, stderr = self.invoke(["metadata", "--record-id", "rec1"])
        self.assertEqual(status, 2)
        self.assertIn("must not reuse", stderr)
        self.assertEqual(self.metadata_calls, [])

    def test_latest_single_selection_downloads_only_that_file_once(self):
        self.configure()
        self.network()
        self.run = self.init_run()
        status, stdout, stderr = self.invoke(self.download_args(
            "tokA", extra=("--source-comment-id", "comment42")))
        self.assertEqual(status, 0, stderr)
        result = json.loads(stdout)["data"]
        self.assertTrue(result["ok"])
        self.assertEqual(result["sourceCommentId"], "comment42")
        self.assertEqual(len(result["files"]), 1)
        entry = result["files"][0]
        self.assertEqual(entry["status"], "downloaded")
        self.assertEqual(entry["path"],
                         f".bottack/resources/{self.run.name}/cache/user-attachments/tokA-first.png")
        self.assertEqual((self.root / entry["path"]).read_bytes(), b"abc")
        self.assertEqual(len(self.media_calls), 1)
        self.assertEqual(self.media_calls[0][0], "tokA")
        self.assertEqual(self.media_calls[0][1], ['{"a":"extra-A"}'])
        self.assertNotIn("extra-A", stdout)
        self.assertFalse((self.root / entry["path"].replace("tokA-first.png", "tokB-second.pdf")).exists())

    def test_download_requires_explicit_valid_membership(self):
        self.configure()
        self.network()
        self.run = self.init_run()
        for tokens in ((), ("tokDelivery",), ("missing",), ("tokA", "tokA")):
            arguments = ["download", "--record-id", "rec1", "--task", self.TASK,
                         "--run", self.run.name]
            for token in tokens:
                arguments.extend(["--file-token", token])
            with self.subTest(tokens=tokens):
                try:
                    status, stdout, stderr = self.invoke(arguments)
                except SystemExit as error:
                    status, stdout, stderr = error.code, "", str(error)
                self.assertNotEqual(status, 0)
                self.assertNotIn("extra", stderr)
        self.assertEqual(self.media_calls, [])
        self.assertEqual(list((self.run / "cache/user-attachments").glob("*")), [])

    def test_each_file_uses_its_own_extra_parameter(self):
        self.configure()
        self.network()
        self.run = self.init_run()
        status, stdout, stderr = self.invoke(self.download_args("tokA", "tokB"))
        self.assertEqual(status, 0, stderr)
        result = json.loads(stdout)["data"]
        self.assertEqual([item["status"] for item in result["files"]], ["downloaded", "downloaded"])
        extras = {token: extra for token, extra, _ in self.media_calls}
        self.assertEqual(extras["tokA"], ['{"a":"extra-A"}'])
        self.assertEqual(extras["tokB"], ['{"b":"extra-B"}'])
        self.assertEqual(len(self.media_calls), 2)
        paths = {item["fileToken"]: self.root / item["path"] for item in result["files"]}
        self.assertEqual(paths["tokA"].read_bytes(), b"abc")
        self.assertEqual(paths["tokB"].read_bytes(), b"wxyz")

    def test_rate_limiter_spaces_requests_to_five_per_second(self):
        clock = [0.0]
        waits = []

        def sleep(seconds):
            waits.append(seconds)
            clock[0] += seconds

        limiter = attachments.RateLimiter(interval=0.2, clock=lambda: clock[0], sleep=sleep)
        starts = []
        for unused in range(6):
            limiter.acquire()
            starts.append(clock[0])
        for index, value in enumerate(starts):
            self.assertAlmostEqual(value, index * 0.2, places=6)
        self.assertEqual(len(waits), 5)

    def test_concurrent_downloads_respect_parallel_limit(self):
        self.configure()
        self.files[:] = [dict(file_token=f"tok{i}", name=f"f{i}.bin", size=1,
                              extra_info=f"e{i}") for i in range(4)]
        active = [0, 0]
        lock = threading.Lock()

        def media(token, query, headers):
            with lock:
                active[0] += 1
                active[1] = max(active[1], active[0])
            time.sleep(0.05)
            with lock:
                active[0] -= 1
            return 200, b"x"

        self.network(media)
        self.run = self.init_run()
        config, tracker = attachments.load_project(self.root)
        limiter = attachments.RateLimiter(interval=0, clock=lambda: 0.0, sleep=lambda value: None)
        data = attachments.download(
            config, self.root, tracker, "rec1", self.TASK, self.run.name,
            ["tok0", "tok1", "tok2", "tok3"], concurrency=2, limiter=limiter)
        self.assertTrue(data["ok"])
        self.assertLessEqual(active[1], 2)
        self.assertEqual(active[1], 2)
        self.assertEqual(len(self.media_calls), 4)

    def test_concurrency_flag_rejects_out_of_range_values(self):
        self.configure()
        self.network()
        self.run = self.init_run()
        status, stdout, stderr = self.invoke(self.download_args("tokA", extra=("--concurrency", "0")))
        self.assertEqual(status, 2)
        self.assertIn("Concurrency", stderr)
        status, stdout, stderr = self.invoke(self.download_args(
            "tokA", extra=("--concurrency", str(attachments.MAX_CONCURRENCY + 1))))
        self.assertEqual(status, 2)
        self.assertEqual(self.media_calls, [])

    def test_rate_limit_backoff_retries_only_failed_file(self):
        self.configure()
        attempts = {"tokA": 0, "tokB": 0}

        def media(token, query, headers):
            attempts[token] += 1
            if token == "tokA" and attempts[token] == 1:
                return 429, b""
            return 200, b"abc" if token == "tokA" else b"wxyz"

        self.network(media)
        self.run = self.init_run()
        config, tracker = attachments.load_project(self.root)
        sleeps = []
        limiter = attachments.RateLimiter(interval=0, clock=lambda: 0.0, sleep=lambda value: None)
        data = attachments.download(
            config, self.root, tracker, "rec1", self.TASK, self.run.name,
            ["tokA", "tokB"], concurrency=1, limiter=limiter, sleeper=sleeps.append)
        self.assertTrue(data["ok"])
        self.assertEqual(attempts, {"tokA": 2, "tokB": 1})
        self.assertEqual(sleeps, [0.5])
        self.assertEqual([item["status"] for item in data["files"]], ["downloaded", "downloaded"])

    def test_bounded_retry_reports_per_file_failure_without_partial_file(self):
        self.configure()
        attempts = {"tokA": 0, "tokB": 0}

        def media(token, query, headers):
            attempts[token] += 1
            if token == "tokA":
                return 429, b""
            return 200, b"wxyz"

        self.network(media)
        self.run = self.init_run()
        config, tracker = attachments.load_project(self.root)
        sleeps = []
        limiter = attachments.RateLimiter(interval=0, clock=lambda: 0.0, sleep=lambda value: None)
        data = attachments.download(
            config, self.root, tracker, "rec1", self.TASK, self.run.name,
            ["tokA", "tokB"], concurrency=2, limiter=limiter, sleeper=sleeps.append)
        self.assertFalse(data["ok"])
        self.assertEqual(attempts, {"tokA": attachments.MAX_ATTEMPTS, "tokB": 1})
        self.assertEqual(sleeps, [0.5, 1.0])
        files = {item["fileToken"]: item for item in data["files"]}
        self.assertEqual(files["tokA"]["status"], "failed")
        self.assertEqual(files["tokA"]["error"]["type"], "rate_limit")
        self.assertEqual(files["tokB"]["status"], "downloaded")
        cache = self.run / "cache/user-attachments"
        self.assertEqual([path.name for path in cache.iterdir()], ["tokB-second.pdf"])

    def test_resume_reuses_cached_file_and_redownloads_after_removal(self):
        self.configure()
        self.network()
        self.run = self.init_run()
        status, stdout, stderr = self.invoke(self.download_args("tokA"))
        self.assertEqual(status, 0, stderr)
        path = self.root / json.loads(stdout)["data"]["files"][0]["path"]
        self.assertEqual(len(self.media_calls), 1)
        status, stdout, stderr = self.invoke(self.download_args("tokA"))
        self.assertEqual(status, 0, stderr)
        self.assertEqual(json.loads(stdout)["data"]["files"][0]["status"], "cached")
        self.assertEqual(len(self.media_calls), 1)
        path.unlink()
        status, stdout, stderr = self.invoke(self.download_args("tokA"))
        self.assertEqual(status, 0, stderr)
        self.assertEqual(json.loads(stdout)["data"]["files"][0]["status"], "downloaded")
        self.assertEqual(len(self.media_calls), 2)
        self.assertTrue(path.is_file())

    def test_download_uses_selected_field_extra_for_shared_token(self):
        self.configure()
        self.files[:] = [
            dict(file_token="tokShared", name="first.png", size=3, extra_info="user-extra"),
            dict(file_token="tokPlain", name="second.pdf", size=4),
        ]
        self.other_fields = {"fldDelivery": [
            dict(file_token="tokShared", name="delivery.mp4", size=2, extra_info="delivery-extra")]}
        self.network(lambda token, query, headers: (
            200, b"abc" if token == "tokShared" else b"wxyz"))
        self.run = self.init_run()
        status, stdout, stderr = self.invoke(
            self.download_args("tokShared", "tokPlain"))
        self.assertEqual(status, 0, stderr)
        extras = {token: extra for token, extra, _ in self.media_calls}
        self.assertEqual(extras["tokShared"], ["user-extra"])
        self.assertIsNone(extras["tokPlain"])
        self.assertNotIn("delivery-extra", stdout + stderr)

    def test_malformed_metadata_response_fails_without_leaking_payload(self):
        self.configure()
        leaked = b'{"code":0,"data":{"attachments":{"rec1":{"fldUser":"private_sentinel"}}}}'

        def handle(method, path, body, headers):
            if path == "/open-apis/auth/v3/tenant_access_token/internal":
                return 200, json.dumps(dict(code=0, tenant_access_token="tenant_sentinel",
                                            expire=7200)).encode()
            if path == "/open-apis/base/v3/bases/base/tables/tbl1/get_attachments":
                return 200, leaked
            raise AssertionError(f"Unexpected request: {method} {path}")

        FakeConnection.handler = staticmethod(handle)
        with patch("http.client.HTTPSConnection", FakeConnection):
            status, stdout, stderr = self.invoke(["metadata", "--record-id", "rec1"])
        self.assertEqual(status, 1)
        self.assertEqual(stdout, "")
        self.assertIn("Invalid attachment metadata", stderr)
        self.assertNotIn("private_sentinel", stderr)

    def test_missing_app_or_env_file_fails_without_network(self):
        FakeConnection.handler = staticmethod(
            lambda *args: self.fail("Unexpected network request"))
        patcher = patch("http.client.HTTPSConnection", FakeConnection)
        patcher.start()
        self.addCleanup(patcher.stop)
        config = {
            "envFile": ".env.local",
            "issueTracker": dict(
                provider="lark-base", identity="bot", baseToken="base", tableId="tbl1",
                fields=dict(attachments="fldDelivery", userAttachments="fldUser")),
        }
        (self.root / ".bottack/config.json").write_text(json.dumps(config))
        status, stdout, stderr = self.invoke(["metadata", "--record-id", "rec1"])
        self.assertEqual(status, 2)
        self.assertEqual(stdout, "")
        self.assertIn("issueTracker.app", stderr)
        config["issueTracker"]["app"] = dict(
            appIdEnv="${APP_ID}", appSecretEnv="${APP_SECRET}")
        config.pop("envFile")
        (self.root / ".bottack/config.json").write_text(json.dumps(config))
        status, stdout, stderr = self.invoke(["metadata", "--record-id", "rec1"])
        self.assertEqual(status, 2)
        self.assertIn("envFile", stderr)
        status, stdout, stderr = self.invoke(self.download_args(
            "tokA", task=self.TASK, run=Path("run1")))
        self.assertEqual(status, 2)
        self.assertIn("envFile", stderr)

    def test_run_and_task_binding_and_unsafe_cache_paths(self):
        self.configure()
        self.network()
        self.run = self.init_run()
        status, stdout, stderr = self.invoke(self.download_args(
            "tokA", task="other/task", run=self.run))
        self.assertEqual(status, 2)
        self.assertIn("Invalid run binding", stderr)
        status, stdout, stderr = self.invoke(self.download_args("tokA"))
        self.assertEqual(status, 0, stderr)
        self.assertEqual(len(self.media_calls), 1)

        other = self.init_run(task="other/task", seal=True)
        status, stdout, stderr = self.invoke(self.download_args("tokA", task=self.TASK, run=other))
        self.assertEqual(status, 2)
        self.assertEqual(len(self.media_calls), 1)

        wrong = self.init_run(task="base/tbl1/rec2")
        status, stdout, stderr = self.invoke(self.download_args(
            "tokA", task="base/tbl1/rec2", run=wrong))
        self.assertEqual(status, 2)
        self.assertIn("does not match the project table and record", stderr)
        self.assertEqual(len(self.media_calls), 1)

        legacy = self.init_run(task="legacy task")
        status, stdout, stderr = self.invoke(self.download_args(
            "tokA", task="legacy task", run=legacy))
        self.assertEqual(status, 2)
        self.assertIn("verified record binding", stderr)
        self.assertEqual(len(self.media_calls), 1)

        handoff = subprocess.run([
            sys.executable, "-B", str(ROOT / "plugins/bottack/skills/bot-mode/scripts/handoff.py"),
            "init", "--project-root", str(self.root), "--task-id", "legacy task",
            "--run-id", "run1", "--issue-key", "binding", "--phase", "other",
            "--category", "other", "--summary", "Legacy binding",
            "--attempt", "Inspect", "--attempt-result", "Bound",
            "--evidence", "record", "--condition", "Ready", "--next-step", "Download",
            "--base-token", "base", "--table-id", "tbl1", "--record-id", "rec1",
        ], capture_output=True, text=True, check=True)
        self.assertTrue(Path(json.loads(handoff.stdout)["path"]).is_file())
        status, stdout, stderr = self.invoke(self.download_args(
            "tokA", task="legacy task", run=legacy))
        self.assertEqual(status, 0, stderr)
        self.assertEqual(json.loads(stdout)["data"]["files"][0]["status"], "downloaded")
        self.assertEqual(len(self.media_calls), 2)

        bad = self.init_run(task=self.TASK + "0")
        outside = self.root / "outside"
        outside.mkdir()
        (bad / "cache/user-attachments").symlink_to(outside, target_is_directory=True)
        status, stdout, stderr = self.invoke(self.download_args(
            "tokA", task=self.TASK + "0", run=bad))
        self.assertEqual(status, 2)
        self.assertEqual(list(outside.iterdir()), [])

    def test_generated_names_prevent_traversal_and_collisions(self):
        self.configure()
        self.files[:] = [
            dict(file_token="tokA", name="../../outside.png", size=3, extra_info="eA"),
            dict(file_token="tokB", name="..\\..\\outside.png", size=4, extra_info="eB"),
        ]
        self.network()
        self.run = self.init_run()
        status, stdout, stderr = self.invoke(self.download_args("tokA", "tokB"))
        self.assertEqual(status, 0, stderr)
        result = json.loads(stdout)["data"]
        cache = (self.run / "cache/user-attachments").resolve()
        for item in result["files"]:
            path = self.root / item["path"]
            self.assertEqual(path.resolve().parent, cache)
            self.assertTrue(path.is_file())
        self.assertFalse((self.root / "outside.png").exists())
        self.assertNotEqual(result["files"][0]["path"], result["files"][1]["path"])

    def test_metadata_size_checks_cache_and_downloads(self):
        self.configure()
        state = {"attempts": 0}

        def media(token, query, headers):
            state["attempts"] += 1
            if state["attempts"] <= 2:
                return 200, b"x"
            return 200, b"abc"

        self.files[:] = [dict(file_token="tokA", name="first.png", size=3, extra_info="eA")]
        self.network(media)
        self.run = self.init_run()
        config, tracker = attachments.load_project(self.root)
        sleeps = []
        limiter = attachments.RateLimiter(interval=0, clock=lambda: 0.0, sleep=lambda value: None)
        data = attachments.download(
            config, self.root, tracker, "rec1", self.TASK, self.run.name,
            ["tokA"], limiter=limiter, sleeper=sleeps.append)
        self.assertTrue(data["ok"])
        self.assertEqual(state["attempts"], 3)
        self.assertEqual(sleeps, [0.5, 1.0])
        path = self.root / data["files"][0]["path"]
        self.assertEqual(path.read_bytes(), b"abc")
        path.write_bytes(b"abc")
        status, stdout, stderr = self.invoke(self.download_args("tokA"))
        self.assertEqual(status, 0, stderr)
        self.assertEqual(json.loads(stdout)["data"]["files"][0]["status"], "cached")
        path.write_bytes(b"x")
        status, stdout, stderr = self.invoke(self.download_args("tokA"))
        self.assertEqual(status, 0, stderr)
        entry = json.loads(stdout)["data"]["files"][0]
        self.assertEqual(entry["status"], "downloaded")
        self.assertEqual(entry["size"], 3)
        self.assertEqual(path.read_bytes(), b"abc")
        self.assertFalse(any(child.name.startswith(".partial-")
                             for child in (self.run / "cache/user-attachments").iterdir()))

    def test_size_mismatch_fails_without_publishing_and_cleans_partial(self):
        self.configure()
        self.files[:] = [dict(file_token="tokA", name="first.png", size=3, extra_info="eA")]
        self.network(lambda token, query, headers: (200, b"x"))
        self.run = self.init_run()
        config, tracker = attachments.load_project(self.root)
        limiter = attachments.RateLimiter(interval=0, clock=lambda: 0.0, sleep=lambda value: None)
        data = attachments.download(
            config, self.root, tracker, "rec1", self.TASK, self.run.name,
            ["tokA"], limiter=limiter, sleeper=lambda value: None)
        self.assertFalse(data["ok"])
        self.assertEqual(data["files"][0]["error"]["type"], "size_mismatch")
        self.assertEqual(list((self.run / "cache/user-attachments").iterdir()), [])

    def test_json_error_response_is_not_published_but_json_attachment_is(self):
        self.configure()
        error_body = json.dumps({"code": 99991663, "msg": "invalid token"}).encode()
        self.files[:] = [dict(file_token="tokA", name="result.json",
                              size=None, extra_info="eA")]
        self.network(lambda token, query, headers: (
            200, error_body, {"Content-Type": "application/json; charset=utf-8"}))
        self.run = self.init_run()
        config, tracker = attachments.load_project(self.root)
        limiter = attachments.RateLimiter(interval=0, clock=lambda: 0.0, sleep=lambda value: None)
        data = attachments.download(
            config, self.root, tracker, "rec1", self.TASK, self.run.name,
            ["tokA"], limiter=limiter, sleeper=lambda value: None)
        self.assertFalse(data["ok"])
        self.assertEqual(data["files"][0]["error"]["type"], "api_error")
        cache = self.run / "cache/user-attachments"
        self.assertEqual(list(cache.iterdir()), [])

        content = json.dumps({"code": 3, "message": "ordinary user value"}).encode()
        self.files[:] = [dict(file_token="tokB", name="result.json",
                              size=len(content), extra_info="eB")]
        self.media_calls.clear()
        self.network(lambda token, query, headers: (
            200, content, {"Content-Type": "application/json; charset=utf-8",
                           "Content-Disposition": 'attachment; filename="result.json"'}))
        data = attachments.download(
            config, self.root, tracker, "rec1", self.TASK, self.run.name,
            ["tokB"], limiter=limiter, sleeper=lambda value: None)
        self.assertTrue(data["ok"])
        self.assertEqual((self.root / data["files"][0]["path"]).read_bytes(), content)

        self.files[:] = [dict(file_token="tokB", name="result.json",
                              size=None, extra_info="eB")]
        (self.root / data["files"][0]["path"]).unlink()
        self.media_calls.clear()
        self.network(lambda token, query, headers: (
            200, content, {"Content-Type": "application/octet-stream"}))
        data = attachments.download(
            config, self.root, tracker, "rec1", self.TASK, self.run.name,
            ["tokB"], limiter=limiter, sleeper=lambda value: None)
        self.assertTrue(data["ok"])
        self.assertEqual((self.root / data["files"][0]["path"]).read_bytes(), content)

    def test_short_content_length_response_is_rejected_without_metadata_size(self):
        self.configure()
        self.files[:] = [dict(file_token="tokA", name="first.png",
                              size=None, extra_info="eA")]
        self.network(lambda token, query, headers: (
            200, b"123", {"Content-Length": "1024",
                          "Content-Type": "application/octet-stream"}))
        self.run = self.init_run()
        config, tracker = attachments.load_project(self.root)
        limiter = attachments.RateLimiter(interval=0, clock=lambda: 0.0, sleep=lambda value: None)
        data = attachments.download(
            config, self.root, tracker, "rec1", self.TASK, self.run.name,
            ["tokA"], limiter=limiter, sleeper=lambda value: None)
        self.assertFalse(data["ok"])
        self.assertEqual(data["files"][0]["error"]["type"], "size_mismatch")
        self.assertEqual(list((self.run / "cache/user-attachments").iterdir()), [])

    def test_attachment_content_disposition_preserves_json_payload(self):
        self.configure()
        content = json.dumps({"code": 1, "message": "fixture"}).encode()
        self.files[:] = [dict(file_token="tokA", name="test.json",
                              size=None, extra_info="eA")]
        self.network(lambda token, query, headers: (
            200, content, {"Content-Length": str(len(content)),
                           "Content-Type": "application/json",
                           "Content-Disposition": 'attachment; filename="test.json"'}))
        self.run = self.init_run()
        config, tracker = attachments.load_project(self.root)
        limiter = attachments.RateLimiter(interval=0, clock=lambda: 0.0, sleep=lambda value: None)
        data = attachments.download(
            config, self.root, tracker, "rec1", self.TASK, self.run.name,
            ["tokA"], limiter=limiter, sleeper=lambda value: None)
        self.assertTrue(data["ok"])
        self.assertEqual((self.root / data["files"][0]["path"]).read_bytes(), content)

    def test_error_json_is_rejected_when_size_matches_metadata(self):
        self.configure()
        error_body = json.dumps({"code": 99991400, "msg": "rate limited"}).encode()
        self.files[:] = [dict(file_token="tokA", name="result.json",
                              size=len(error_body), extra_info="eA")]
        self.network(lambda token, query, headers: (
            200, error_body, {"Content-Length": str(len(error_body)),
                              "Content-Type": "application/json"}))
        self.run = self.init_run()
        config, tracker = attachments.load_project(self.root)
        limiter = attachments.RateLimiter(interval=0, clock=lambda: 0.0, sleep=lambda value: None)
        data = attachments.download(
            config, self.root, tracker, "rec1", self.TASK, self.run.name,
            ["tokA"], limiter=limiter, sleeper=lambda value: None)
        self.assertFalse(data["ok"])
        self.assertEqual(data["files"][0]["error"]["type"], "rate_limit")
        self.assertEqual(list((self.run / "cache/user-attachments").iterdir()), [])

    def test_conflicting_cache_path_is_preserved_and_not_overwritten(self):
        self.configure()
        self.files[:] = [dict(file_token="tokA", name="first.png", size=3, extra_info="eA")]
        self.network()
        self.run = self.init_run()
        cache = self.run / "cache/user-attachments"
        cache.mkdir()
        conflict = cache / "tokA-first.png"
        conflict.mkdir()
        status, stdout, stderr = self.invoke(self.download_args("tokA"))
        self.assertEqual(status, 1)
        entry = json.loads(stdout)["data"]["files"][0]
        self.assertEqual(entry["status"], "failed")
        self.assertEqual(entry["error"]["type"], "conflict")
        self.assertTrue(conflict.is_dir())
        self.assertEqual(self.media_calls, [])

    def test_failure_leaves_no_partial_file_and_recovers_on_retry(self):
        self.configure()
        state = {"fail": True}

        def media(token, query, headers):
            if state["fail"]:
                return 500, b""
            return 200, b"abc"

        self.network(media)
        self.run = self.init_run()
        status, stdout, stderr = self.invoke(self.download_args("tokA"))
        self.assertEqual(status, 1)
        data = json.loads(stdout)["data"]
        self.assertFalse(data["ok"])
        self.assertEqual(data["files"][0]["status"], "failed")
        cache = self.run / "cache/user-attachments"
        self.assertEqual(list(cache.iterdir()), [])
        state["fail"] = False
        status, stdout, stderr = self.invoke(self.download_args("tokA"))
        self.assertEqual(status, 0, stderr)
        self.assertEqual([path.name for path in cache.iterdir()], ["tokA-first.png"])

    def test_legacy_config_without_mapping_keeps_text_flow(self):
        self.configure(fields=dict(attachments="fldDelivery"))
        self.network()
        status, stdout, stderr = self.invoke(["metadata", "--record-id", "rec1"])
        self.assertEqual(status, 2)
        self.assertIn("userAttachments", stderr)
        self.assertEqual(self.metadata_calls, [])
        self.assertEqual(self.media_calls, [])

    def test_download_and_cleanup_locks_exclude_each_other(self):
        self.configure()
        self.run = self.init_run(seal=True)
        other = self.init_run(task="other/task", seal=True)
        (other / "cache/keep.bin").write_bytes(b"keep")
        unknown = self.root / ".bottack/resources/unknown"
        unknown.mkdir()
        started = threading.Event()
        release = threading.Event()

        def media(token, query, headers):
            started.set()
            self.assertTrue(release.wait(10))
            return 200, b"abc"

        self.network(media)
        outcome = {}

        def worker():
            config, tracker = attachments.load_project(self.root)
            try:
                outcome["data"] = attachments.download(
                    config, self.root, tracker, "rec1", self.TASK, self.run.name,
                    ["tokA"], limiter=attachments.RateLimiter(
                        interval=0, clock=lambda: 0.0, sleep=lambda value: None))
            except Exception as error:
                outcome["error"] = error

        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(started.wait(10))
        status, stdout, stderr = self.invoke(self.download_args("tokA"))
        self.assertEqual(status, 1)
        self.assertIn("busy", stderr)
        cleanup = subprocess.run(
            [sys.executable, "-B", str(RESOURCES), "--project", str(self.root),
             "clean", self.TASK, "--state", "done", "--apply"],
            capture_output=True, text=True)
        self.assertNotEqual(cleanup.returncode, 0)
        self.assertTrue(self.run.exists())
        release.set()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertNotIn("error", outcome)
        self.assertTrue(outcome["data"]["ok"])
        cache = self.run / "cache/user-attachments"
        self.assertEqual([path.name for path in cache.iterdir()], ["tokA-first.png"])

        listed = subprocess.run(
            [sys.executable, "-B", str(RESOURCES), "--project", str(self.root), "list"],
            capture_output=True, text=True, check=True)
        self.assertIn(self.run.name, listed.stdout)
        preview = subprocess.run(
            [sys.executable, "-B", str(RESOURCES), "--project", str(self.root),
             "clean", self.TASK, "--state", "done"],
            capture_output=True, text=True, check=True)
        self.assertTrue(cache.joinpath("tokA-first.png").is_file())
        self.assertIn(self.run.name, json.loads(preview.stdout)["preview"][0]["path"])

        cleaned = subprocess.run(
            [sys.executable, "-B", str(RESOURCES), "--project", str(self.root),
             "clean", self.TASK, "--state", "done", "--apply"],
            capture_output=True, text=True, check=True)
        self.assertTrue(json.loads(cleaned.stdout)["removed"])
        self.assertFalse(self.run.exists())
        self.assertTrue((other / "cache/keep.bin").is_file())
        self.assertTrue(unknown.is_dir())
        self.assertFalse((self.root / ".bottack/.cleanup.lock").exists())

        status, stdout, stderr = self.invoke(self.download_args("tokA", task="other/task", run=other))
        self.assertEqual(status, 2)

    def test_preview_and_metadata_never_create_run_cache(self):
        self.configure()
        self.network()
        self.run = self.init_run()
        self.assertFalse((self.run / "cache/user-attachments").exists())
        status, stdout, stderr = self.invoke(["metadata", "--record-id", "rec1"])
        self.assertEqual(status, 0, stderr)
        self.assertFalse((self.run / "cache/user-attachments").exists())
        subprocess.run(
            [sys.executable, "-B", str(RESOURCES), "--project", str(self.root), "list"],
            capture_output=True, text=True, check=True)
        self.assertFalse((self.run / "cache/user-attachments").exists())
        self.assertEqual(self.media_calls, [])


if __name__ == "__main__":
    unittest.main()

"""Offline tests for shared Feishu v3 matrix claiming decisions and verification."""

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins/bottack/skills/lark-issue-tracker/scripts"
sys.path.insert(0, str(SCRIPTS))
import claim  # noqa: E402
import record_ops  # noqa: E402


STATES = {
    "pending": "待处理", "ready": "待执行", "in_progress": "进行中",
    "blocked": "已阻塞", "in_review": "待评审",
    "awaiting_acceptance": "待验收", "awaiting_merge": "待合并",
    "done": "已完成", "cancelled": "已取消",
}
COLUMNS = [
    ("标题", "fldTitle", "text"),
    ("任务状态", "fldStatus", "select"),
    ("任务类型", "fldType", "select"),
    ("父记录", "fldParent", "link"),
    ("前置任务", "fldDeps", "link"),
]


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self.body = body

    def read(self):
        return self.body


class FakeConnection:
    handler = None

    def __init__(self, *args, **kwargs):
        pass

    def request(self, method, path, body=None, headers=None):
        self.response = FakeConnection.handler(method, path, body, headers)
        return self.response

    def getresponse(self):
        status, body = self.response
        return FakeResponse(status, body)

    def close(self):
        pass


def response(data, code=0):
    return 200, json.dumps(dict(code=code, data=data)).encode()


def auth():
    return 200, json.dumps(dict(code=0, tenant_access_token="tenant_sentinel",
                                expire=7200)).encode()


def matrix(records, columns=COLUMNS, has_more=False, next_offset=None,
           record_not_found=None, timezone="Asia/Shanghai", extra=None):
    field_names = [name for name, unused_id, unused_type in columns]
    field_ids = [ident for unused_name, ident, unused_type in columns]
    field_types = [kind for unused_name, unused_id, kind in columns]
    rows = []
    record_ids = []
    for record_id, cells in records:
        record_ids.append(record_id)
        rows.append([cells.get(ident) for ident in field_ids])
    data = {
        "fields": field_names,
        "field_id_list": field_ids,
        "field_type_list": field_types,
        "record_id_list": record_ids,
        "data": rows,
        "timezone": timezone,
        "has_more": has_more,
    }
    if next_offset is not None:
        data["next_offset"] = next_offset
    if record_not_found is not None:
        data["record_not_found"] = record_not_found
    if extra:
        data.update(extra)
    return data


def status_field(options=None, field_id="fldStatus"):
    if options is None:
        options = [{"name": label, "hue": "Blue", "lightness": "Lighter"}
                   for label in STATES.values()]
    return {
        "id": field_id, "name": "任务状态", "type": "select", "multiple": False,
        "options": options,
    }


class ClaimTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / ".bottack").mkdir()
        (self.root / ".env.local").write_text("APP_ID=app\nAPP_SECRET=private_sentinel\n")
        self.config = {
            "envFile": ".env.local",
            "issueTracker": {
                "provider": "lark-base",
                "identity": "bot",
                "baseToken": "base",
                "tableId": "tbl",
                "viewId": "vewComments",
                "app": {"appIdEnv": "${APP_ID}", "appSecretEnv": "${APP_SECRET}"},
                "fields": {
                    "status": "fldStatus", "taskType": "fldType",
                    "dependencies": "fldDeps", "title": "fldTitle",
                },
                "states": dict(STATES),
            },
        }
        self.write_config()
        self.calls = []
        self.field_data = status_field()

    def write_config(self):
        (self.root / ".bottack/config.json").write_text(json.dumps(self.config))

    def enable_direct(self, handler):
        def handle(method, path, body, headers):
            self.calls.append((method, path, body, headers))
            if path == "/open-apis/auth/v3/tenant_access_token/internal":
                return auth()
            return handler(method, path, body, headers)

        FakeConnection.handler = staticmethod(handle)
        return patch("http.client.HTTPSConnection", FakeConnection)

    def invoke(self, arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = claim.main(["--project", str(self.root), *arguments])
        self.assertNotIn("private_sentinel", stdout.getvalue() + stderr.getvalue())
        self.assertNotIn("tenant_sentinel", stdout.getvalue() + stderr.getvalue())
        stream = stdout.getvalue() if stdout.getvalue() else stderr.getvalue()
        return status, json.loads(stream)

    def direct_handlers(self, records=None, field_data=None):
        field_data = self.field_data if field_data is None else field_data
        records = [("rec1", {"fldType": ["任务"], "fldStatus": ["待执行"]})] \
            if records is None else records
        v1_options = [{"id": f"v1opt{index}", "name": option["name"]}
                      for index, option in enumerate(field_data.get("options", []))
                      if isinstance(option, dict) and isinstance(option.get("name"), str)]
        v1_items = [{
            "field_id": "fldStatus", "field_name": field_data.get("name", "任务状态"),
            "type": 3, "property": {"options": v1_options},
        }]

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(field_data)
            if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                return response({"items": v1_items, "has_more": False})
            if method == "POST" and parsed.path.endswith("/records/batch_get"):
                ids = json.loads(body)["record_id_list"]
                self.assertEqual(ids, ["rec1"])
                return response(matrix(records))
            raise AssertionError(f"Unexpected direct request: {method} {path}")
        return handler

    def test_check_covers_matrix_types_and_states(self):
        cases = [
            ({"fldType": ["任务"], "fldStatus": ["待执行"]}, True, "ok"),
            ({"fldType": ["缺陷"], "fldStatus": ["待执行"]}, False, "not_task"),
            ({"fldType": ["需求"], "fldStatus": ["待执行"]}, False, "not_task"),
            ({"fldStatus": ["待执行"]}, False, "missing_type"),
            ({"fldType": [], "fldStatus": ["待执行"]}, False, "missing_type"),
            ({"fldType": ["其他"], "fldStatus": ["待执行"]}, False, "unknown_type"),
            ({"fldType": ["任务", "需求"], "fldStatus": ["待执行"]}, False, "conflict"),
            ({"fldType": ["任务", 1], "fldStatus": ["待执行"]}, False, "conflict"),
            ({"fldType": "任务", "fldStatus": ["待执行"]}, False, "conflict"),
            ({"fldType": ["任务"]}, False, "missing_state"),
            ({"fldType": ["任务"], "fldStatus": ["未知"]}, False, "unknown_state"),
            ({"fldType": ["任务"], "fldStatus": ["进行中"]}, False, "state_mismatch"),
        ]
        for index, (cells, expected_ok, reason) in enumerate(cases):
            with self.subTest(index=index, cells=cells):
                self.calls.clear()
                with self.enable_direct(self.direct_handlers([("rec1", cells)])):
                    status, output = self.invoke(["check", "--record-id", "rec1",
                                                  "--transition", "claim"])
                self.assertEqual(status, 0 if expected_ok else 1)
                self.assertIs(output["ok"], expected_ok)
                self.assertEqual(output["identity"], "bot")
                self.assertEqual(output["data"]["eligible"], expected_ok)
                self.assertEqual(output["data"]["reason"], reason)
                self.assertEqual(output["data"]["recordId"], "rec1")
                field_gets = [call for call in self.calls
                              if call[0] == "GET" and "/fields/fldStatus" in call[1]]
                batch = [call for call in self.calls
                         if call[0] == "POST" and "batch_get" in call[1]]
                self.assertEqual(len(field_gets), 1)
                self.assertEqual(len(batch), 1)
                self.assertEqual(batch[0][1],
                                 "/open-apis/base/v3/bases/base/tables/tbl/records/batch_get")
                self.assertEqual(json.loads(batch[0][2]), {"record_id_list": ["rec1"]})

    def test_check_and_verify_use_matrix_contract(self):
        records = [("rec1", {"fldType": [claim.TASK_TYPE],
                             "fldStatus": [STATES["ready"]]})]
        with self.enable_direct(self.direct_handlers(records)):
            status, output = self.invoke(["check", "--record-id", "rec1",
                                          "--transition", "claim"])
        self.assertEqual(status, 0)
        self.assertTrue(output["data"]["eligible"])

        for cells, reason in (
                ({"fldType": [claim.TASK_TYPE], "fldStatus": [STATES["in_progress"]]}, "ok"),
                ({"fldType": ["\u9700\u6c42"], "fldStatus": [STATES["in_progress"]]}, "type_changed"),
                ({"fldType": [claim.TASK_TYPE], "fldStatus": [STATES["ready"]]}, "state_mismatch"),
                ({"fldStatus": [STATES["in_progress"]]}, "missing_type"),
                ({"fldType": ["\u672a\u77e5"], "fldStatus": [STATES["in_progress"]]}, "unknown_type"),
                ({"fldType": [claim.TASK_TYPE], "fldStatus": ["\u672a\u77e5"]}, "unknown_state")):
            with self.subTest(reason=reason, cells=cells):
                records = [("rec1", cells)]
                with self.enable_direct(self.direct_handlers(records)):
                    status, output = self.invoke(["verify", "--record-id", "rec1",
                                                  "--transition", "claim"])
                expected = reason == "ok"
                self.assertEqual(status, 0 if expected else 1)
                self.assertIs(output["ok"], expected)
                self.assertEqual(output["data"]["verified"], expected)
                self.assertEqual(output["data"]["reason"], reason)

    def test_status_mapping_accepts_option_ids_and_names(self):
        options = [{"name": label, "id": f"opt{key}", "hue": "Blue", "lightness": "Lighter"}
                   for key, label in STATES.items()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["states"]["ready"] = "optready"
        self.config["issueTracker"]["states"]["in_progress"] = "进行中"
        self.write_config()
        records = [("rec1", {"fldType": ["任务"], "fldStatus": ["待执行"]})]
        with self.enable_direct(self.direct_handlers(records)):
            status, output = self.invoke(["check", "--record-id", "rec1",
                                          "--transition", "claim"])
        self.assertEqual(status, 0)
        self.assertTrue(output["data"]["eligible"])
        self.assertEqual(output["data"]["state"], "ready")
        self.assertEqual(output["data"]["reason"], "ok")

        self.config["issueTracker"]["states"]["ready"] = "optMissing"
        self.write_config()
        with self.enable_direct(self.direct_handlers(records)):
            status, output = self.invoke(["check", "--record-id", "rec1",
                                          "--transition", "claim"])
        self.assertEqual(status, 2)
        self.assertEqual(output["error"]["type"], "configuration")

        self.config["issueTracker"]["states"]["ready"] = "待执行"
        self.write_config()
        self.field_data = status_field([{"name": "待执行"}, {"name": "待执行"}])
        with self.enable_direct(self.direct_handlers(records)):
            status, output = self.invoke(["check", "--record-id", "rec1",
                                          "--transition", "claim"])
        self.assertEqual(status, 2)
        self.assertEqual(output["error"]["type"], "configuration")

        self.config["issueTracker"]["states"]["ready"] = "optready"
        self.write_config()
        self.field_data = status_field()
        with self.enable_direct(self.direct_handlers(records)):
            status, output = self.invoke(["check", "--record-id", "rec1",
                                          "--transition", "claim"])
        self.assertEqual(status, 2)
        self.assertEqual(output["error"]["type"], "configuration")
        self.assertIn("actual option name", output["error"]["message"])

    def test_promote_requires_own_task_type_and_verifies_ready(self):
        with self.enable_direct(self.direct_handlers(
                [("rec1", {"fldType": ["任务"], "fldStatus": ["待处理"]})])):
            status, output = self.invoke(["check", "--record-id", "rec1",
                                          "--transition", "promote"])
        self.assertEqual(status, 0)
        self.assertTrue(output["data"]["eligible"])
        self.assertEqual(output["data"]["transition"], "promote")
        self.assertEqual(output["data"]["state"], "pending")
        with self.enable_direct(self.direct_handlers(
                [("rec1", {"fldType": ["需求"], "fldStatus": ["待处理"]})])):
            status, output = self.invoke(["check", "--record-id", "rec1",
                                          "--transition", "promote"])
        self.assertEqual(status, 1)
        self.assertEqual(output["data"]["reason"], "not_task")
        with self.enable_direct(self.direct_handlers(
                [("rec1", {"fldType": ["任务"], "fldStatus": ["待执行"]})])):
            status, output = self.invoke(["verify", "--record-id", "rec1",
                                          "--transition", "promote"])
        self.assertEqual(status, 0)
        self.assertTrue(output["data"]["verified"])

    def test_children_claim_without_reading_hierarchy_view_or_parent_status_filters(self):
        records = [("rec1", {
            "fldType": ["任务"], "fldStatus": ["待执行"],
            "fldParent": [{"id": "recParent"}],
        })]
        with self.enable_direct(self.direct_handlers(records)):
            status, output = self.invoke(["check", "--record-id", "rec1",
                                          "--transition", "claim"])
        self.assertEqual(status, 0)
        self.assertTrue(output["data"]["eligible"])
        batch = [call for call in self.calls
                 if call[0] == "POST" and "batch_get" in call[1]]
        self.assertEqual(len(batch), 1)
        self.assertFalse(any("/views" in call[1] or "hierarchy" in call[1]
                             for call in self.calls))

    def test_configuration_conflicts_stop_before_remote_access(self):
        cases = [
            {"fields": {"status": "fldStatus"}},
            {"fields": {"taskType": "fldType"}},
            {"fields": {"status": "fldSame", "taskType": "fldSame"}},
            {"fields": {"status": "fldStatus", "taskType": "fldType",
                        "dependencies": "fldType"}},
            {"states": {"pending": "待处理", "ready": "待执行", "in_progress": "进行中",
                        "blocked": "待执行"}},
            {"states": {"pending": "待处理", "ready": None, "in_progress": "进行中"}},
        ]
        for index, change in enumerate(cases):
            with self.subTest(index=index):
                self.setUp()
                self.config["issueTracker"].update(change)
                self.write_config()
                with patch("http.client.HTTPSConnection",
                           side_effect=AssertionError("No network")):
                    status, output = self.invoke(["check", "--record-id", "rec1",
                                                  "--transition", "claim"])
                self.assertEqual(status, 2)
                self.assertFalse(output["ok"])
                self.assertIsNone(output["identity"])
                self.assertEqual(output["error"]["type"], "configuration")

    def test_record_response_conflicts_placeholders_and_transport_errors(self):
        records = [
            ("recOther", {"fldType": ["任务"], "fldStatus": ["待执行"]}),
        ]
        with self.enable_direct(self.direct_handlers(records)):
            status, output = self.invoke(["check", "--record-id", "rec1",
                                          "--transition", "claim"])
        self.assertEqual(status, 1)
        self.assertEqual(output["data"]["reason"], "conflict")

        placeholder = matrix([("rec1", {})], record_not_found=["rec1"])
        def placeholder_handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "POST" and parsed.path.endswith("/records/batch_get"):
                return response(placeholder)
            raise AssertionError(path)
        with self.enable_direct(placeholder_handler):
            status, output = self.invoke(["check", "--record-id", "rec1",
                                          "--transition", "claim"])
        self.assertEqual(status, 1)
        self.assertEqual(output["data"]["reason"], "not_found")

        bad_cases = [
            {"fields": ["A", "B"], "field_id_list": ["fldA"],
             "field_type_list": ["text", "text"], "record_id_list": [],
             "data": [], "timezone": "Asia/Shanghai"},
            {"fields": ["A"], "field_id_list": ["fldA"],
             "field_type_list": ["text"], "record_id_list": ["rec1"],
             "data": [], "timezone": "Asia/Shanghai"},
            {"fields": ["A"], "field_id_list": ["fldA"],
             "field_type_list": ["text"], "record_id_list": ["rec1"],
             "data": [["x", "y"]], "timezone": "Asia/Shanghai"},
            {"fields": ["A"], "field_id_list": ["fldA"],
             "field_type_list": ["text"], "record_id_list": ["rec1"],
             "data": [[None]], "timezone": ""},
        ]
        for data in bad_cases:
            with self.subTest(data=data):
                def bad_handler(method, path, body, headers, data=data):
                    parsed = urlsplit(path)
                    if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                        return response(self.field_data)
                    if method == "POST" and parsed.path.endswith("/records/batch_get"):
                        return response(data)
                    raise AssertionError(path)
                with self.enable_direct(bad_handler):
                    status, output = self.invoke(["check", "--record-id", "rec1",
                                                  "--transition", "claim"])
                self.assertEqual(status, 1)
                self.assertEqual(output["data"]["reason"], "invalid")

        def failing_handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "POST" and parsed.path.endswith("/records/batch_get"):
                return 401, json.dumps({"code": 99991663, "msg": "unauthorized"}).encode()
            raise AssertionError(path)
        with self.enable_direct(failing_handler):
            status, output = self.invoke(["check", "--record-id", "rec1",
                                          "--transition", "claim"])
        self.assertEqual(status, 1)
        self.assertIsNone(output["identity"])
        self.assertEqual(output["error"]["type"], "http_error")

    def test_scan_returns_pending_and_ready_and_follows_next_offset(self):
        pages = {
            0: matrix([
                ("recA", {"fldType": ["任务"], "fldStatus": ["待执行"]}),
                ("recB", {"fldType": ["缺陷"], "fldStatus": ["待执行"]}),
                ("recC", {"fldType": ["任务"], "fldStatus": ["待处理"],
                          "fldParent": [{"id": "recA"}]}),
                ("recA", {"fldType": ["任务"], "fldStatus": ["待执行"]}),
                ("recX", {"fldType": ["任务"], "fldStatus": ["待执行"]}),
            ], has_more=True, next_offset=37),
            37: matrix([
                ("recD", {"fldType": ["任务"], "fldStatus": ["进行中"]}),
                ("recE", {"fldType": ["任务"], "fldStatus": ["待执行"]}),
                ("recF", {"fldType": ["任务"], "fldStatus": ["待处理"],
                          "fldParent": [{"id": "recMissing"}]}),
                ("recX", {"fldType": ["需求"], "fldStatus": ["待执行"]}),
            ], has_more=False),
        }
        list_calls = []

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/records"):
                query = parse_qs(parsed.query)
                offset = int(query["offset"][0])
                list_calls.append(query)
                return response(pages[offset])
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan", "--page-size", "4"])
        self.assertEqual(status, 0)
        self.assertTrue(output["ok"])
        data = output["data"]
        self.assertEqual([item["recordId"] for item in data["records"]],
                         ["recA", "recC", "recE", "recF"])
        self.assertEqual([item["recordId"] for item in data["ready"]], ["recA", "recE"])
        self.assertEqual([item["recordId"] for item in data["pending"]], ["recC", "recF"])
        self.assertTrue(all(item["transition"] == "claim" for item in data["ready"]))
        self.assertTrue(all(item["transition"] == "promote" for item in data["pending"]))
        self.assertEqual(data["pages"], 2)
        self.assertEqual(data["skipped"], [{"recordId": "recX", "reason": "conflict"}])
        self.assertEqual([int(query["offset"][0]) for query in list_calls], [0, 37])
        for query in list_calls:
            self.assertNotIn("view_id", query)
            self.assertEqual(query["limit"], ["4"])

    def test_scan_short_page_and_missing_next_offset_fallback(self):
        pages = {
            0: matrix([("recA", {"fldType": ["任务"], "fldStatus": ["待执行"]})],
                      has_more=True),
            1: matrix([("recB", {"fldType": ["任务"], "fldStatus": ["待处理"]})],
                      has_more=False),
        }
        queries = []

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/records"):
                query = parse_qs(parsed.query)
                queries.append(query)
                return response(pages[int(query["offset"][0])])
            raise AssertionError(f"Unexpected direct request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan", "--page-size", "10"])
        self.assertEqual(status, 0)
        self.assertEqual([query["offset"][0] for query in queries], ["0", "1"])
        self.assertEqual([item["recordId"] for item in output["data"]["ready"]], ["recA"])
        self.assertEqual([item["recordId"] for item in output["data"]["pending"]], ["recB"])
        for query in queries:
            self.assertNotIn("view_id", query)
            self.assertEqual(query["limit"], ["10"])

    def test_scan_page_size_limit(self):
        pages = {0: matrix([("recA", {"fldType": ["任务"], "fldStatus": ["待执行"]})])}
        limits = []

        def direct_handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/records"):
                query = parse_qs(parsed.query)
                limits.append(query["limit"][0])
                return response(pages[int(query["offset"][0])])
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(direct_handler):
            status, output = self.invoke(["scan", "--page-size", "200"])
        self.assertEqual(status, 0)
        self.assertTrue(output["data"]["ready"])
        self.assertEqual(limits, ["200"])
        with self.enable_direct(direct_handler):
            status, output = self.invoke(["scan"])
        self.assertEqual(status, 0)
        self.assertEqual(limits, ["200", "100"])

        with patch("http.client.HTTPSConnection",
                   side_effect=AssertionError("No network")):
            status, output = self.invoke(["scan", "--page-size", "201"])
        self.assertEqual(status, 2)
        self.assertFalse(output["ok"])
        self.assertIsNone(output["identity"])
        self.assertEqual(output["error"]["type"], "invalid_arguments")

    def test_scan_pagination_conflicts_schema_and_empty_matrix(self):
        cases = [
            ([matrix([("recA", {"fldType": ["任务"], "fldStatus": ["待执行"]})],
                     has_more=True, next_offset=0)], "invalid_record_response"),
            ([matrix([], has_more=True, next_offset=None)], "invalid_record_response"),
            ([matrix([("recA", {"fldType": ["任务"], "fldStatus": ["待执行"]})],
                     has_more=True, next_offset=5),
              matrix([("recA", {"fldType": ["任务"], "fldStatus": ["待执行"]})],
                     has_more=True, next_offset=5)], "invalid_record_response"),
            ([matrix([("recA", {"fldType": ["任务"], "fldStatus": ["待执行"]})],
                     has_more=True, next_offset=5),
              matrix([("recB", {"fldType": ["任务"], "fldStatus": ["待执行"]})],
                     columns=COLUMNS[::-1], has_more=False)], "invalid_record_response"),
        ]
        for pages, kind in cases:
            with self.subTest(pages=len(pages), kind=kind):
                index = {"value": 0}
                requests = []

                def handler(method, path, body, headers):
                    parsed = urlsplit(path)
                    if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                        return response(self.field_data)
                    if method == "GET" and parsed.path.endswith("/records"):
                        requests.append(parse_qs(parsed.query))
                        position = min(index["value"], len(pages) - 1)
                        index["value"] += 1
                        return response(pages[position])
                    raise AssertionError(path)

                with self.enable_direct(handler):
                    status, output = self.invoke(["scan", "--page-size", "4"])
                self.assertEqual(status, 1)
                self.assertFalse(output["ok"])
                self.assertIsNone(output["identity"])
                self.assertEqual(output["error"]["type"], kind)

        empty = matrix([], has_more=False)
        def empty_handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/records"):
                return response(empty)
            raise AssertionError(path)
        with self.enable_direct(empty_handler):
            status, output = self.invoke(["scan"])
        self.assertEqual(status, 0)
        self.assertEqual(output["data"]["records"], [])
        self.assertEqual(output["data"]["pending"], [])
        self.assertEqual(output["data"]["ready"], [])
        self.assertEqual(output["data"]["pages"], 1)

    def test_scan_empty_record_not_found(self):
        pages = {
            0: matrix([("recA", {"fldType": ["任务"], "fldStatus": ["待执行"]})],
                      has_more=True, next_offset=2),
            2: matrix([("recC", {"fldType": ["任务"], "fldStatus": ["待执行"]})],
                      has_more=False, record_not_found=["recC"]),
        }
        queries = []

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/records"):
                query = parse_qs(parsed.query)
                self.assertNotIn("view_id", query)
                queries.append(query)
                return response(pages[int(query["offset"][0])])
            raise AssertionError(f"Unexpected direct request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan", "--page-size", "1"])
        self.assertEqual(status, 0)
        self.assertEqual([item["recordId"] for item in output["data"]["ready"]], ["recA"])
        self.assertEqual(output["data"]["pending"], [])
        self.assertEqual([query["offset"][0] for query in queries], ["0", "2"])

    def test_claim_rejects_non_select_mapped_columns_in_matrix(self):
        cases = (
            ("task_type_not_support",
             [c if c[1] != "fldType" else (c[0], c[1], "not_support") for c in COLUMNS],
             {"fldType": ["任务"], "fldStatus": ["待执行"]}),
            ("status_not_select",
             [c if c[1] != "fldStatus" else (c[0], c[1], "text") for c in COLUMNS],
             {"fldType": ["任务"], "fldStatus": "待执行"}),
        )
        for label, columns, cells in cases:
            page = matrix([("rec1", cells)], columns=columns)

            def handler(method, path, body, headers, page=page):
                parsed = urlsplit(path)
                if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                    return response(self.field_data)
                if method == "POST" and parsed.path.endswith("/records/batch_get"):
                    return response(page)
                if method == "GET" and parsed.path.endswith("/records"):
                    return response(page)
                raise AssertionError(f"Unexpected request: {method} {path}")

            with self.subTest(case=label):
                with self.enable_direct(handler):
                    status, output = self.invoke(["scan"])
                self.assertEqual(status, 1)
                self.assertFalse(output["ok"])
                self.assertEqual(output["error"]["type"], "invalid_record_response")
                for command in ("check", "verify"):
                    with self.enable_direct(handler):
                        status, output = self.invoke(
                            [command, "--record-id", "rec1", "--transition", "claim"])
                    self.assertEqual(status, 1)
                    key = "eligible" if command == "check" else "verified"
                    self.assertIs(output["data"][key], False)
                    self.assertEqual(output["data"]["reason"], "invalid")

    def test_scan_new_uses_server_filter_and_projection(self):
        new_columns = [
            ("任务状态", "fldStatus", "select"),
            ("任务类型", "fldType", "select"),
        ]
        options = [{"name": label, "id": f"opt{key}"}
                   for key, label in STATES.items()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["states"]["pending"] = "optpending"
        self.config["issueTracker"]["states"]["ready"] = "optready"
        self.write_config()
        expected_filter = {
            "logic": "and",
            "conditions": [
                ["fldStatus", "intersects", ["待处理", "待执行"]],
                ["fldType", "intersects", ["任务"]],
            ],
        }
        pages = {
            0: matrix([
                ("recReady", {"fldStatus": ["待执行"], "fldType": ["任务"]}),
                ("recPending", {"fldStatus": ["待处理"], "fldType": ["任务"]}),
                ("recWrongType", {"fldStatus": ["待执行"], "fldType": ["缺陷"]}),
            ], columns=new_columns, has_more=True, next_offset=3),
            3: matrix([
                ("recReady", {"fldStatus": ["待执行"], "fldType": ["任务"]}),
            ], columns=new_columns, has_more=False),
        }
        list_queries = []

        def direct_handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/records"):
                query = parse_qs(parsed.query)
                list_queries.append(query)
                return response(pages[int(query["offset"][0])])
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(direct_handler):
            status, output = self.invoke(["scan", "--page-size", "2"])
        self.assertEqual(status, 0)
        data = output["data"]
        self.assertEqual([item["recordId"] for item in data["ready"]], ["recReady"])
        self.assertEqual([item["recordId"] for item in data["pending"]], ["recPending"])
        self.assertEqual([item["recordId"] for item in data["records"]],
                         ["recReady", "recPending"])
        self.assertEqual(len(list_queries), 2)
        for query in list_queries:
            self.assertEqual(json.loads(query["filter"][0]), expected_filter)
            self.assertEqual(query["field_id"], ["fldStatus", "fldType"])
            self.assertNotIn("view_id", query)
            self.assertEqual(query["limit"], ["2"])
        self.assertEqual([query["offset"][0] for query in list_queries], ["0", "3"])

    def test_scan_phases_filter_status_groups_without_task_type(self):
        status_columns = [("任务状态", "fldStatus", "select")]
        new_columns = [
            ("任务状态", "fldStatus", "select"),
            ("任务类型", "fldType", "select"),
        ]
        cases = [
            ("cancelled", ["cancelled"], "cancelled", ["已取消"], ["已取消"], None),
            ("delivery", ["in_review", "awaiting_acceptance", "awaiting_merge"],
             "in_review",
             ["待评审", "待验收", "待合并"],
             ["待评审", "待验收", "待合并", "已完成"],
             ["待评审", "待验收", "待合并"]),
            ("recovery", ["in_progress", "blocked"], "in_progress",
             ["进行中", "已阻塞"], ["进行中", "已阻塞"], ["进行中", "已阻塞"]),
        ]
        for phase, keys, first_key, labels, record_labels, expected_groups in cases:
            with self.subTest(phase=phase):
                self.setUp()
                self.config["issueTracker"]["fields"].pop("taskType")
                self.config["issueTracker"]["states"]["pending"] = None
                self.config["issueTracker"]["states"]["ready"] = None
                self.write_config()
                records = []
                for index, label in enumerate(record_labels):
                    records.append((f"rec{index}",
                                    {"fldStatus": [label]}))
                queries = []

                def handler(method, path, body, headers, records=records):
                    parsed = urlsplit(path)
                    if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                        return response(self.field_data)
                    if method == "GET" and parsed.path.endswith("/records"):
                        query = parse_qs(parsed.query)
                        queries.append(query)
                        return response(matrix(records, columns=status_columns))
                    raise AssertionError(f"Unexpected request: {method} {path}")

                with self.enable_direct(handler):
                    status, output = self.invoke(["scan", "--phase", phase])
                self.assertEqual(status, 0)
                data = output["data"]
                expected_filter = {"logic": "and",
                                   "conditions": [["fldStatus", "intersects", labels]]}
                self.assertEqual(queries[0]["field_id"], ["fldStatus"])
                self.assertEqual(json.loads(queries[0]["filter"][0]), expected_filter)
                self.assertEqual(list(data[first_key][0].keys()), ["recordId", "state"])
                if expected_groups is None:
                    self.assertEqual([item["recordId"] for item in data["cancelled"]],
                                     ["rec0"])
                    self.assertEqual(len(data["records"]), 1)
                else:
                    for group in keys:
                        self.assertIn(group, data)
                    self.assertEqual(
                        [item["state"] for item in data["records"]],
                        [{"cancelled": "cancelled", "delivery": "in_review",
                          "recovery": "in_progress"}[phase]]
                        + [key for key in keys[1:]])

    def test_scan_phase_uses_custom_status_names(self):
        options = [{"name": "自定义取消", "id": "optCancel"},
                   {"name": "自定义待执行", "id": "optReady"}]
        self.field_data = status_field(options)
        self.config["issueTracker"]["fields"].pop("taskType")
        self.config["issueTracker"]["states"] = {
            "pending": "待处理", "ready": "optReady", "in_progress": "进行中",
            "blocked": "已阻塞", "in_review": "待评审",
            "awaiting_acceptance": "待验收", "awaiting_merge": "待合并",
            "done": "已完成", "cancelled": "optCancel",
        }
        self.write_config()
        status_columns = [("任务状态", "fldStatus", "select")]
        queries = []

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/records"):
                query = parse_qs(parsed.query)
                queries.append(query)
                return response(matrix(
                    [("recNoType", {"fldStatus": ["自定义取消"]})],
                    columns=status_columns))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(
                ["scan", "--phase", "cancelled"])
        self.assertEqual(status, 0)
        self.assertEqual(output["data"]["cancelled"][0]["recordId"], "recNoType")
        self.assertNotIn("view_id", queries[0])
        self.assertEqual(queries[0]["field_id"], ["fldStatus"])
        self.assertEqual(json.loads(queries[0]["filter"][0]), {
            "logic": "and",
            "conditions": [
                ["fldStatus", "intersects", ["自定义取消"]],
            ],
        })

    def test_scan_filter_errors_never_fall_back_to_full_table(self):
        cases = [
            ("missing-mapping", "cancelled",
             lambda config: config["issueTracker"]["states"].update(cancelled=None), 2, []),
            ("unresolved-option", "new",
             lambda config: config["issueTracker"]["states"].update(ready="optMissing"), 2,
             ["field-get", "field-list-v1"]),
            ("missing-task-type", "new",
             lambda config: config["issueTracker"]["fields"].pop("taskType"), 2, []),
            ("missing-status", "cancelled",
             lambda config: config["issueTracker"]["fields"].pop("status"), 2, []),
        ]
        for label, phase, change, code, expected_calls in cases:
            with self.subTest(case=label):
                self.setUp()
                change(self.config)
                self.write_config()
                calls = []

                def handler(method, path, body, headers, calls=calls):
                    calls.append(path)
                    parsed = urlsplit(path)
                    if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                        return response(self.field_data)
                    if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                        return response({
                            "items": [{
                                "field_id": "fldStatus", "field_name": "任务状态", "type": 3,
                                "property": {"options": [
                                    {"id": f"v1opt{index}", "name": label}
                                    for index, label in enumerate(STATES.values())
                                ]},
                            }],
                            "has_more": False,
                        })
                    raise AssertionError(f"Unexpected request: {method} {path}")

                with self.enable_direct(handler):
                    status, output = self.invoke(["scan", "--phase", phase])
                self.assertEqual(status, code)
                self.assertFalse(output["ok"])
                if code == 2:
                    self.assertEqual(output["error"]["type"], "configuration")
                if expected_calls:
                    self.assertEqual(len(calls), len(expected_calls))
                else:
                    self.assertEqual(calls, [])
                self.assertFalse(any("/records" in call for call in calls))

        with self.enable_direct(lambda *args: self.fail("Unexpected remote request")):
            status, output = self.invoke(["scan", "--phase", "history"])
        self.assertEqual(status, 2)
        self.assertEqual(output["error"]["type"], "invalid_arguments")

    def test_scan_new_phase_still_requires_task_type_condition(self):
        self.config["issueTracker"]["fields"].pop("taskType")
        self.write_config()
        with self.enable_direct(lambda *args: self.fail("Unexpected remote request")):
            status, output = self.invoke(["scan"])
        self.assertEqual(status, 2)
        self.assertEqual(output["error"]["type"], "configuration")

    def test_scan_empty_results_for_phases_return_empty_groups(self):
        status_columns = [("任务状态", "fldStatus", "select")]
        for phase, group in (("cancelled", "cancelled"),
                             ("delivery", "in_review"),
                             ("recovery", "in_progress")):
            with self.subTest(phase=phase):
                self.setUp()
                self.config["issueTracker"]["fields"].pop("taskType")
                self.write_config()
                queries = []

                def handler(method, path, body, headers):
                    parsed = urlsplit(path)
                    if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                        return response(self.field_data)
                    if method == "GET" and parsed.path.endswith("/records"):
                        queries.append(parse_qs(parsed.query))
                        return response(matrix([], columns=status_columns))
                    raise AssertionError(f"Unexpected request: {method} {path}")

                with self.enable_direct(handler):
                    status, output = self.invoke(["scan", "--phase", phase])
                self.assertEqual(status, 0)
                self.assertEqual(output["data"]["records"], [])
                self.assertEqual(output["data"][group], [])
                self.assertEqual(output["data"]["skipped"], [])
                self.assertEqual(output["data"]["pages"], 1)
                self.assertEqual(len(queries), 1)

    def test_scan_phase_multiple_pages_preserve_filter_scope(self):
        status_columns = [("任务状态", "fldStatus", "select")]
        pages = {
            0: matrix([("recA", {"fldStatus": ["已取消"]})],
                      columns=status_columns, has_more=True, next_offset=5),
            5: matrix([("recB", {"fldStatus": ["已取消"]})],
                      columns=status_columns, has_more=False),
        }
        queries = []

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/records"):
                query = parse_qs(parsed.query)
                queries.append(query)
                self.assertEqual(json.loads(query["filter"][0]), {
                    "logic": "and",
                    "conditions": [["fldStatus", "intersects", [STATES["cancelled"]]]],
                })
                self.assertNotIn("view_id", query)
                self.assertEqual(query["field_id"], ["fldStatus"])
                return response(pages[int(query["offset"][0])])
            raise AssertionError(f"Unexpected direct request: {method} {path}")

        self.config["issueTracker"]["fields"].pop("taskType")
        self.write_config()
        with self.enable_direct(handler):
            status, output = self.invoke(
                ["scan", "--phase", "cancelled", "--page-size", "1"])
        self.assertEqual(status, 0)
        self.assertEqual([item["recordId"] for item in output["data"]["cancelled"]],
                         ["recA", "recB"])
        self.assertEqual([query["offset"][0] for query in queries], ["0", "5"])

    def test_scan_all_phases_ignore_configured_view(self):
        expected = {
            "new": [["fldStatus", "intersects", ["待处理", "待执行"]],
                    ["fldType", "intersects", ["任务"]]],
            "cancelled": [["fldStatus", "intersects", ["已取消"]]],
            "delivery": [["fldStatus", "intersects",
                          ["待评审", "待验收", "待合并"]]],
            "recovery": [["fldStatus", "intersects", ["进行中", "已阻塞"]]],
        }
        columns_by_phase = {
            "new": [("任务状态", "fldStatus", "select"),
                    ("任务类型", "fldType", "select")],
        }
        status_columns = [("任务状态", "fldStatus", "select")]
        for phase, conditions in expected.items():
            with self.subTest(phase=phase):
                self.setUp()
                self.assertEqual(
                    self.config["issueTracker"]["viewId"], "vewComments")
                columns = columns_by_phase.get(phase, status_columns)
                expected_filter = {"logic": "and", "conditions": conditions}
                scope = []

                def direct_handler(method, path, body, headers,
                                   scope=scope, columns=columns):
                    parsed = urlsplit(path)
                    if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                        return response(self.field_data)
                    if method == "GET" and parsed.path.endswith("/records"):
                        query = parse_qs(parsed.query)
                        scope.append(query)
                        return response(matrix([], columns=columns))
                    raise AssertionError(
                        f"Unexpected direct request: {method} {path}")

                with self.enable_direct(direct_handler):
                    status, output = self.invoke(["scan", "--phase", phase])
                self.assertEqual(status, 0)
                self.assertEqual(len(scope), 1)
                query = scope[0]
                self.assertNotIn("view_id", query)
                self.assertEqual(json.loads(query["filter"][0]), expected_filter)
                self.assertEqual(output["data"]["records"], [])
                self.assertEqual(output["data"]["pages"], 1)

        with self.subTest(operation="readback"):
            self.setUp()
            records = [("rec1", {"fldType": [claim.TASK_TYPE],
                                 "fldStatus": [STATES["ready"]]})]
            with self.enable_direct(self.direct_handlers(records)):
                status, output = self.invoke(
                    ["check", "--record-id", "rec1", "--transition", "claim"])
            self.assertEqual(status, 0)
            self.assertTrue(output["data"]["eligible"])
            self.assertFalse(any("/views" in call[1] for call in self.calls))

    def test_removed_view_flag_is_rejected_before_requests(self):
        with patch("http.client.HTTPSConnection",
                   side_effect=AssertionError("No network")):
            for arguments in (["scan", "--view-id", "vew"],
                              ["scan", "--view-id=vew"],
                              ["--view-id", "vew", "scan"]):
                stderr = io.StringIO()
                with self.subTest(arguments=arguments):
                    with contextlib.redirect_stdout(io.StringIO()), \
                            contextlib.redirect_stderr(stderr):
                        with self.assertRaises(SystemExit) as raised:
                            claim.main(["--project", str(self.root),
                                        *arguments])
                    self.assertEqual(raised.exception.code, 2)
                    if arguments[0] == "scan":
                        self.assertIn("--view-id", stderr.getvalue())

    def v1_field_data(self, options):
        return {
            "items": [{
                "field_id": "fldStatus", "field_name": "任务状态", "type": 3,
                "property": {"options": options},
            }],
            "has_more": False,
        }

    def aligned_v1_options(self, overrides=None):
        overrides = overrides or {}
        return [
            {
                "id": overrides.get(option["name"], f"v1{index}"),
                "name": option["name"],
            }
            for index, option in enumerate(self.field_data.get("options", []))
            if isinstance(option, dict) and isinstance(option.get("name"), str)
        ]

    def test_status_option_ids_fallback_to_v1_field_list(self):
        options = [{"name": label, "hue": "Blue", "lightness": "Lighter"}
                   for label in STATES.values()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["states"]["pending"] = "optPending"
        self.config["issueTracker"]["states"]["ready"] = "optReady"
        self.write_config()
        v1_options = [
            {"id": "optPending", "name": "待处理"},
            {"id": "optReady", "name": "待执行"},
            *[{"id": f"v1{index}", "name": label}
              for index, label in enumerate(STATES.values())
              if label not in ("待处理", "待执行")],
        ]
        page1 = {"items": [{"field_id": "fldOther", "field_name": "其他",
                            "type": 3, "property": {"options": []}}],
                 "has_more": True, "page_token": "page2"}
        page2 = self.v1_field_data(v1_options)
        new_columns = [("任务状态", "fldStatus", "select"),
                       ("任务类型", "fldType", "select")]
        records = [("recReady", {"fldStatus": ["待执行"], "fldType": ["任务"]}),
                   ("recPending", {"fldStatus": ["待处理"], "fldType": ["任务"]})]
        expected_filter = {"logic": "and", "conditions": [
            ["fldStatus", "intersects", ["待处理", "待执行"]],
            ["fldType", "intersects", ["任务"]],
        ]}
        v1_queries = []
        list_queries = []

        def direct_handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                query = parse_qs(parsed.query)
                v1_queries.append(query)
                return response(page1 if "page_token" not in query else page2)
            if method == "GET" and parsed.path.endswith("/records"):
                query = parse_qs(parsed.query)
                list_queries.append(query)
                return response(matrix(records, columns=new_columns))
            raise AssertionError(f"Unexpected direct request: {method} {path}")

        with self.enable_direct(direct_handler):
            status, output = self.invoke(["scan"])
        self.assertEqual(status, 0)
        self.assertEqual([item["recordId"]
                          for item in output["data"]["ready"]], ["recReady"])
        self.assertEqual([item["recordId"]
                          for item in output["data"]["pending"]], ["recPending"])
        self.assertEqual(len(v1_queries), 2)
        self.assertEqual(v1_queries[0]["page_size"], ["100"])
        self.assertNotIn("page_token", v1_queries[0])
        self.assertEqual(v1_queries[1]["page_token"], ["page2"])
        self.assertEqual(v1_queries[1]["page_size"], ["100"])
        self.assertEqual(len(list_queries), 1)
        self.assertEqual(json.loads(list_queries[0]["filter"][0]),
                         expected_filter)

    def test_check_and_verify_use_same_v1_id_resolution(self):
        options = [{"name": label} for label in STATES.values()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["states"]["pending"] = "optPending"
        self.config["issueTracker"]["states"]["ready"] = "optReady"
        self.config["issueTracker"]["states"]["in_progress"] = "optProgress"
        self.write_config()
        v1_options = [
            {"id": "optPending", "name": "待处理"},
            {"id": "optReady", "name": "待执行"},
            {"id": "optProgress", "name": "进行中"},
            *[{"id": f"v1{index}", "name": label}
              for index, label in enumerate(STATES.values())
              if label not in ("待处理", "待执行", "进行中")],
        ]
        v1_data = self.v1_field_data(v1_options)
        columns = [("任务状态", "fldStatus", "select"),
                   ("任务类型", "fldType", "select")]
        for command, status_label, key in (
                ("check", STATES["ready"], "eligible"),
                ("verify", STATES["in_progress"], "verified")):
            with self.subTest(command=command):
                record = [("rec1", {"fldStatus": [status_label],
                                    "fldType": [claim.TASK_TYPE]})]

                def direct_handler(method, path, body, headers, record=record):
                    parsed = urlsplit(path)
                    if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                        return response(self.field_data)
                    if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                        return response(v1_data)
                    if method == "POST" and parsed.path.endswith("/records/batch_get"):
                        return response(matrix(record, columns=columns))
                    raise AssertionError(f"Unexpected request: {method} {path}")

                with self.enable_direct(direct_handler):
                    code, output = self.invoke(
                        [command, "--record-id", "rec1", "--transition", "claim"])
                self.assertEqual(code, 0)
                self.assertTrue(output["data"][key])
                self.assertEqual(output["data"]["state"],
                                 "ready" if command == "check" else "in_progress")

    def test_v1_option_alignment_failures_stop_without_record_query(self):
        options = [{"name": label} for label in STATES.values()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["states"]["ready"] = "optReady"
        self.write_config()
        aligned = [{"id": f"opt{index}", "name": label}
                   for index, label in enumerate(STATES.values())]
        aligned[1] = {"id": "differentReady", "name": "待执行"}
        cases = [
            ("missing-id", self.v1_field_data(aligned), 2),
            ("wrong-type", {"items": [{
                "field_id": "fldStatus", "field_name": "任务状态", "type": 2,
                "property": {"options": aligned}}], "has_more": False}, 2),
            ("name-mismatch", self.v1_field_data(
                [{"id": "optReady", "name": "不同名称"}]), 2),
            ("missing-items", {"has_more": False}, 2),
            ("repeated-token", {"items": [], "has_more": True,
                                "page_token": "same"}, 2),
        ]
        for label, v1_data, code in cases:
            with self.subTest(case=label):
                record_calls = []
                pages = {"count": 0}

                def handler(method, path, body, headers, v1_data=v1_data,
                            record_calls=record_calls, pages=pages):
                    parsed = urlsplit(path)
                    if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                        return response(self.field_data)
                    if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                        pages["count"] += 1
                        if label == "repeated-token":
                            return response({"items": [], "has_more": True,
                                             "page_token": "same"})
                        return response(v1_data)
                    if method == "GET" and parsed.path.endswith("/records"):
                        record_calls.append(path)
                        return response(matrix([], columns=[(
                            "任务状态", "fldStatus", "select")]))
                    raise AssertionError(f"Unexpected request: {method} {path}")

                with self.enable_direct(handler):
                    status, output = self.invoke(["scan"])
                self.assertEqual(status, code)
                self.assertEqual(output["error"]["type"], "configuration")
                self.assertEqual(record_calls, [])
                if label == "repeated-token":
                    self.assertGreaterEqual(pages["count"], 2)

    def test_scan_new_only_resolves_pending_and_ready_states(self):
        self.config["issueTracker"]["states"]["in_progress"] = None
        self.config["issueTracker"]["states"]["blocked"] = "无关阻塞标签"
        self.config["issueTracker"]["states"]["done"] = "无关完成标签"
        self.write_config()
        new_columns = [("任务状态", "fldStatus", "select"),
                       ("任务类型", "fldType", "select")]
        v1_calls = []
        record_calls = []

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                v1_calls.append(parsed.path)
                return response(self.v1_field_data(self.aligned_v1_options()))
            if method == "GET" and parsed.path.endswith("/records"):
                record_calls.append(parsed.path)
                return response(matrix([], columns=new_columns))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan"])
        self.assertEqual(status, 0)
        self.assertEqual(output["data"]["records"], [])
        self.assertEqual(len(v1_calls), 1)
        self.assertEqual(len(record_calls), 1)

        with self.enable_direct(lambda *args: self.fail("Unexpected remote request")):
            status, output = self.invoke(
                ["check", "--record-id", "rec1", "--transition", "claim"])
        self.assertEqual(status, 2)
        self.assertEqual(output["error"]["type"], "configuration")

    def test_maintenance_scan_validates_only_status_field_mapping(self):
        self.config["issueTracker"]["fields"]["taskType"] = "bad field"
        self.config["issueTracker"]["fields"]["dependencies"] = "fldStatus"
        self.write_config()
        status_columns = [("任务状态", "fldStatus", "select")]
        queries = []

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/records"):
                queries.append(parse_qs(parsed.query))
                return response(matrix([], columns=status_columns))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan", "--phase", "cancelled"])
        self.assertEqual(status, 0)
        self.assertEqual(len(queries), 1)

        self.config["issueTracker"]["fields"]["taskType"] = "fldType"
        self.config["issueTracker"]["fields"]["dependencies"] = "fldStatus"
        self.write_config()
        new_columns = [("任务状态", "fldStatus", "select"),
                       ("任务类型", "fldType", "select")]

        def new_handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/records"):
                return response(matrix([], columns=new_columns))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(new_handler):
            status, output = self.invoke(["scan"])
        self.assertEqual(status, 0)

        self.config["issueTracker"]["fields"]["status"] = "bad status"
        self.write_config()
        with self.enable_direct(lambda *args: self.fail("Unexpected remote request")):
            status, output = self.invoke(
                ["scan", "--phase", "cancelled"])
        self.assertEqual(status, 2)
        self.assertEqual(output["error"]["type"], "configuration")

    def test_cross_phase_duplicate_status_mapping_is_rejected_for_current_phase(self):
        self.config["issueTracker"]["fields"].pop("taskType")
        self.config["issueTracker"]["states"]["cancelled"] = "已完成"
        self.config["issueTracker"]["states"]["done"] = "已完成"
        self.write_config()
        status_columns = [("任务状态", "fldStatus", "select")]
        records = []

        def direct_handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/records"):
                records.append(path)
                return response(matrix([], columns=status_columns))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(direct_handler):
            status, output = self.invoke(["scan", "--phase", "cancelled"])
        self.assertEqual(status, 2)
        self.assertEqual(output["error"]["type"], "configuration")
        self.assertEqual(records, [])

        with self.enable_direct(direct_handler):
            status, output = self.invoke(["scan", "--phase", "recovery"])
        self.assertEqual(status, 0)
        self.assertEqual(len(records), 1)

    def test_cross_phase_duplicate_id_and_name_mapping_is_rejected(self):
        options = [{"name": label} for label in STATES.values()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["fields"].pop("taskType")
        self.config["issueTracker"]["states"]["cancelled"] = "optDone"
        self.config["issueTracker"]["states"]["done"] = "已完成"
        self.write_config()
        v1_options = [
            {"id": "optDone", "name": "已完成"},
            *[{"id": f"v1{index}", "name": label}
              for index, label in enumerate(STATES.values()) if label != "已完成"],
        ]
        records = []

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                return response(self.v1_field_data(v1_options))
            if method == "GET" and parsed.path.endswith("/records"):
                records.append(path)
                return response(matrix([], columns=[(
                    "任务状态", "fldStatus", "select")]))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan", "--phase", "cancelled"])
        self.assertEqual(status, 2)
        self.assertEqual(output["error"]["type"], "configuration")
        self.assertEqual(records, [])

    def test_cross_phase_opt_id_with_resolved_current_name_is_rejected(self):
        options = [{"name": label} for label in STATES.values()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["fields"].pop("taskType")
        self.config["issueTracker"]["states"]["cancelled"] = "已取消"
        self.config["issueTracker"]["states"]["done"] = "optDone"
        self.write_config()
        v1_options = [
            {"id": "optDone", "name": "已取消"},
            *[{"id": f"v1{index}", "name": label}
              for index, label in enumerate(STATES.values()) if label != "已取消"],
        ]
        v1_calls = []
        records = []

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                v1_calls.append(path)
                return response(self.v1_field_data(v1_options))
            if method == "GET" and parsed.path.endswith("/records"):
                records.append(path)
                return response(matrix([], columns=[(
                    "任务状态", "fldStatus", "select")]))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan", "--phase", "cancelled"])
        self.assertEqual(status, 2)
        self.assertEqual(output["error"]["type"], "configuration")
        self.assertEqual(len(v1_calls), 1)
        self.assertEqual(records, [])

    def test_cross_phase_opt_id_without_collision_allows_scan(self):
        options = [{"name": label} for label in STATES.values()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["fields"].pop("taskType")
        self.config["issueTracker"]["states"]["cancelled"] = "已取消"
        self.config["issueTracker"]["states"]["done"] = "optDone"
        self.write_config()
        v1_options = [
            {"id": "optDone", "name": "已完成"},
            *[{"id": f"v1{index}", "name": label}
              for index, label in enumerate(STATES.values()) if label != "已完成"],
        ]
        v1_calls = []
        records = []
        status_columns = [("任务状态", "fldStatus", "select")]

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                v1_calls.append(path)
                return response(self.v1_field_data(v1_options))
            if method == "GET" and parsed.path.endswith("/records"):
                records.append(parsed.path)
                return response(matrix(
                    [("recCancel", {"fldStatus": ["已取消"]})],
                    columns=status_columns))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan", "--phase", "cancelled"])
        self.assertEqual(status, 0)
        self.assertEqual(len(v1_calls), 1)
        self.assertEqual(len(records), 1)
        self.assertEqual([item["recordId"] for item in output["data"]["cancelled"]],
                         ["recCancel"])

    def test_unmapped_unrelated_label_queries_v1_and_does_not_block(self):
        options = [{"name": label} for label in STATES.values()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["fields"].pop("taskType")
        self.config["issueTracker"]["states"]["cancelled"] = "已取消"
        self.config["issueTracker"]["states"]["done"] = "无关未映射标签"
        self.write_config()
        v1_calls = []
        record_calls = []
        status_columns = [("任务状态", "fldStatus", "select")]

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                v1_calls.append(path)
                return response(self.v1_field_data(self.aligned_v1_options()))
            if method == "GET" and parsed.path.endswith("/records"):
                record_calls.append(path)
                return response(matrix([], columns=status_columns))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan", "--phase", "cancelled"])
        self.assertEqual(status, 0)
        self.assertEqual(len(v1_calls), 1)
        self.assertEqual(len(record_calls), 1)

    def test_unknown_other_phase_option_after_v1_check_does_not_block(self):
        options = [{"name": label} for label in STATES.values()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["fields"].pop("taskType")
        self.config["issueTracker"]["states"]["cancelled"] = "已取消"
        self.config["issueTracker"]["states"]["done"] = "optNotInOptions"
        self.write_config()
        v1_calls = []
        records = []

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                v1_calls.append(path)
                return response(self.v1_field_data(self.aligned_v1_options()))
            if method == "GET" and parsed.path.endswith("/records"):
                records.append(path)
                return response(matrix([], columns=[(
                    "任务状态", "fldStatus", "select")]))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan", "--phase", "cancelled"])
        self.assertEqual(status, 0)
        self.assertEqual(len(v1_calls), 1)
        self.assertEqual(len(records), 1)

    def test_cross_phase_legacy_id_conflict_is_rejected_without_opt_prefix(self):
        options = [{"name": label} for label in STATES.values()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["fields"].pop("taskType")
        self.config["issueTracker"]["states"]["cancelled"] = "已取消"
        self.config["issueTracker"]["states"]["done"] = "legacyCancel"
        self.write_config()
        v1_options = self.aligned_v1_options({"已取消": "legacyCancel"})
        v1_calls = []
        records = []

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                v1_calls.append(path)
                return response(self.v1_field_data(v1_options))
            if method == "GET" and parsed.path.endswith("/records"):
                records.append(path)
                return response(matrix([], columns=[(
                    "任务状态", "fldStatus", "select")]))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan", "--phase", "cancelled"])
        self.assertEqual(status, 2)
        self.assertEqual(output["error"]["type"], "configuration")
        self.assertEqual(len(v1_calls), 1)
        self.assertEqual(records, [])

    def test_deleted_v1_option_conflict_blocks_scan(self):
        options = [{"name": label} for label in STATES.values()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["fields"].pop("taskType")
        self.config["issueTracker"]["states"]["cancelled"] = "已取消"
        self.config["issueTracker"]["states"]["done"] = "已删除状态"
        self.write_config()
        v1_options = self.aligned_v1_options()
        v1_options.append({"id": "legacyDeleted", "name": "已删除状态"})
        v1_calls = []
        records = []

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                v1_calls.append(path)
                return response(self.v1_field_data(v1_options))
            if method == "GET" and parsed.path.endswith("/records"):
                records.append(path)
                return response(matrix([], columns=[(
                    "任务状态", "fldStatus", "select")]))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan", "--phase", "cancelled"])
        self.assertEqual(status, 2)
        self.assertEqual(output["error"]["type"], "configuration")
        self.assertEqual(len(v1_calls), 1)
        self.assertEqual(records, [])

    def test_cross_phase_legacy_id_without_collision_allows_scan(self):
        options = [{"name": label} for label in STATES.values()]
        self.field_data = status_field(options)
        self.config["issueTracker"]["fields"].pop("taskType")
        self.config["issueTracker"]["states"]["cancelled"] = "已取消"
        self.config["issueTracker"]["states"]["done"] = "legacyDone"
        self.write_config()
        v1_options = self.aligned_v1_options({"已完成": "legacyDone"})
        v1_calls = []
        records = []
        status_columns = [("任务状态", "fldStatus", "select")]

        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if method == "GET" and parsed.path.endswith("/fields/fldStatus"):
                return response(self.field_data)
            if method == "GET" and parsed.path.endswith("/tables/tbl/fields"):
                v1_calls.append(path)
                return response(self.v1_field_data(v1_options))
            if method == "GET" and parsed.path.endswith("/records"):
                records.append(parsed.path)
                return response(matrix(
                    [("recCancel", {"fldStatus": ["已取消"]})],
                    columns=status_columns))
            raise AssertionError(f"Unexpected request: {method} {path}")

        with self.enable_direct(handler):
            status, output = self.invoke(["scan", "--phase", "cancelled"])
        self.assertEqual(status, 0)
        self.assertEqual(len(v1_calls), 1)
        self.assertEqual(len(records), 1)
        self.assertEqual([item["recordId"] for item in output["data"]["cancelled"]],
                         ["recCancel"])

    def test_matrix_parser_rejects_contract_violations(self):
        valid = matrix([("rec1", {"fldType": ["任务"], "fldStatus": ["待执行"]})])
        duplicate_field = dict(valid)
        duplicate_field["field_id_list"] = list(valid["field_id_list"])
        duplicate_field["field_id_list"][1] = duplicate_field["field_id_list"][0]
        invalid_cell = dict(valid)
        invalid_cell["data"] = [[None, "待执行", ["任务"], None, None]]
        for data, reason in (
                ({**valid, "field_id_list": valid["field_id_list"][:-1]}, "invalid"),
                (duplicate_field, "conflict"),
                ({**valid, "record_id_list": ["rec1", "rec2"]}, "invalid"),
                ({**valid, "data": [["row"]]}, "invalid"),
                ({**valid, "data": [valid["data"][0][:-1]]}, "invalid"),
                (invalid_cell, "conflict"),
                ({**valid, "has_more": "yes"}, "invalid"),
                ({**valid, "next_offset": -1}, "invalid"),
                ({**valid, "timezone": None}, "invalid")):
            with self.subTest(reason=reason, data=data):
                with self.assertRaises(record_ops.DataError) as raised:
                    record_ops.parse_matrix(data)
                self.assertEqual(raised.exception.reason, reason)


if __name__ == "__main__":
    unittest.main()

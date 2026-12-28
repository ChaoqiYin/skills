"""Offline tests for configured parent record fields, child creation and parent context."""

import contextlib
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins/bottack/skills/lark-issue-tracker/scripts"
sys.path.insert(0, str(SCRIPTS))
import child_record  # noqa: E402
import hierarchy  # noqa: E402
import reset_table  # noqa: E402

COLUMNS = [
    ("标题", "fldTitle", "text"),
    ("任务类型", "fldType", "select"),
    ("父记录", "fldParent", "link"),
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
    return 200, json.dumps({"code": code, "data": data}).encode()


def auth():
    return 200, json.dumps({"code": 0, "tenant_access_token": "tenant_sentinel",
                            "expire": 7200}).encode()


def matrix(records, columns=COLUMNS, record_not_found=None):
    field_names = [name for name, unused_id, unused_type in columns]
    field_ids = [ident for unused_name, ident, unused_type in columns]
    field_types = [kind for unused_name, unused_id, kind in columns]
    return {
        "fields": field_names,
        "field_id_list": field_ids,
        "field_type_list": field_types,
        "record_id_list": [record_id for record_id, cells in records],
        "data": [[cells.get(ident) for ident in field_ids] for record_id, cells in records],
        "timezone": "Asia/Shanghai",
        "has_more": False,
        **({"record_not_found": record_not_found} if record_not_found is not None else {}),
    }


class Remote:
    def __init__(self, field, records, created=None):
        self.field = field
        self.records = records
        self.created = created if created is not None else {
            "record": {"record_id": "recChild"}, "created": True}
        self.calls = []
        self.upserts = []

    def field_get(self, field_id):
        self.calls.append(("field-get", field_id))
        return self.field

    def record_get(self, record_id):
        self.calls.append(("record-get", record_id))
        if callable(self.records):
            return self.records(record_id)
        return self.records[record_id]

    def upsert(self, payload):
        self.calls.append(("upsert", payload))
        self.upserts.append(payload)
        return self.created


class ChildRecordTests(unittest.TestCase):
    MODES = ("direct",)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / ".bottack").mkdir()
        (self.root / ".env.local").write_text("APP_ID=app\nAPP_SECRET=private_sentinel\n")
        self.parent_field = {
            "id": "fldParent", "name": "上级任务", "type": "link", "link_table": "tbl",
            "bidirectional": False, "multiple": False,
        }
        self.parent_record = matrix([("recParent", {"fldTitle": "Parent task"})])
        self.child_readback = matrix([
            ("recChild", {"fldTitle": "子任务", "fldParent": [{"id": "recParent"}]}),
        ])
        self.config = {
            "envFile": ".env.local",
            "issueTracker": {
                "provider": "lark-base",
                "identity": "bot",
                "baseToken": "base",
                "tableId": "tbl",
                "app": {"appIdEnv": "${APP_ID}", "appSecretEnv": "${APP_SECRET}"},
                "fields": {"dependencies": "fldDeps", "title": "fldTitle",
                           "taskType": "fldType", "parentRecord": "fldParent"},
                "states": {"pending": "待处理", "ready": "待执行", "in_progress": "进行中"},
            },
        }

    def write_config(self):
        (self.root / ".bottack/config.json").write_text(json.dumps(self.config))

    def remote(self, field=None, records=None, created=None):
        return Remote(
            copy.deepcopy(self.parent_field) if field is None else field,
            {"recParent": self.parent_record, "recChild": self.child_readback}
            if records is None else records,
            created)

    def direct_handler(self, remote):
        def handler(method, path, body, headers):
            parsed = urlsplit(path)
            if path == "/open-apis/auth/v3/tenant_access_token/internal":
                return auth()
            if "/views" in parsed.path:
                raise AssertionError(f"Unexpected view request: {method} {path}")
            if method == "GET" and "/fields/" in parsed.path:
                field_id = parsed.path.rsplit("/", 1)[1]
                return response(remote.field_get(field_id))
            if method == "POST" and parsed.path.endswith("/records/batch_get"):
                record_ids = json.loads(body)["record_id_list"]
                self.assertEqual(len(record_ids), 1)
                return response(remote.record_get(record_ids[0]))
            if method == "POST" and parsed.path.endswith("/records"):
                return response(remote.upsert(json.loads(body)))
            raise AssertionError(f"Unexpected direct request: {method} {path}")
        return handler

    @contextlib.contextmanager
    def transport(self, mode, remote):
        self.assertEqual(mode, "direct")
        self.write_config()
        FakeConnection.handler = staticmethod(self.direct_handler(remote))
        with patch("http.client.HTTPSConnection", FakeConnection):
            yield

    def invoke_main(self, module, arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = module.main(["--project", str(self.root), *arguments])
        self.assertNotIn("private_sentinel", stdout.getvalue() + stderr.getvalue())
        self.assertNotIn("tenant_sentinel", stdout.getvalue() + stderr.getvalue())
        stream = stdout.getvalue() if stdout.getvalue() else stderr.getvalue()
        return status, json.loads(stream)

    def invoke(self, arguments):
        return self.invoke_main(child_record, arguments)

    def create_args(self, payload=None, parent_id="recParent"):
        if payload is None:
            payload = {"fldTitle": "Child task",
                       "fldType": [reset_table.UI["taskTypes"][-1]]}
        return ["create", "--parent-record-id", parent_id, "--json", json.dumps(payload)]

    def read_parent_args(self, record_id="recChild"):
        return ["read-parent", "--record-id", record_id]

    def test_create_uses_parent_record_mapping_without_view_config(self):
        for mode in self.MODES:
            with self.subTest(mode=mode):
                remote = self.remote()
                with self.transport(mode, remote):
                    status, output = self.invoke(self.create_args())
                self.assertEqual(status, 0)
                self.assertEqual(output["ok"], True)
                self.assertEqual(output["identity"], "bot")
                self.assertEqual(output["data"], {
                    "recordId": "recChild", "parentRecordId": "recParent",
                    "fieldId": "fldParent", "verified": True})
                self.assertEqual(remote.calls, [
                    ("field-get", "fldParent"),
                    ("record-get", "recParent"),
                    ("upsert", {"fldTitle": "Child task",
                                "fldType": [reset_table.UI["taskTypes"][-1]],
                                "fldParent": [{"id": "recParent"}]}),
                    ("record-get", "recChild"),
                ])

    def test_other_configured_fields_and_legacy_view_values_do_not_change_requests(self):
        for mode in self.MODES:
            with self.subTest(mode=mode):
                self.config["issueTracker"]["viewId"] = "vewUnused"
                remote = self.remote()
                with self.transport(mode, remote):
                    status, output = self.invoke(self.create_args())
                self.assertEqual(status, 0)
                self.assertEqual(remote.calls[:2], [
                    ("field-get", "fldParent"), ("record-get", "recParent")])
                self.assertFalse(any(call[0] == "view" for call in remote.calls))

                remote = self.remote()
                with self.transport(mode, remote):
                    status, output = self.invoke_main(
                        hierarchy, self.read_parent_args())
                self.assertEqual(status, 0)
                self.assertNotIn("viewId", output["data"])
                self.assertEqual(remote.calls[0], ("field-get", "fldParent"))

    def test_legacy_view_arguments_are_rejected_by_both_commands(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as error:
                child_record.main([
                    "--project", str(self.root), "create", "--view-id", "vew",
                    "--parent-record-id", "recParent", "--json", "{}"])
        self.assertEqual(error.exception.code, 2)
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as error:
                hierarchy.main([
                    "--project", str(self.root), "read-parent",
                    "--record-id", "recChild", "--view-id", "vew"])
        self.assertEqual(error.exception.code, 2)

    def test_missing_or_invalid_parent_record_mapping_fails_before_requests(self):
        cases = [
            lambda fields: fields.pop("parentRecord"),
            lambda fields: fields.update(parentRecord=None),
            lambda fields: fields.update(parentRecord=""),
            lambda fields: fields.update(parentRecord="../fldParent"),
            lambda fields: fields.update(parentRecord=123),
            lambda fields: fields.update(dependencies="fldParent"),
            lambda fields: fields.update(title="fldParent"),
            lambda fields: fields.update(status="fldParent"),
        ]
        for index, change in enumerate(cases):
            for mode in self.MODES:
                for command in ("create", "read-parent"):
                    with self.subTest(case=index, mode=mode, command=command):
                        self.setUp()
                        change(self.config["issueTracker"]["fields"])
                        remote = self.remote()
                        arguments = self.create_args() if command == "create" \
                            else self.read_parent_args()
                        with self.transport(mode, remote):
                            status, output = self.invoke_main(
                                child_record if command == "create" else hierarchy, arguments)
                        self.assertEqual(status, 2)
                        self.assertEqual(output["error"]["type"], "configuration")
                        self.assertEqual(remote.calls, [])

    def test_parent_field_metadata_is_verified(self):
        cases = [
            lambda field: field.update(type="text"),
            lambda field: field.update(type="lookup"),
            lambda field: field.update(bidirectional=True),
            lambda field: field.update(multiple=True),
            lambda field: field.update(link_table="tblOther"),
            lambda field: field.update(link_table=" "),
            lambda field: field.update(link_table=None),
            lambda field: field.update(link_table_id="tblOther"),
            lambda field: field.update(is_primary=True),
            lambda field: field.update(name=""),
            lambda field: field.update(name=" "),
            lambda field: field.pop("name"),
            lambda field: field.pop("link_table"),
            lambda field: field.update(link_table={"table_id": "tblOther"}),
            lambda field: field.update(link_table={"table_id": " "}),
            lambda field: field.update(link_table={"table_id": "tbl", "id": "tblOther"}),
            lambda field: field.update(link_table={"id": "tbl"}, link_table_id="tblOther"),
            lambda field: field.update(link_table={"table_id": None, "id": "tbl"}),
            lambda field: field.update(table_id="tblOther"),
            lambda field: field.update(tableId="tblOther"),
            lambda field: field.update(id="fldOther"),
        ]
        for index, change in enumerate(cases):
            for mode in self.MODES:
                with self.subTest(case=index, mode=mode):
                    field = copy.deepcopy(self.parent_field)
                    change(field)
                    remote = self.remote(field=field)
                    with self.transport(mode, remote):
                        status, output = self.invoke(self.create_args())
                    self.assertEqual(status, 2)
                    self.assertEqual(output["error"]["type"], "hierarchy")
                    self.assertEqual(remote.calls, [("field-get", "fldParent")])
                    self.assertEqual(remote.upserts, [])

        for mode in self.MODES:
            with self.subTest(mode=mode, command="read-parent"):
                field = dict(self.parent_field, bidirectional=True)
                remote = self.remote(field=field)
                with self.transport(mode, remote):
                    status, output = self.invoke_main(hierarchy, self.read_parent_args())
                self.assertEqual(status, 2)
                self.assertEqual(output["error"]["type"], "hierarchy")
                self.assertEqual(remote.calls, [("field-get", "fldParent")])

    def test_parent_field_is_primary_requires_false_none_or_missing(self):
        invalid = [True, 1, 0, "false", "true", [], {}]
        for index, value in enumerate(invalid):
            for mode in self.MODES:
                for command in ("create", "read-parent"):
                    with self.subTest(case=index, mode=mode, command=command):
                        field = dict(self.parent_field, is_primary=value)
                        remote = self.remote(field=field)
                        arguments = self.create_args() if command == "create" \
                            else self.read_parent_args()
                        with self.transport(mode, remote):
                            status, output = self.invoke_main(
                                child_record if command == "create" else hierarchy,
                                arguments)
                        self.assertEqual(status, 2)
                        self.assertEqual(output["error"]["type"], "hierarchy")
                        self.assertEqual(remote.calls, [("field-get", "fldParent")])
                        self.assertEqual(remote.upserts, [])

        valid = [{}, {"is_primary": False}, {"is_primary": None}]
        for index, extra in enumerate(valid):
            for mode in self.MODES:
                for command in ("create", "read-parent"):
                    with self.subTest(valid=index, mode=mode, command=command):
                        field = dict(self.parent_field, **extra)
                        remote = self.remote(field=field)
                        arguments = self.create_args() if command == "create" \
                            else self.read_parent_args()
                        with self.transport(mode, remote):
                            status, output = self.invoke_main(
                                child_record if command == "create" else hierarchy,
                                arguments)
                        self.assertEqual(status, 0, output)
                        self.assertEqual(len(remote.upserts),
                                         1 if command == "create" else 0)

    def test_parent_field_accepts_valid_metadata_shapes_and_names(self):
        cases = [
            {},
            {"multiple": None, "bidirectional": None},
            {"link_table": {"table_id": "tbl"}},
            {"link_table": {"id": "tbl"}},
            {"link_table": "tbl", "link_table_id": {"table_id": "tbl"}},
            {"link_table": {"table_id": "tbl", "id": "tbl"}, "link_table_id": "tbl"},
            {"name": reset_table.UI["fields"]["parentRecord"]},
            {"name": "Parent Link"},
        ]
        for index, metadata in enumerate(cases):
            for mode in self.MODES:
                with self.subTest(case=index, mode=mode):
                    field = dict(copy.deepcopy(self.parent_field), **metadata)
                    if "multiple" in metadata and metadata["multiple"] is None:
                        field.pop("multiple")
                    if "bidirectional" in metadata and metadata["bidirectional"] is None:
                        field.pop("bidirectional")
                    remote = self.remote(field=field)
                    with self.transport(mode, remote):
                        status, output = self.invoke(self.create_args())
                    self.assertEqual(status, 0, output)
                    self.assertTrue(output["data"]["verified"])
                    self.assertEqual(remote.upserts[0]["fldParent"],
                                     [{"id": "recParent"}])

    def test_validate_hierarchy_field_allows_parent_record_self_mapping(self):
        field = copy.deepcopy(self.parent_field)
        hierarchy.validate_hierarchy_field(
            field, "fldParent", "tbl",
            {"parentRecord": "fldParent", "title": "fldTitle", "dependencies": "fldDeps"})
        for mapping in (
            {"dependencies": "fldParent"},
            {"title": "fldParent"},
            {"parentRecord": "fldParent", "status": "fldParent"},
        ):
            with self.subTest(mapping=mapping):
                with self.assertRaises(hierarchy.DataError) as error:
                    hierarchy.validate_hierarchy_field(field, "fldParent", "tbl", mapping)
                self.assertIn("issueTracker.fields", str(error.exception))

    def test_reset_view_helpers_remain_compatible(self):
        data = {"view": {
            "view_id": "vew", "table_id": "tbl",
            "property": {"hierarchy_config": {"field_id": "fldParent"}}}}
        self.assertEqual(
            hierarchy.parse_view(data, "vew", "tbl"), data["view"])
        self.assertEqual(
            hierarchy.hierarchy_field_from_view(data, "vew", "tbl"), "fldParent")

    def test_parent_record_must_exist_in_target_table_before_create(self):
        cases = [
            matrix([("recParent", {})], record_not_found=["recParent"]),
            matrix([], record_not_found=["recParent"]),
            matrix([("recOther", {"fldTitle": "Other record"})]),
            matrix([("recParent", {"fldTitle": "Parent task"}),
                    ("recParent", {"fldTitle": "Duplicate record"})]),
        ]
        for index, parent_response in enumerate(cases):
            for mode in self.MODES:
                with self.subTest(case=index, mode=mode):
                    remote = self.remote(records={
                        "recParent": parent_response,
                        "recChild": self.child_readback,
                    })
                    with self.transport(mode, remote):
                        status, output = self.invoke(self.create_args())
                    self.assertEqual(status, 2)
                    self.assertEqual(output["error"]["type"], "invalid_parent")
                    self.assertEqual(remote.calls, [
                        ("field-get", "fldParent"), ("record-get", "recParent")])
                    self.assertEqual(remote.upserts, [])

    def test_parent_record_response_table_must_match_target_table(self):
        conflicts = [
            {"table_id": "tblOther"},
            {"tableId": "tblOther"},
            {"table_id": "", "tableId": None},
            {"table_id": "tbl", "tableId": "tblOther"},
            {"table_id": "tblOther", "tableId": "tbl"},
        ]
        for index, metadata in enumerate(conflicts):
            for mode in self.MODES:
                with self.subTest(case=index, mode=mode):
                    parent = dict(self.parent_record, **metadata)
                    remote = self.remote(records={
                        "recParent": parent,
                        "recChild": self.child_readback,
                    })
                    with self.transport(mode, remote):
                        status, output = self.invoke(self.create_args())
                    self.assertEqual(status, 2)
                    self.assertEqual(output["error"]["type"], "invalid_parent")
                    self.assertIn("another table", output["error"]["message"])
                    self.assertEqual(remote.calls, [
                        ("field-get", "fldParent"), ("record-get", "recParent")])
                    self.assertEqual(remote.upserts, [])

        matches = [
            {"table_id": "tbl"},
            {"tableId": "tbl"},
            {"table_id": "tbl", "tableId": "tbl"},
            {"table_id": None, "tableId": None},
        ]
        for index, metadata in enumerate(matches):
            for mode in self.MODES:
                with self.subTest(match=index, mode=mode):
                    parent = dict(self.parent_record, **metadata)
                    child = dict(self.child_readback, **metadata)
                    remote = self.remote(records={
                        "recParent": parent,
                        "recChild": child,
                    })
                    with self.transport(mode, remote):
                        status, output = self.invoke(self.create_args())
                    self.assertEqual(status, 0, output)
                    self.assertEqual(output["data"]["recordId"], "recChild")
                    self.assertEqual(len(remote.upserts), 1)

    def test_created_child_readback_table_must_match_target_table(self):
        conflicts = [
            {"table_id": "tblOther"},
            {"tableId": "tblOther"},
            {"table_id": "", "tableId": None},
            {"table_id": "tbl", "tableId": "tblOther"},
            {"table_id": "tblOther", "tableId": "tbl"},
        ]
        for index, metadata in enumerate(conflicts):
            for mode in self.MODES:
                with self.subTest(case=index, mode=mode):
                    readback = dict(self.child_readback, **metadata)
                    remote = self.remote(records={
                        "recParent": self.parent_record,
                        "recChild": readback,
                    })
                    with self.transport(mode, remote):
                        status, output = self.invoke(self.create_args())
                    self.assertEqual(status, 1)
                    self.assertEqual(output["error"]["type"], "verification")
                    self.assertIn("recChild", output["error"]["message"])
                    self.assertIn("another table", output["error"]["message"])
                    self.assertIn("inspect the table before retrying",
                                  output["error"]["message"])
                    self.assertEqual(len(remote.upserts), 1)
                    self.assertEqual(remote.calls[-2][0], "upsert")
                    self.assertEqual(remote.calls[-1], ("record-get", "recChild"))

        for index, metadata in enumerate(({"table_id": "tbl"}, {"tableId": "tbl"})):
            for mode in self.MODES:
                with self.subTest(match=index, mode=mode):
                    readback = dict(self.child_readback, **metadata)
                    remote = self.remote(records={
                        "recParent": self.parent_record,
                        "recChild": readback,
                    })
                    with self.transport(mode, remote):
                        status, output = self.invoke(self.create_args())
                    self.assertEqual(status, 0, output)
                    self.assertTrue(output["data"]["verified"])

    def test_payload_cannot_set_parent_field_by_id_or_actual_name(self):
        cases = [
            ({"fldParent": [{"id": "recOther"}]}, "Parent link"),
            ({"Parent link": [{"id": "recOther"}]}, "Parent link"),
            ({reset_table.UI["fields"]["parentRecord"]: [{"id": "recOther"}]},
             reset_table.UI["fields"]["parentRecord"]),
            ({"fldParent": [], "Parent link": [{"id": "recOther"}]}, "Parent link"),
        ]
        for index, (payload, field_name) in enumerate(cases):
            for mode in self.MODES:
                with self.subTest(case=index, mode=mode):
                    remote = self.remote(field=dict(self.parent_field, name=field_name))
                    with self.transport(mode, remote):
                        status, output = self.invoke(self.create_args(payload))
                    self.assertEqual(status, 2)
                    self.assertEqual(output["error"]["type"], "invalid_arguments")
                    self.assertEqual(remote.upserts, [])
                    self.assertFalse(any(call[0] == "upsert" for call in remote.calls))

    def test_invalid_payload_json_stops_before_create(self):
        raw_cases = [
            "[]",
            '"text"',
            "null",
            '{"fldTitle":"a","fldTitle":"b"}',
            '{" ":"value"}',
            '{"fldTitle":NaN}',
            '{"fldTitle":Infinity}',
        ]
        for index, raw in enumerate(raw_cases):
            for mode in self.MODES:
                with self.subTest(case=index, mode=mode):
                    remote = self.remote()
                    arguments = ["create", "--parent-record-id", "recParent",
                                 "--json", raw]
                    with self.transport(mode, remote):
                        status, output = self.invoke(arguments)
                    self.assertEqual(status, 2)
                    self.assertEqual(output["error"]["type"], "invalid_arguments")
                    self.assertEqual(remote.upserts, [])

    def test_unverified_create_and_readback_mismatch_never_retry(self):
        for mode in self.MODES:
            with self.subTest(mode=mode, case="missing-id"):
                remote = self.remote(created={})
                with self.transport(mode, remote):
                    status, output = self.invoke(self.create_args())
                self.assertEqual(status, 1)
                self.assertEqual(output["error"]["type"], "verification")
                self.assertEqual(len(remote.upserts), 1)
                self.assertEqual(remote.calls[-1][0], "upsert")

            readbacks = [
                matrix([("recChild", {
                    "fldTitle": "Child task", "fldParent": [{"id": "recOther"}]})]),
                matrix([("recChild", {"fldTitle": "Child task"})]),
                matrix([("recChild", {
                    "fldTitle": "Child task",
                    "fldParent": [{"id": "recParent"}, {"id": "recOther"}]})]),
                matrix([("recChild", {"fldTitle": "Child task", "fldParent": [{}]})]),
                matrix([("recChild", {
                    "fldTitle": "Child task", "fldParent": [{"id": "recParent"}]})],
                    columns=[(reset_table.UI["fields"]["title"], "fldTitle", "text"),
                             (reset_table.UI["fields"]["parentRecord"], "fldParent", "user")]),
                matrix([("recChild", {"fldTitle": "Child task"})],
                       columns=[(reset_table.UI["fields"]["title"], "fldTitle", "text")]),
            ]
            for index, readback in enumerate(readbacks):
                with self.subTest(mode=mode, readback=index):
                    remote = self.remote(records={
                        "recParent": self.parent_record,
                        "recChild": readback,
                    })
                    with self.transport(mode, remote):
                        status, output = self.invoke(self.create_args())
                    self.assertEqual(status, 1)
                    self.assertEqual(output["error"]["type"], "verification")
                    self.assertIn("recChild", output["error"]["message"])
                    self.assertIn("inspect the table before retrying",
                                  output["error"]["message"])
                    self.assertEqual(len(remote.upserts), 1)
                    self.assertEqual(remote.calls[-2][0], "upsert")
                    self.assertEqual(remote.calls[-1], ("record-get", "recChild"))

    def test_parent_field_must_remain_link_in_readback_and_read_parent(self):
        readback = matrix(
            [("recChild", {
                "fldTitle": "Child task", "fldParent": [{"id": "recParent"}]})],
            columns=[(reset_table.UI["fields"]["title"], "fldTitle", "text"),
                     (reset_table.UI["fields"]["parentRecord"], "fldParent", "user")])
        for mode in self.MODES:
            with self.subTest(mode=mode, command="create"):
                remote = self.remote(records={
                    "recParent": self.parent_record, "recChild": readback})
                with self.transport(mode, remote):
                    status, output = self.invoke(self.create_args())
                self.assertEqual(status, 1)
                self.assertEqual(output["error"]["type"], "verification")
                self.assertIn("recChild", output["error"]["message"])
                self.assertIn("inspect the table before retrying",
                              output["error"]["message"])
                self.assertEqual(len(remote.upserts), 1)
                self.assertEqual(remote.calls[-1], ("record-get", "recChild"))

            with self.subTest(mode=mode, command="read-parent"):
                remote = self.remote(records={"recChild": readback})
                with self.transport(mode, remote):
                    status, output = self.invoke_main(
                        hierarchy, self.read_parent_args())
                self.assertEqual(status, 1)
                self.assertEqual(output["error"]["type"], "hierarchy")
                self.assertEqual(remote.calls, [
                    ("field-get", "fldParent"), ("record-get", "recChild")])

    def test_readback_request_failure_reports_record_id_without_retry(self):
        self.write_config()
        remote = self.remote()
        direct_handler = self.direct_handler(remote)

        def failing_direct(method, path, body, headers):
            if method == "POST" and path.endswith("/records/batch_get"):
                record_id = json.loads(body)["record_id_list"][0]
                if record_id == "recChild":
                    return 500, b""
            return direct_handler(method, path, body, headers)

        FakeConnection.handler = staticmethod(failing_direct)
        with patch("http.client.HTTPSConnection", FakeConnection):
            status, output = self.invoke(self.create_args())
        self.assertEqual(status, 1)
        self.assertEqual(output["error"]["type"], "http_error")
        self.assertIn("recChild", output["error"]["message"])
        self.assertIn("inspect the table before retrying", output["error"]["message"])
        self.assertEqual(len(remote.upserts), 1)
        self.assertEqual(remote.calls[-1][0], "upsert")

    def test_read_parent_returns_parent_context_without_writes(self):
        for mode in self.MODES:
            with self.subTest(mode=mode):
                remote = self.remote()
                with self.transport(mode, remote):
                    status, output = self.invoke_main(
                        hierarchy, self.read_parent_args())
                self.assertEqual(status, 0)
                self.assertEqual(output["data"]["recordId"], "recChild")
                self.assertEqual(output["data"]["fieldId"], "fldParent")
                self.assertEqual(output["data"]["parentRecordId"], "recParent")
                self.assertEqual(output["data"]["parentFields"]["fldTitle"], "Parent task")
                self.assertEqual(output["data"]["parentFields"]["fldParent"], [])
                self.assertEqual(remote.calls, [
                    ("field-get", "fldParent"),
                    ("record-get", "recChild"),
                    ("record-get", "recParent"),
                ])
                self.assertEqual(remote.upserts, [])

    def test_read_parent_accepts_custom_field_name_and_empty_parent_cells(self):
        for mode in self.MODES:
            for cell, expected_calls in (
                (None, 2), ([], 2),
            ):
                with self.subTest(mode=mode, cell=cell):
                    record = matrix(
                        [("recChild", {"fldTitle": "Child task", "fldParent": cell})])
                    remote = self.remote(
                        field=dict(self.parent_field, name="Custom parent column"),
                        records={"recChild": record})
                    with self.transport(mode, remote):
                        status, output = self.invoke_main(
                            hierarchy, self.read_parent_args())
                    self.assertEqual(status, 0, output)
                    self.assertEqual(len(remote.calls), expected_calls)
                    self.assertIsNone(output["data"]["parentRecordId"])
                    self.assertIsNone(output["data"]["parentFields"])

        for value in ("recParent", {"id": "recParent"}, {"record_id": "recParent"}):
            with self.subTest(value=value):
                self.assertEqual(hierarchy.link_record_ids(value), ["recParent"])
        for value in ("bad id", [123], [{"id": "recParent", "recordId": "recOther"}]):
            with self.subTest(value=value):
                with self.assertRaises(hierarchy.DataError):
                    hierarchy.link_record_ids(value)

    def test_read_parent_rejects_ambiguous_or_malformed_parent_values(self):
        cells = [
            [{"id": "recParent"}, {"id": "recOther"}],
            [{"id": "recParent"}, {"id": "recParent"}],
            [{}],
            [{"id": ""}],
            [{"id": "recParent", "record_id": "recOther"}],
        ]
        for index, cell in enumerate(cells):
            for mode in self.MODES:
                with self.subTest(case=index, mode=mode):
                    record = matrix(
                        [("recChild", {"fldTitle": "Child task", "fldParent": cell})])
                    remote = self.remote(records={
                        "recChild": record, "recParent": self.parent_record,
                        "recOther": self.parent_record,
                    })
                    with self.transport(mode, remote):
                        status, output = self.invoke_main(
                            hierarchy, self.read_parent_args())
                    self.assertEqual(status, 2)
                    self.assertEqual(output["error"]["type"], "hierarchy")
                    self.assertEqual(remote.calls, [
                        ("field-get", "fldParent"), ("record-get", "recChild")])

    def test_read_parent_handles_missing_field_and_missing_records(self):
        missing_column = matrix(
            [("recChild", {"fldTitle": "Child task"})],
            columns=[(reset_table.UI["fields"]["title"], "fldTitle", "text")])
        wrong_type = matrix(
            [("recChild", {
                "fldTitle": "Child task", "fldParent": [{"id": "recParent"}]})],
            columns=[(reset_table.UI["fields"]["title"], "fldTitle", "text"),
                     (reset_table.UI["fields"]["parentRecord"], "fldParent", "user")])
        missing_record = matrix([], record_not_found=["recChild"])
        missing_parent = matrix([("recParent", {})], record_not_found=["recParent"])
        cases = [
            ({"recChild": missing_column}, 1, "hierarchy"),
            ({"recChild": wrong_type}, 1, "hierarchy"),
            ({"recChild": missing_record}, 1, "hierarchy"),
            ({"recChild": self.child_readback, "recParent": missing_parent},
             2, "invalid_parent"),
        ]
        for index, (records, expected_status, expected_type) in enumerate(cases):
            for mode in self.MODES:
                with self.subTest(case=index, mode=mode):
                    remote = self.remote(records=records)
                    with self.transport(mode, remote):
                        status, output = self.invoke_main(
                            hierarchy, self.read_parent_args())
                    self.assertEqual(status, expected_status)
                    self.assertEqual(output["error"]["type"], expected_type)
                    self.assertEqual(remote.upserts, [])

    def test_read_parent_checks_table_ownership_of_task_and_parent(self):
        conflicts = [
            {"table_id": "tblOther"},
            {"tableId": "tblOther"},
            {"table_id": "", "tableId": None},
            {"table_id": "tbl", "tableId": "tblOther"},
        ]
        for index, metadata in enumerate(conflicts):
            for mode in self.MODES:
                with self.subTest(case=index, mode=mode, record="task"):
                    record = dict(self.child_readback, **metadata)
                    remote = self.remote(records={
                        "recChild": record,
                        "recParent": self.parent_record,
                    })
                    with self.transport(mode, remote):
                        status, output = self.invoke_main(
                            hierarchy, self.read_parent_args())
                    self.assertEqual(status, 1)
                    self.assertEqual(output["error"]["type"], "hierarchy")
                    self.assertIn("another table", output["error"]["message"])
                    self.assertEqual(remote.calls, [
                        ("field-get", "fldParent"),
                        ("record-get", "recChild"),
                    ])
                    self.assertEqual(remote.upserts, [])

                with self.subTest(case=index, mode=mode, record="parent"):
                    parent = dict(self.parent_record, **metadata)
                    remote = self.remote(records={
                        "recChild": self.child_readback,
                        "recParent": parent,
                    })
                    with self.transport(mode, remote):
                        status, output = self.invoke_main(
                            hierarchy, self.read_parent_args())
                    self.assertEqual(status, 2)
                    self.assertEqual(output["error"]["type"], "invalid_parent")
                    self.assertIn("another table", output["error"]["message"])
                    self.assertEqual(remote.calls, [
                        ("field-get", "fldParent"),
                        ("record-get", "recChild"),
                        ("record-get", "recParent"),
                    ])

        for index, metadata in enumerate((
                {"table_id": "tbl"},
                {"tableId": "tbl"},
                {"table_id": "tbl", "tableId": "tbl"},
                {"table_id": None, "tableId": None})):
            for mode in self.MODES:
                with self.subTest(match=index, mode=mode):
                    record = dict(self.child_readback, **metadata)
                    parent = dict(self.parent_record, **metadata)
                    remote = self.remote(records={
                        "recChild": record,
                        "recParent": parent,
                    })
                    with self.transport(mode, remote):
                        status, output = self.invoke_main(
                            hierarchy, self.read_parent_args())
                    self.assertEqual(status, 0, output)
                    self.assertEqual(output["data"]["recordId"], "recChild")
                    self.assertEqual(output["data"]["parentRecordId"], "recParent")


if __name__ == "__main__":
    unittest.main()

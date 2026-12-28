import unittest

import sys
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/bottack/skills/lark-issue-tracker/scripts"
sys.path.insert(0, str(SCRIPTS))
import record_query  # noqa: E402


class RecordQueryTests(unittest.TestCase):
    def test_valid_filters_keep_names_operators_scalars_and_objects(self):
        cases = [
            {"logic": "and", "conditions": [["处理状态", "==", ["待验证"]]]},
            {"logic": "and", "conditions": [["fldStatus", "!=", ["已拒绝"]]]},
            {"logic": "and", "conditions": [["fldScore", ">=", [10]],
                                             ["fldScore", "<", [3.5]],
                                             ["fldFlag", "==", [True]]]},
            {"logic": "or", "conditions": [["fldStatus", "intersects", ["已解决"]],
                                           ["fldStatus", "disjoint", ["已拒绝", "已取消"]]]},
            {"logic": "and", "conditions": [["fldText", "empty", []],
                                            ["fldText", "non_empty", []]]},
            {"logic": "and", "conditions": [
                ["fldLink", "intersects", [{"id": "rec1", "text": "记录"}]],
                ["fldPerson", "intersects", [{"open_id": "ou_1"}]]]},
            {"logic": "and", "conditions": [["fldMatrix", "==", [["a", "b"], ["c"]]]]},
            {"logic": "and", "conditions": [["fldStatus", "==", "待验证"]]},
            {"logic": "and", "conditions": [["fldScore", ">=", 3],
                                            ["fldFlag", "==", True]]},
            {"logic": "and", "conditions": [
                ["fldLink", "intersects", [{"id": "rec1", "text": "记录"}]]]},
            {"logic": "and", "conditions": [["fldStatus", "empty", []],
                                            ["fldStatus", "non_empty", []]]},
            {"logic": "and", "conditions": [
                ["fldStatus", "==", ["待验证"]],
                {"logic": "or", "conditions": [["fldScore", ">", [1]],
                                               ["fldScore", "<", [0]]]}]},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                self.assertEqual(record_query.validate_filter(payload), payload)
                text = record_query.serialize_filter(payload)
                self.assertEqual(record_query.parse_filter_json(text), payload)

    def test_two_item_empty_conditions_follow_official_protocol(self):
        payloads = [
            {"logic": "and", "conditions": [["fldText", "empty"]]},
            {"logic": "or", "conditions": [["fldLink", "non_empty"]]},
            {"logic": "and", "conditions": [["fldText", "empty"],
                                            ["fldLink", "non_empty", []]]},
        ]
        for payload in payloads:
            with self.subTest(payload=payload):
                self.assertEqual(record_query.validate_filter(payload), payload)
                self.assertEqual(
                    record_query.parse_filter_json(record_query.serialize_filter(payload)),
                    payload)
        for condition in (["fldStatus", "=="], ["fldStatus", "!="],
                          ["fldStatus", ">"], ["fldStatus", ">="],
                          ["fldStatus", "<"], ["fldStatus", "<="],
                          ["fldStatus", "intersects"], ["fldStatus", "disjoint"],
                          ["fldStatus", "empty", [], "extra"]):
            with self.subTest(condition=condition):
                with self.assertRaises(ValueError):
                    record_query.validate_filter(
                        {"logic": "and", "conditions": [condition]})

    def test_invalid_filter_shapes_are_rejected(self):
        invalid = [
            {"logic": "xor", "conditions": []},
            {"logic": "and", "conditions": [["", "==", ["x"]]]},
            {"logic": "and", "conditions": [["   ", "==", ["x"]]]},
            {"logic": "and", "conditions": [[123, "==", ["x"]]]},
            {"logic": "and", "conditions": [["fldStatus", "like", ["x"]]]},
            {"logic": "and", "conditions": [["fldStatus", "intersects", {"id": "x"}]]},
            {"logic": "and", "conditions": [["fldStatus", "intersects"]]},
            {"logic": "and", "conditions": [["fldStatus", "==", [None]]]},
            {"logic": "and", "conditions": [["fldStatus", "==", [float("nan")]]]},
            {"logic": "and", "conditions": [["fldStatus", "==", [float("inf")]]]},
            {"logic": "and", "conditions": [["fldStatus", "==", [[["x"]]]]]},
            {"logic": "and", "conditions": [["fldStatus", "==", [{"id": {}}]]]},
            {"logic": "and", "conditions": [
                {"logic": "or", "conditions": []},
                ["fldStatus", "==", ["x"]]]},
            {"logic": "and", "conditions": [], "extra": True},
        ]
        for payload in invalid:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    record_query.validate_filter(payload)

    def test_parse_filter_json_rejects_empty_file_reference_and_nonfinite(self):
        for raw in ("{}", "", "@filter.json", " ",
                    '{"logic":"and","conditions":[["fld","==",[1e400]]]}',
                    '{"logic":"and","conditions":[],"logic":"and"}',
                    '{"logic":"and","conditions":[["fld","unknown",["x"]]]}'):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    record_query.parse_filter_json(raw)


if __name__ == "__main__":
    unittest.main()

"""revit_reader/normalize.py (stage R1): RAW reader records -> Snapshot v2, checked end to end
through mep_toolkit.completeness. Pure Python; no Revit (docs/reader_design.md 7.1)."""
import ast
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from dyn_checks import forbidden_uses  # noqa: E402
from mep_toolkit import completeness  # noqa: E402
from mep_toolkit.dictionary import load_dictionary  # noqa: E402
from mep_toolkit.findings import Status  # noqa: E402
from mep_toolkit.snapshot import SnapshotError, parse_snapshot  # noqa: E402
from revit_reader import normalize  # noqa: E402
from revit_reader.normalize import NormalizeError, build_snapshot, normalize_element, requested_parameters  # noqa: E402

SOURCE = os.path.join(ROOT, "revit_reader", "normalize.py")
DICT = load_dictionary(os.path.join(ROOT, "config", "parameter_dictionary.json"))
SHARED = [sp.name for sp in DICT.shared.parameters]
RACK_FAMILY = "SCADA_機櫃_PDU-01"


def prm(value="SCADA", storage="String", found=True, on_type=False, yes_no=False, read_only=False, error=None):
    return {"found": found, "on_type": on_type, "storage": storage, "value": value,
            "yes_no": yes_no, "read_only": read_only, "error": error}


ABSENT = dict(found=False, value=None, storage="None")


def raw(eid, category="OST_Conduit", family="電管", error=None, **params):
    names = [n for n, _, _ in requested_parameters(category, family or None, DICT)]
    given = {n: params.get(n, prm()) for n in names}
    return {"element_id": eid, "category": category, "family_name": family, "error": error,
            "parameters": given}


def rack_raw(eid, family=RACK_FAMILY, **overrides):
    values = {n: prm("X") for n in SHARED}
    values.update({"SCADA_編號": prm("PDU-01"), "備註": prm("SCADA")})
    values.update(overrides)
    return raw(eid, "OST_ElectricalEquipment", family, **values)


def findings_for(raws):
    doc = build_snapshot("C:\\test\\TEST-ESC-model.rvt", raws, DICT)
    return {(f.check, f.element_id): f for f in completeness.check_completeness(doc["elements"], DICT).findings}


def one(raws, eid):
    return [f for (_, e), f in findings_for(raws).items() if e == eid]


class SourceTest(unittest.TestCase):
    def test_no_revit_import_and_python_39(self):
        with open(SOURCE, encoding="utf-8") as f:
            source = f.read()
        self.assertEqual(forbidden_uses(source, strict=True), [])
        ast.parse(source, feature_version=(3, 9))


class RequestedParametersTest(unittest.TestCase):
    def test_conduit_reads_service_type_by_builtin_parameter_only(self):
        self.assertEqual(requested_parameters("OST_Conduit", "電管", DICT),
                         [("服務類型", "bip", "RBS_CTC_SERVICE_TYPE")])

    def test_equipment_reads_comments_by_builtin_parameter(self):
        self.assertEqual(requested_parameters("OST_ElectricalEquipment", "配電盤", DICT),
                         [("備註", "bip", "ALL_MODEL_INSTANCE_COMMENTS")])

    def test_rack_adds_every_dictionary_shared_parameter_by_guid(self):
        got = requested_parameters("OST_ElectricalEquipment", RACK_FAMILY, DICT)
        self.assertEqual(got[1:], [(sp.name, "guid", sp.guid) for sp in DICT.shared.parameters])
        self.assertEqual(len(got), 1 + 16)

    def test_every_dictionary_category_parameter_has_a_builtin_parameter(self):
        for rule in DICT.categories:
            with self.subTest(category=rule.key):
                requested_parameters(rule.key, None, DICT)

    def test_non_dictionary_category_is_refused(self):
        with self.assertRaises(NormalizeError):
            requested_parameters("OST_Walls", None, DICT)

    def test_rack_rule_is_the_same_as_the_core(self):
        for category, family in (("OST_ElectricalEquipment", RACK_FAMILY), ("OST_ElectricalEquipment", "x"),
                                 ("OST_Conduit", RACK_FAMILY), ("OST_ElectricalEquipment", None)):
            e = {"category": category, "family_name": family}
            self.assertEqual(normalize.is_rack(category, family, DICT), completeness._is_rack(e, DICT))


class ValueTest(unittest.TestCase):
    def test_string_value_and_empty(self):
        self.assertEqual(normalize_element(raw(1, 服務類型=prm("SCADA")), DICT)["parameters"], {"服務類型": "SCADA"})
        self.assertEqual(normalize_element(raw(1, 服務類型=prm(None)), DICT)["parameters"], {"服務類型": ""})

    def test_integer_and_yes_no(self):
        self.assertEqual(normalize_element(raw(1, 服務類型=prm(7, "Integer")), DICT)["parameters"], {"服務類型": "7"})
        self.assertEqual(normalize_element(raw(1, 服務類型=prm(1, "Integer", yes_no=True)), DICT)["parameters"], {"服務類型": "是"})
        self.assertEqual(normalize_element(raw(1, 服務類型=prm(0, "Integer", yes_no=True)), DICT)["parameters"], {"服務類型": "否"})

    def test_empty_family_name_is_null(self):
        self.assertIsNone(normalize_element(raw(1, family=""), DICT)["family_name"])

    def test_read_only_is_listed(self):
        e = normalize_element(raw(1, 服務類型=prm("SCADA", read_only=True)), DICT)
        self.assertEqual(e["read_only_parameters"], ["服務類型"])


class CompletenessEndToEndTest(unittest.TestCase):
    def test_correct_value_passes(self):
        self.assertEqual([f.status for f in one([raw(1)], 1)], [Status.PASS])

    def test_absent_on_instance_and_type_is_missing_fail(self):
        [f] = one([raw(1, 服務類型=prm(**ABSENT))], 1)
        self.assertEqual(f.status, Status.FAIL)
        self.assertIn("MISSING_PARAMETER", f.reason)

    def test_type_only_parameter_is_unverified_never_missing(self):  # D6 negative test
        [f] = one([raw(1, 服務類型=prm(**dict(ABSENT, on_type=True)))], 1)
        self.assertEqual(f.status, Status.UNVERIFIED)
        self.assertIn("參數僅存在於類型", f.reason)
        self.assertNotIn("MISSING", f.reason)

    def test_unsupported_storage_is_unverified_never_missing(self):  # D3 negative test
        for storage, value in (("Double", 1.5), ("ElementId", 5), ("None", None)):
            with self.subTest(storage=storage):
                [f] = one([raw(1, 服務類型=prm(value, storage))], 1)
                self.assertEqual(f.status, Status.UNVERIFIED)
                self.assertIn("型別不支援：服務類型 (%s)" % storage, f.reason)
                self.assertNotIn("MISSING", f.reason)

    def test_parameter_read_failure_is_unverified(self):
        [f] = one([raw(1, 服務類型=prm(error="InvalidOperationException: boom"))], 1)
        self.assertEqual(f.status, Status.UNVERIFIED)
        self.assertIn("讀取參數失敗：服務類型：InvalidOperationException: boom", f.reason)

    def test_element_failure_is_unverified_and_others_still_checked(self):
        found = findings_for([raw(1, error="RuntimeError: gone"), raw(2)])
        check = completeness.IDENT_CHECK_PREFIX + "OST_Conduit"
        self.assertEqual(found[(check, 1)].status, Status.UNVERIFIED)
        self.assertIn("讀取元件失敗：RuntimeError: gone", found[(check, 1)].reason)
        self.assertEqual(found[(check, 2)].status, Status.PASS)

    def test_read_only_wrong_value_fails_and_says_read_only(self):
        [f] = one([raw(1, 服務類型=prm("OTHER", read_only=True))], 1)
        self.assertEqual(f.status, Status.FAIL)
        self.assertIn("唯讀", f.reason)


class RackTest(unittest.TestCase):
    def test_complete_rack_passes_both_rack_checks(self):
        self.assertEqual({f.status for f in one([rack_raw(10)], 10)}, {Status.PASS})

    def test_no_dictionary_guid_found_is_unverified_not_sixteen_missing(self):  # reader_design 8.3, 11.3
        none_found = {n: prm(**ABSENT) for n in SHARED}
        fs = one([rack_raw(10, family="SCADA_機櫃_XLSX-004-01_SB10", **none_found)], 10)
        self.assertEqual({f.status for f in fs}, {Status.UNVERIFIED})
        for f in fs:
            self.assertIn("16 個共用參數 GUID", f.reason)
            self.assertNotIn("MISSING", f.reason)

    def test_some_guids_found_means_the_rest_are_missing(self):
        fs = {f.check: f for f in one([rack_raw(10, **{"SCADA_期別": prm(**ABSENT)})], 10)}
        f = fs[completeness.RACK_PARAMS_CHECK]
        self.assertEqual(f.status, Status.FAIL)
        self.assertIn("MISSING_PARAMETER", f.reason)
        self.assertIn("SCADA_期別", f.reason)


class BuildSnapshotTest(unittest.TestCase):
    def test_output_round_trips_through_the_contract(self):
        doc = build_snapshot("C:\\t\\TEST-ESC.rvt", [raw(1), rack_raw(10), raw(2, error="x")], DICT)
        source, elements = parse_snapshot(json.loads(json.dumps(doc, ensure_ascii=False)))
        self.assertEqual(source, "C:\\t\\TEST-ESC.rvt")
        self.assertEqual([e["element_id"] for e in elements], [1, 10, 2])
        self.assertNotIn("read_error", doc["elements"][0])
        self.assertEqual(doc["elements"][2]["read_error"], "讀取元件失敗：x")

    def test_unsaved_document_is_refused(self):
        for path in ("", "   ", None):
            with self.subTest(path=path), self.assertRaises(NormalizeError):
                build_snapshot(path, [raw(1)], DICT)

    def test_duplicate_element_id_is_refused(self):
        with self.assertRaises(SnapshotError):
            build_snapshot("C:\\t\\a.rvt", [raw(1), raw(1)], DICT)


class RawContractTest(unittest.TestCase):
    def test_extra_or_missing_raw_keys(self):
        r = raw(1)
        r["extra"] = 1
        with self.assertRaises(NormalizeError):
            normalize_element(r, DICT)
        r = raw(1)
        del r["error"]
        with self.assertRaises(NormalizeError):
            normalize_element(r, DICT)

    def test_parameters_must_be_exactly_the_requested_ones(self):
        r = raw(1)
        r["parameters"]["備註"] = prm()
        with self.assertRaises(NormalizeError):
            normalize_element(r, DICT)
        r = raw(1)
        r["parameters"] = {}
        with self.assertRaises(NormalizeError):
            normalize_element(r, DICT)

    def test_bad_value_types_are_reader_bugs(self):
        for bad in (prm(5, "String"), prm("5", "Integer"), prm(True, "Integer")):
            with self.subTest(bad=bad), self.assertRaises(NormalizeError):
                normalize_element(raw(1, 服務類型=bad), DICT)


if __name__ == "__main__":
    unittest.main()

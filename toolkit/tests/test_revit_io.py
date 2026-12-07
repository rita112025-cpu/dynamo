"""revit_reader/revit_io.py: reader AST rules, Python 3.9 syntax, and behaviour with FAKE Revit
objects. Behaviour in real Revit is not covered here (manual step, docs/reader_design.md 7.2)."""
import ast
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import fake_revit as fr  # noqa: E402
from fake_revit import BuiltInParameter, ElementId, FakeId, FakeIdOldApi, load_revit_io  # noqa: E402
from mep_toolkit.dictionary import load_dictionary  # noqa: E402
from reader_rules import reader_forbidden_uses  # noqa: E402
from revit_reader import normalize  # noqa: E402

SOURCE = os.path.join(ROOT, "revit_reader", "revit_io.py")
DICT = load_dictionary(os.path.join(ROOT, "config", "parameter_dictionary.json"))

rio = load_revit_io()


class Param:
    def __init__(self, level_id):
        self.level_id = level_id

    def AsElementId(self):
        return self.level_id


class Element:
    def __init__(self, level_id="missing", schedule_level=None, eid=1):
        if level_id != "missing":
            self.LevelId = level_id
        self.schedule_level = schedule_level
        self.Id = FakeId(eid)

    def get_Parameter(self, bip):
        assert bip == BuiltInParameter.SCHEDULE_LEVEL_PARAM
        return Param(self.schedule_level) if self.schedule_level is not None else None


class BrokenLevelElement(Element):
    @property
    def LevelId(self):
        raise RuntimeError("element is not valid")


class Doc:
    def __init__(self, elements=None, path="", workshared=False, central=""):
        self.elements = elements or {}
        self.PathName = path
        self.IsWorkshared = workshared
        self.central = central

    def GetElement(self, element_id):
        value = self.elements.get(element_id.Value)
        if isinstance(value, Exception):
            raise value
        return value

    def GetWorksharingCentralModelPath(self):
        return self.central


class SourceRulesTest(unittest.TestCase):
    def setUp(self):
        with open(SOURCE, encoding="utf-8") as f:
            self.source = f.read()

    def test_passes_the_reader_rules(self):
        self.assertEqual(reader_forbidden_uses(self.source), [])

    def test_parses_as_python_39(self):
        ast.parse(self.source, feature_version=(3, 9))

    def test_does_not_contain_batch_only_helpers(self):
        tree = ast.parse(self.source)
        names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
        self.assertEqual(names, {"id_int", "eid", "level_of", "document_paths", "_error_text",
                                 "current_document", "is_modified", "_instances", "count_elements",
                                 "storage_name", "_lookup", "read_parameter", "read_element",
                                 "read_elements", "model_facts"})
        for batch_only in ("open_target", "version_ok", "to_list"):
            self.assertNotIn(batch_only, names)

    def test_package_import_does_not_import_revit_io(self):
        sys.path.insert(0, ROOT)
        try:
            with mock.patch.dict(sys.modules):
                sys.modules.pop("revit_reader", None)
                import revit_reader  # noqa: F401
                self.assertNotIn("revit_reader.revit_io", sys.modules)
        finally:
            sys.path.remove(ROOT)


class IdTest(unittest.TestCase):
    def test_value_is_used(self):
        self.assertEqual(rio.id_int(FakeId(123456789012)), 123456789012)

    def test_falls_back_to_integer_value(self):
        self.assertEqual(rio.id_int(FakeIdOldApi(42)), 42)

    def test_result_is_a_python_int(self):
        self.assertIs(type(rio.id_int(FakeId(7))), int)

    def test_eid_reads_the_element_id(self):
        self.assertEqual(rio.eid(Element(eid=99)), 99)


class LevelOfTest(unittest.TestCase):
    LEVEL = object()

    def test_level_id(self):
        doc = Doc({5: self.LEVEL})
        self.assertEqual(rio.level_of(doc, Element(level_id=FakeId(5))), (self.LEVEL, None))

    def test_invalid_level_id_falls_back_to_schedule_level(self):
        doc = Doc({7: self.LEVEL})
        el = Element(level_id=ElementId.InvalidElementId, schedule_level=FakeId(7))
        self.assertEqual(rio.level_of(doc, el), (self.LEVEL, None))

    def test_no_level_id_attribute_falls_back_to_schedule_level(self):
        doc = Doc({7: self.LEVEL})
        self.assertEqual(rio.level_of(doc, Element(schedule_level=FakeId(7))), (self.LEVEL, None))

    def test_really_no_level_is_none_without_error(self):
        self.assertEqual(rio.level_of(Doc(), Element()), (None, None))
        el = Element(level_id=ElementId.InvalidElementId, schedule_level=ElementId.InvalidElementId)
        self.assertEqual(rio.level_of(Doc(), el), (None, None))

    def test_read_failure_is_an_error_not_no_level(self):
        level, error = rio.level_of(Doc(), BrokenLevelElement())
        self.assertIsNone(level)
        self.assertEqual(error, "RuntimeError: element is not valid")

    def test_get_element_failure_is_an_error(self):
        doc = Doc({5: RuntimeError("document closed")})
        self.assertEqual(rio.level_of(doc, Element(level_id=FakeId(5))),
                         (None, "RuntimeError: document closed"))

    def test_level_id_pointing_to_nothing_is_an_error(self):
        level, error = rio.level_of(Doc(), Element(level_id=FakeId(5)))
        self.assertIsNone(level)
        self.assertEqual(error, "level element 5 not found in the document")

    def test_uses_the_document_it_is_given(self):
        other = Doc({5: "other level"})
        self.assertEqual(rio.level_of(other, Element(level_id=FakeId(5))), ("other level", None))


class DocumentPathsTest(unittest.TestCase):
    def test_unsaved_project(self):
        self.assertEqual(rio.document_paths(Doc(path=None)),
                         {"path": "", "central": "", "central_error": ""})

    def test_saved_not_workshared(self):
        self.assertEqual(rio.document_paths(Doc(path="C:\\a\\B.rvt", central="ignored")),
                         {"path": "C:\\a\\B.rvt", "central": "", "central_error": ""})

    def test_workshared_central_path(self):
        doc = Doc(path="C:\\l\\B_user.rvt", workshared=True, central="\\\\srv\\B.rvt")
        self.assertEqual(rio.document_paths(doc),
                         {"path": "C:\\l\\B_user.rvt", "central": "\\\\srv\\B.rvt", "central_error": ""})

    def test_central_path_failure_is_reported(self):
        doc = Doc(path="C:\\l\\B.rvt", workshared=True, central="broken")
        self.assertEqual(rio.document_paths(doc),
                         {"path": "C:\\l\\B.rvt", "central": "", "central_error": "RuntimeError: bad model path"})


# ---- stage R2: reading ---------------------------------------------------------------------
S = fr.StorageType
SERVICE = "RBS_CTC_SERVICE_TYPE"
COMMENTS = "ALL_MODEL_INSTANCE_COMMENTS"
SHARED = [(sp.name, sp.guid) for sp in DICT.shared.parameters]
RACK_FAMILY = "SCADA_機櫃_PDU-01"


def requested_for(category, family):
    return normalize.requested_parameters(category, family, DICT)


class StorageNameTest(unittest.TestCase):
    def test_enum_members_are_compared_not_text(self):
        self.assertEqual([rio.storage_name(x) for x in (S.String, S.Integer, S.Double, S.ElementId)],
                         ["String", "Integer", "Double", "ElementId"])
        self.assertEqual(rio.storage_name(S.NoneType), "Other")
        self.assertEqual(rio.storage_name("3"), "Other")  # a str() of the enum is never accepted


class ReadParameterTest(unittest.TestCase):
    def read(self, instance_params, type_params=None, kind="bip", key=SERVICE):
        el = fr.Element(1, params=instance_params)
        typ = fr.ElementType(2, "電管", params=type_params) if type_params is not None else None
        return rio.read_parameter(el, typ, kind, key)

    def test_string_found(self):
        self.assertEqual(self.read({SERVICE: fr.Param("SCADA")}),
                         {"found": True, "on_type": False, "storage": "String", "value": "SCADA",
                          "yes_no": False, "read_only": False, "error": None})

    def test_empty_string_is_none_value(self):
        self.assertIsNone(self.read({SERVICE: fr.Param(None)})["value"])

    def test_read_only_and_integer(self):
        rec = self.read({SERVICE: fr.Param(7, S.Integer, read_only=True)})
        self.assertEqual((rec["storage"], rec["value"], rec["read_only"]), ("Integer", 7, True))

    def test_double_is_reported_with_no_value(self):
        rec = self.read({SERVICE: fr.Param(1.5, S.Double)})
        self.assertEqual((rec["found"], rec["storage"], rec["value"]), (True, "Double", None))

    def test_absent_on_instance_and_type(self):
        rec = self.read({}, type_params={})
        self.assertEqual((rec["found"], rec["on_type"]), (False, False))

    def test_absent_on_instance_but_on_type(self):
        rec = self.read({}, type_params={SERVICE: fr.Param("SCADA")})
        self.assertEqual((rec["found"], rec["on_type"], rec["value"]), (False, True, None))

    def test_no_type_element(self):
        self.assertEqual(self.read({})["on_type"], False)

    def test_shared_parameter_by_guid_only(self):
        name, guid = SHARED[0]
        rec = self.read({guid: fr.Param("PDU-01")}, kind="guid", key=guid)
        self.assertEqual(rec["value"], "PDU-01")
        self.assertFalse(self.read({name: fr.Param("x")}, kind="guid", key=guid)["found"])  # never by name

    def test_read_failure_is_recorded_not_raised(self):
        rec = self.read({SERVICE: fr.Param(error=RuntimeError("boom"))})
        self.assertEqual(rec["error"], "RuntimeError: boom")

    def test_unknown_kind_is_a_reader_bug(self):
        with self.assertRaises(ValueError):
            self.read({}, kind="name")


class ReadElementsTest(unittest.TestCase):
    def doc(self, **kw):
        conduit_type = fr.ElementType(100, "電管")
        rack_type = fr.ElementType(200, RACK_FAMILY)
        broken_type = fr.ElementType(300, None, family_error=RuntimeError("type gone"))
        instances = {
            "OST_Conduit": [fr.Element(1, 100, {SERVICE: fr.Param("SCADA")})],
            "OST_ElectricalEquipment": [
                fr.Element(2, 200, dict([(COMMENTS, fr.Param("SCADA"))] +
                                        [(g, fr.Param("X")) for _, g in SHARED])),
                fr.Element(3, 300, {COMMENTS: fr.Param("SCADA")}),
                fr.Element(4, None, {}),
            ],
        }
        types_ = {"OST_Conduit": [conduit_type], "OST_ElectricalEquipment": [rack_type, broken_type]}
        return fr.Doc(instances=instances, types_=types_, **kw)

    def test_reads_instances_only_with_raw_contract(self):
        doc = self.doc()
        raws, counts = rio.read_elements(doc, ["OST_Conduit", "OST_ElectricalEquipment", "OST_CableTray"],
                                         requested_for)
        self.assertEqual([r["element_id"] for r in raws], [1, 2, 3, 4])  # no type element (D1)
        self.assertEqual(counts, {"OST_Conduit": 1, "OST_ElectricalEquipment": 3, "OST_CableTray": 0})
        for r in raws:
            self.assertEqual(set(r), set(normalize.RAW_KEYS))
            for prm in r["parameters"].values():
                self.assertEqual(set(prm), set(normalize.PARAM_KEYS))
        self.assertEqual(raws[0]["family_name"], "電管")
        self.assertEqual(list(raws[0]["parameters"]), ["服務類型"])
        self.assertEqual(len(raws[1]["parameters"]), 1 + 16)  # rack: comments + 16 shared by GUID
        self.assertEqual(doc.forbidden_calls, [])

    def test_type_read_failure_is_an_element_error_only(self):
        raws, _ = rio.read_elements(self.doc(), ["OST_ElectricalEquipment"], requested_for)
        self.assertEqual(raws[1]["error"], "RuntimeError: type gone")
        self.assertEqual(raws[1]["parameters"], {})
        self.assertIsNone(raws[0]["error"])

    def test_no_type_means_no_family(self):
        raws, _ = rio.read_elements(self.doc(), ["OST_ElectricalEquipment"], requested_for)
        self.assertIsNone(raws[2]["family_name"])
        self.assertFalse(raws[2]["parameters"]["備註"]["found"])

    def test_raws_build_a_valid_snapshot(self):
        doc = self.doc()
        raws, _ = rio.read_elements(doc, [r.key for r in DICT.categories], requested_for)
        snap = normalize.build_snapshot(doc.PathName, raws, DICT)
        self.assertEqual(len(snap["elements"]), 4)

    def test_count_elements_counts_instances(self):
        self.assertEqual(rio.count_elements(self.doc(), ["OST_ElectricalEquipment"]),
                         {"OST_ElectricalEquipment": 3})

    def test_unknown_element_id_stops_the_run(self):
        class NoId(fr.Element):
            def __getattribute__(self, name):
                if name == "Id":
                    raise RuntimeError("no id")
                return object.__getattribute__(self, name)
        doc = fr.Doc(instances={"OST_Conduit": []})
        doc.instances["OST_Conduit"].append(NoId(1))
        with self.assertRaises(RuntimeError):
            rio.read_elements(doc, ["OST_Conduit"], requested_for)


class DocumentStateTest(unittest.TestCase):
    def test_current_document_and_is_modified(self):
        doc = fr.Doc(modified=(1,))
        module = load_revit_io(doc)
        self.assertIs(module.current_document(), doc)
        self.assertIs(module.is_modified(doc), True)

    def test_model_facts_not_workshared(self):
        doc = fr.Doc(links=[fr.Link("建築結構_1.rvt : 1 : 位置 <未共用>")])
        self.assertEqual(rio.model_facts(doc), {
            "title": "TEST-ESC-model", "is_workshared": False, "closed_worksets": [],
            "workset_error": "", "links": ["建築結構_1.rvt : 1 : 位置 <未共用>"], "link_error": ""})

    def test_model_facts_closed_worksets(self):
        doc = fr.Doc(workshared=True, worksets=[fr.Workset("B", False), fr.Workset("A"), fr.Workset("C", False)])
        facts = rio.model_facts(doc)
        self.assertEqual(facts["closed_worksets"], ["B", "C"])
        self.assertTrue(facts["is_workshared"])

    def test_model_facts_errors_are_reported(self):
        doc = fr.Doc(workshared=True, workset_error=RuntimeError("no table"))
        facts = rio.model_facts(doc)
        self.assertEqual(facts["workset_error"], "RuntimeError: no table")


if __name__ == "__main__":
    unittest.main()

"""revit_reader/revit_io.py: reader AST rules, Python 3.9 syntax, and behaviour with FAKE Revit
objects. Behaviour in real Revit is not covered here (manual step, docs/reader_design.md 7.2)."""
import ast
import importlib.util
import os
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from reader_rules import reader_forbidden_uses  # noqa: E402

SOURCE = os.path.join(ROOT, "revit_reader", "revit_io.py")


class FakeId:
    def __init__(self, value):
        self.Value = value
        self.IntegerValue = value

    def __eq__(self, other):
        return isinstance(other, FakeId) and other.Value == self.Value

    def __hash__(self):
        return hash(self.Value)


class FakeIdOldApi:
    """Revit before 2024: no Value, only IntegerValue."""
    def __init__(self, value):
        self.IntegerValue = value


class ElementId:
    InvalidElementId = FakeId(-1)


class BuiltInParameter:
    SCHEDULE_LEVEL_PARAM = "SCHEDULE_LEVEL_PARAM"


class ModelPathUtils:
    @staticmethod
    def ConvertModelPathToUserVisiblePath(model_path):
        if model_path == "broken":
            raise RuntimeError("bad model path")
        return model_path


def load_revit_io():
    """Import revit_io with fake clr / Autodesk modules; sys.modules is restored afterwards."""
    clr = types.ModuleType("clr")
    clr.AddReference = lambda name: None
    db = types.ModuleType("Autodesk.Revit.DB")
    db.BuiltInParameter, db.ElementId, db.ModelPathUtils = BuiltInParameter, ElementId, ModelPathUtils
    fakes = {"clr": clr, "Autodesk": types.ModuleType("Autodesk"),
             "Autodesk.Revit": types.ModuleType("Autodesk.Revit"), "Autodesk.Revit.DB": db}
    with mock.patch.dict(sys.modules, fakes):
        spec = importlib.util.spec_from_file_location("revit_io_under_test", SOURCE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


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
        self.assertEqual(names, {"id_int", "eid", "level_of", "document_paths"})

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


if __name__ == "__main__":
    unittest.main()

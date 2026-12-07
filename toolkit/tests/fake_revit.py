"""FAKE Revit API objects for the reader tests (no Revit needed).

They imitate only what revit_reader/revit_io.py uses. They are NOT evidence of how real Revit
behaves; the real behaviour is the manual acceptance in docs/reader_acceptance_R2.md.
"""
import importlib.util
import os
import sys
import types
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REVIT_IO = os.path.join(ROOT, "revit_reader", "revit_io.py")

# Calls that write, save, sync, open or close. Reaching one through a fake document is logged.
FORBIDDEN_CALLS = frozenset((
    "Save", "SaveAs", "SynchronizeWithCentral", "Close", "Delete", "Create", "Set",
    "SetValueString", "OpenDocumentFile", "Commit", "RollBack", "Start", "Regenerate",
))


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


class _NameEnum(type):
    """Enum class whose members are their own names (BuiltInCategory.OST_Conduit == "OST_Conduit")."""
    def __getattr__(cls, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return name


class BuiltInCategory(metaclass=_NameEnum):
    pass


class BuiltInParameter(metaclass=_NameEnum):
    pass


class StorageType:
    String = object()
    Integer = object()
    Double = object()
    ElementId = object()
    NoneType = object()  # stands for StorageType.None (a Python keyword)


class Guid:
    def __init__(self, text):
        self.text = str(text)

    def __eq__(self, other):
        return isinstance(other, Guid) and other.text == self.text

    def __hash__(self):
        return hash(self.text)


class ModelPathUtils:
    @staticmethod
    def ConvertModelPathToUserVisiblePath(model_path):
        if model_path == "broken":
            raise RuntimeError("bad model path")
        return model_path


class RevitLinkInstance:
    pass


class Param:
    """A parameter. storage is a StorageType member; raises `error` on any read when given."""
    def __init__(self, value="SCADA", storage=StorageType.String, read_only=False, error=None):
        self.value, self.storage, self.read_only, self.error = value, storage, read_only, error

    def _check(self):
        if self.error is not None:
            raise self.error

    @property
    def StorageType(self):
        self._check()
        return self.storage

    @property
    def IsReadOnly(self):
        self._check()
        return self.read_only

    def AsString(self):
        self._check()
        return self.value

    def AsInteger(self):
        self._check()
        return self.value

    def AsElementId(self):
        self._check()
        return self.value


def _param_key(arg):
    return arg.text if isinstance(arg, Guid) else arg


class Element:
    """An instance. params: {BuiltInParameter name or GUID text: Param}."""
    def __init__(self, eid, type_id=None, params=None, level_id="missing"):
        self.Id = FakeId(eid)
        self.type_id = FakeId(type_id) if type_id is not None else ElementId.InvalidElementId
        self.params = dict(params or {})
        if level_id != "missing":
            self.LevelId = level_id

    def GetTypeId(self):
        return self.type_id

    def get_Parameter(self, arg):
        return self.params.get(_param_key(arg))

    def __getattr__(self, name):
        if name in FORBIDDEN_CALLS:
            raise AssertionError("forbidden call reached on an element: " + name)
        raise AttributeError(name)


class ElementType(Element):
    def __init__(self, eid, family, params=None, family_error=None):
        super().__init__(eid, params=params)
        self.family, self.family_error = family, family_error

    @property
    def FamilyName(self):
        if self.family_error is not None:
            raise self.family_error
        return self.family


class Workset:
    def __init__(self, name, is_open=True):
        self.Name, self.IsOpen = name, is_open


class Doc:
    """A document.

    instances / types: {category key: [Element]}; the collector returns types too unless
    WhereElementIsNotElementType was called, so a reader that forgets it is caught.
    modified: a list of IsModified values handed out in turn (the last one repeats).
    on_collect: called with the category key each time a category is collected.
    """
    def __init__(self, path="C:\\test\\TEST-ESC-model.rvt", instances=None, types_=None,
                 modified=(False,), workshared=False, central="", worksets=(), workset_error=None,
                 links=(), title="TEST-ESC-model", on_collect=None):
        self.PathName = path
        self.Title = title
        self.IsWorkshared = workshared
        self.central = central
        self.instances = instances or {}
        self.types = types_ or {}
        self.modified = list(modified)
        self.worksets = list(worksets)
        self.workset_error = workset_error
        self.links = list(links)
        self.on_collect = on_collect
        self.forbidden_calls = []
        self.by_id = {}
        for group in list(self.instances.values()) + list(self.types.values()):
            for el in group:
                self.by_id[el.Id.Value] = el

    @property
    def IsModified(self):
        return self.modified.pop(0) if len(self.modified) > 1 else self.modified[0]

    def GetElement(self, element_id):
        value = self.by_id.get(element_id.Value)
        if isinstance(value, Exception):
            raise value
        return value

    def GetWorksharingCentralModelPath(self):
        return self.central

    def __getattr__(self, name):
        if name in FORBIDDEN_CALLS:
            def refused(*args, **kwargs):
                self.forbidden_calls.append(name)
                raise RuntimeError("forbidden call reached: " + name)
            return refused
        raise AttributeError(name)


class FilteredElementCollector:
    def __init__(self, doc):
        self.doc = doc
        self.category = None
        self.cls = None
        self.instances_only = False

    def OfCategory(self, bic):
        self.category = bic
        if self.doc.on_collect is not None:
            self.doc.on_collect(bic)
        return self

    def OfClass(self, cls):
        self.cls = cls
        return self

    def WhereElementIsNotElementType(self):
        self.instances_only = True
        return self

    def __iter__(self):
        if self.cls is RevitLinkInstance:
            return iter(self.doc.links)
        items = list(self.doc.instances.get(self.category, []))
        if not self.instances_only:
            items += self.doc.types.get(self.category, [])
        return iter(items)


class FilteredWorksetCollector:
    def __init__(self, doc):
        self.doc = doc

    def __iter__(self):
        if self.doc.workset_error is not None:
            raise self.doc.workset_error
        return iter(self.doc.worksets)


class Link:
    def __init__(self, name):
        self.Name = name


class _Instance:
    CurrentDBDocument = None


class DocumentManager:
    Instance = _Instance()


def fake_modules(document=None):
    """sys.modules entries for clr, Autodesk.Revit.DB, RevitServices.Persistence and System."""
    clr = types.ModuleType("clr")
    clr.AddReference = lambda name: None
    db = types.ModuleType("Autodesk.Revit.DB")
    for obj in (BuiltInCategory, BuiltInParameter, ElementId, FilteredElementCollector,
                FilteredWorksetCollector, ModelPathUtils, RevitLinkInstance, StorageType):
        setattr(db, obj.__name__, obj)
    manager = type("DocumentManager", (), {"Instance": type("Instance", (), {"CurrentDBDocument": document})()})
    persistence = types.ModuleType("RevitServices.Persistence")
    persistence.DocumentManager = manager
    system = types.ModuleType("System")
    system.Guid = Guid
    return {"clr": clr, "Autodesk": types.ModuleType("Autodesk"),
            "Autodesk.Revit": types.ModuleType("Autodesk.Revit"), "Autodesk.Revit.DB": db,
            "RevitServices": types.ModuleType("RevitServices"),
            "RevitServices.Persistence": persistence, "System": system}


def load_revit_io(document=None):
    """Import revit_io with the fake modules; sys.modules is restored afterwards."""
    with mock.patch.dict(sys.modules, fake_modules(document)):
        spec = importlib.util.spec_from_file_location("revit_io_under_test", REVIT_IO)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module

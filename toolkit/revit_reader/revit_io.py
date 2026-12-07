# -*- coding: utf-8 -*-
"""Read-only Revit helpers shared by the toolkit's Revit reader.

This is the only toolkit file that imports the Revit API (docs/reader_design.md section 6).
Every function here only reads: no transaction, no Set, no save, no opening or closing of
documents. tests/test_revit_io.py checks the source against tools/reader_rules.py.

Taken from the batch scripts (docs/M0_analysis.md section 5), with two changes:
  - the document is always passed in, never read from a global `doc`;
  - level_of tells "the element has no level" apart from "reading failed", because a
    read failure must become UNVERIFIED, not data (docs/unverified_policy.md).

Not here on purpose: open_target, version_ok and to_list. They open other files (batch
form B, reader_design.md section 9, stage R4) and OpenDocumentFile is forbidden for the
reader (reader_design.md section 4.1).

Stage R2 adds the reading itself (form A: the document open in Revit):
  current_document, is_modified, count_elements, read_elements, model_facts.
read_elements returns plain RAW records (the contract in revit_reader/normalize.py); it
does not import normalize (the reader rules allow no toolkit import here), so the caller
passes in the function that says which parameters to read.

Must stay compatible with Python 3.9 (Dynamo 3.3 CPython3).
"""
import clr

clr.AddReference('RevitAPI')
clr.AddReference('RevitServices')
from Autodesk.Revit.DB import (BuiltInCategory, BuiltInParameter, ElementId,  # noqa: E402
                               FilteredElementCollector, FilteredWorksetCollector, ModelPathUtils,
                               RevitLinkInstance, StorageType)
from RevitServices.Persistence import DocumentManager  # noqa: E402
from System import Guid  # noqa: E402


def id_int(element_id):
    """ElementId -> Python int. Tries Value (Revit 2024+), falls back to IntegerValue.

    Revit 2025 probe: both exist and agree (docs/reader_probe.md, 9/9 samples).
    """
    try:
        return int(element_id.Value)
    except AttributeError:
        return int(element_id.IntegerValue)


def eid(element):
    """Element -> its id as a Python int."""
    return id_int(element.Id)


def level_of(document, element):
    """Return (level, error) for an element of `document`.

    (Level, None)  the element's level
    (None, None)   the element really has no level (no LevelId and no schedule level)
    (None, text)   reading failed; text names the exception. Callers must report this
                   as UNVERIFIED, never as "no level".

    Lookup order as in the batch scripts: element.LevelId, then the
    SCHEDULE_LEVEL_PARAM parameter, then document.GetElement.
    """
    try:
        lid = getattr(element, "LevelId", None)
        if lid is None or lid == ElementId.InvalidElementId:
            p = element.get_Parameter(BuiltInParameter.SCHEDULE_LEVEL_PARAM)
            lid = p.AsElementId() if p is not None else None
        if lid is None or lid == ElementId.InvalidElementId:
            return None, None
        level = document.GetElement(lid)
    except Exception as ex:
        return None, "%s: %s" % (type(ex).__name__, ex)
    if level is None:
        return None, "level element %s not found in the document" % id_int(lid)
    return level, None


def document_paths(document):
    """Paths to show for the open document (reader_design.md section 5).

    Returns a dict:
      path           document.PathName ("" when the project was never saved)
      central        user-visible central model path ("" when not workshared)
      central_error  exception text when the central path could not be read, else ""

    Paths are returned as Revit gives them (not normalised): they are for display
    and for the snapshot's source_file, which needs the full path.
    """
    result = {"path": document.PathName or "", "central": "", "central_error": ""}
    if document.IsWorkshared:
        try:
            central = ModelPathUtils.ConvertModelPathToUserVisiblePath(
                document.GetWorksharingCentralModelPath())
            result["central"] = central or ""
        except Exception as ex:
            result["central_error"] = "%s: %s" % (type(ex).__name__, ex)
    return result


def _error_text(ex):
    return "%s: %s" % (type(ex).__name__, ex)


def current_document():
    """The document open in Revit (form A). None when Dynamo has no document."""
    return DocumentManager.Instance.CurrentDBDocument


def is_modified(document):
    """doc.IsModified as a Python bool (reader_design.md 4.1 item 4)."""
    return bool(document.IsModified)


def _instances(document, category_key):
    """Instances (never types, decision D1) of one dictionary category, as a list."""
    bic = getattr(BuiltInCategory, category_key)
    return list(FilteredElementCollector(document).OfCategory(bic).WhereElementIsNotElementType())


def count_elements(document, category_keys):
    """{category key: number of instances}; used before and after reading to prove nothing changed."""
    return dict((key, len(_instances(document, key))) for key in category_keys)


def storage_name(storage):
    """StorageType -> "String" / "Integer" / "Double" / "ElementId" / "Other".

    Compared with the enum members, never with str(): str(StorageType) gives a number in
    Dynamo CPython3 (docs/reader_probe.md E4d). StorageType.None is a keyword in Python and
    is reported as "Other", like any type the reader does not support.
    """
    for name, member in (("String", StorageType.String), ("Integer", StorageType.Integer),
                         ("Double", StorageType.Double), ("ElementId", StorageType.ElementId)):
        if storage == member:
            return name
    return "Other"


def _lookup(target, kind, key):
    """Decision #7/#14: built-in parameters by BuiltInParameter, shared parameters by GUID only."""
    if kind == "bip":
        return target.get_Parameter(getattr(BuiltInParameter, key))
    if kind == "guid":
        return target.get_Parameter(Guid(key))
    raise ValueError("unknown parameter lookup kind %r" % (kind,))  # checked by the caller first


def read_parameter(element, type_element, kind, key):
    """One PARAM record (normalize.PARAM_KEYS). Never raises for model data: errors go to "error".

    yes_no is always False: every dictionary parameter is TEXT (config/parameter_dictionary.json),
    and the Yes/No test needs SpecTypeId, which is not on the reader allowlist. An Integer value
    is therefore reported as its number.
    """
    if kind not in ("bip", "guid"):
        raise ValueError("unknown parameter lookup kind %r" % (kind,))  # a reader bug, not model data
    record = {"found": False, "on_type": False, "storage": "None", "value": None,
              "yes_no": False, "read_only": False, "error": None}
    try:
        parameter = _lookup(element, kind, key)
        if parameter is None:
            if type_element is not None:
                record["on_type"] = _lookup(type_element, kind, key) is not None
            return record
        record["found"] = True
        storage = storage_name(parameter.StorageType)
        record["storage"] = storage
        record["read_only"] = bool(parameter.IsReadOnly)
        if storage == "String":
            value = parameter.AsString()
            record["value"] = None if value is None else str(value)
        elif storage == "Integer":
            record["value"] = int(parameter.AsInteger())
    except Exception as ex:
        record["error"] = _error_text(ex)
    return record


def read_element(document, element, category_key, requested_for):
    """One RAW record (normalize.RAW_KEYS) for one instance.

    requested_for(category_key, family_name) -> [(name, "bip"|"guid", key), ...]
    (normalize.requested_parameters bound to the dictionary).
    The element id must be readable; without it the snapshot cannot name the element, so that
    failure is raised and stops the whole run (reader_design.md 7.1: batch-level error).
    """
    record = {"element_id": eid(element), "category": category_key, "family_name": None,
              "error": None, "parameters": {}}
    try:
        type_element = document.GetElement(element.GetTypeId())
        family = type_element.FamilyName if type_element is not None else None
    except Exception as ex:
        record["error"] = _error_text(ex)
        return record
    record["family_name"] = None if family is None else str(family)
    for name, kind, key in requested_for(category_key, record["family_name"]):
        record["parameters"][name] = read_parameter(element, type_element, kind, key)
    return record


def read_elements(document, category_keys, requested_for):
    """Read every instance of the given dictionary categories.

    Returns (raws, counts): RAW records in collector order, and {category key: instances read}.
    Only the categories asked for are collected (decision #8).
    """
    raws = []
    counts = {}
    for key in category_keys:
        elements = _instances(document, key)
        counts[key] = len(elements)
        for element in elements:
            raws.append(read_element(document, element, key, requested_for))
    return raws, counts


def model_facts(document):
    """Model-level facts shown in the Watch only, never written to CSV or JSON (D2, decisions #3, #4).

    title, is_workshared, closed_worksets (names of worksets that are not open), workset_error,
    links (names of RevitLinkInstance elements; their content is NOT read), link_error.
    """
    facts = {"title": "", "is_workshared": False, "closed_worksets": [], "workset_error": "",
             "links": [], "link_error": ""}
    try:
        facts["title"] = document.Title or ""
    except Exception as ex:
        facts["title"] = "(not readable: %s)" % _error_text(ex)
    facts["is_workshared"] = bool(document.IsWorkshared)
    if facts["is_workshared"]:
        try:
            facts["closed_worksets"] = sorted(str(w.Name) for w in FilteredWorksetCollector(document)
                                              if not w.IsOpen)
        except Exception as ex:
            facts["workset_error"] = _error_text(ex)
    try:
        facts["links"] = sorted(str(link.Name) for link in
                                FilteredElementCollector(document).OfClass(RevitLinkInstance))
    except Exception as ex:
        facts["link_error"] = _error_text(ex)
    return facts

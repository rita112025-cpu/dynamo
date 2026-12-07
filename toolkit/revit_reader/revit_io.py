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

Must stay compatible with Python 3.9 (Dynamo 3.3 CPython3).
"""
import clr

clr.AddReference('RevitAPI')
from Autodesk.Revit.DB import BuiltInParameter, ElementId, ModelPathUtils  # noqa: E402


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

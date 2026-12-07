# -*- coding: utf-8 -*-
"""Turn what the Revit reader read into Snapshot v2 elements (docs/reader_design.md, stage R1).

Pure Python: no Revit import, testable outside Revit. revit_io (stage R2) reads the model and
hands over one plain RAW record per element; this module applies the reader rules and returns
elements that pass mep_toolkit.snapshot.validate_elements.

Decisions applied (reader_design.md section 8.2, decided 2026-12-07 as recommended):
  #7, #14  built-in parameters by BuiltInParameter only, shared parameters by GUID only.
           Names are never used to look a parameter up (Revit 2025 zh-TW names the service
           type "服務類型:", and shared names are not unique across the two rack groups).
  #9, D3   a dictionary parameter stored as Double, ElementId or any other unsupported type
           makes the element unreadable (read_error), never MISSING.
  #10, D6  instance parameters only. A parameter that exists only on the type makes the
           element unreadable (read_error), never MISSING, and the type value is not used.
  #8       only dictionary categories are read; any other category is a reader bug.
  11.3     a rack on which NONE of the dictionary's shared-parameter GUIDs is found cannot be
           assigned to the dictionary's parameter group (it may be an Excel-version rack, which
           the dictionary does not cover yet): it is unreadable (UNVERIFIED), not 16 x MISSING.

RAW record (one per element, built by revit_io in R2):
  {
    "element_id": int,
    "category": "OST_...",           the dictionary key the element was collected under
    "family_name": str or None,       "" is treated as None
    "error": None or str,             exception text when the element itself could not be read
    "parameters": {name: PARAM, ...}  one entry for every name in requested_parameters()
  }
PARAM (one per requested parameter):
  {
    "found": bool,        found on the INSTANCE
    "on_type": bool,      only meaningful when found is False: the type has it
    "storage": str,       "String", "Integer", "Double", "ElementId", "None", ...
    "value": str, int or None,
    "yes_no": bool,       Integer parameter of Yes/No type -> 是 / 否
    "read_only": bool,
    "error": None or str  exception text when reading this parameter failed
  }

Must stay compatible with Python 3.9 (Dynamo 3.3 CPython3).
"""
from typing import Any, Dict, List, Optional, Tuple

from mep_toolkit.snapshot import SCHEMA_VERSION, validate_elements

# Dictionary parameter name -> BuiltInParameter that holds it (decision #14: the only source).
BUILTIN_PARAMETERS = {
    "服務類型": "RBS_CTC_SERVICE_TYPE",
    "備註": "ALL_MODEL_INSTANCE_COMMENTS",
}

SUPPORTED_STORAGE = ("String", "Integer")

RAW_KEYS = ("element_id", "category", "family_name", "error", "parameters")
PARAM_KEYS = ("found", "on_type", "storage", "value", "yes_no", "read_only", "error")


class NormalizeError(ValueError):
    """The reader handed over data that breaks the RAW contract (a reader bug, not model data)."""


def is_rack(category: str, family_name: Optional[str], dictionary) -> bool:
    """Same rule as mep_toolkit.completeness: rack category and family name contains the marker."""
    rack = dictionary.rack
    return (category == rack.category and isinstance(family_name, str)
            and rack.family_name_contains in family_name)


def requested_parameters(category: str, family_name: Optional[str], dictionary) -> List[Tuple[str, str, str]]:
    """Parameters the reader must read for one element: [(name, "bip"|"guid", key), ...].

    Category rule parameters are read by BuiltInParameter; for a rack, the dictionary's shared
    parameters are read by GUID. Raises NormalizeError for a non-dictionary category or a
    category parameter that has no BuiltInParameter mapping (a configuration error).
    """
    rule = _category_rule(category, dictionary)
    out: List[Tuple[str, str, str]] = []
    for prm in rule.required:
        bip = BUILTIN_PARAMETERS.get(prm.parameter)
        if bip is None:
            raise NormalizeError("dictionary parameter %r of %s has no BuiltInParameter mapping"
                                 % (prm.parameter, category))
        out.append((prm.parameter, "bip", bip))
    if is_rack(category, family_name, dictionary):
        for sp in dictionary.shared.parameters:
            out.append((sp.name, "guid", sp.guid))
    names = [n for n, _, _ in out]
    if len(set(names)) != len(names):
        raise NormalizeError("parameter requested twice for %s: %s" % (category, names))
    return out


def _category_rule(category: str, dictionary):
    for rule in dictionary.categories:
        if rule.key == category:
            return rule
    raise NormalizeError("category %r is not in the dictionary; the reader reads dictionary "
                         "categories only (decision #8)" % category)


def _check_keys(obj: Any, keys: Tuple[str, ...], what: str) -> None:
    if not isinstance(obj, dict):
        raise NormalizeError("%s must be a dict" % what)
    if set(obj) != set(keys):
        raise NormalizeError("%s keys must be %s, got %s" % (what, sorted(keys), sorted(obj)))


def _text_value(name: str, prm: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """(text, None) for a supported value, or (None, problem) for an unsupported type."""
    storage = prm["storage"]
    value = prm["value"]
    if storage == "String":
        if value is not None and not isinstance(value, str):
            raise NormalizeError("parameter %r: String value must be str or None" % name)
        return (value or ""), None
    if storage == "Integer":
        if value is None:
            return "", None
        if isinstance(value, bool) or not isinstance(value, int):
            raise NormalizeError("parameter %r: Integer value must be int or None" % name)
        if prm["yes_no"]:
            return ("是" if value else "否"), None
        return str(value), None
    return None, "型別不支援：%s (%s)" % (name, storage)


def normalize_element(raw: Any, dictionary) -> Dict[str, Any]:
    """One RAW record -> one Snapshot v2 element (before validate_elements)."""
    _check_keys(raw, RAW_KEYS, "raw element")
    eid = raw["element_id"]
    category = raw["category"]
    family = raw["family_name"] or None
    if family is not None and not isinstance(family, str):
        raise NormalizeError("element %r: family_name must be str or None" % eid)
    element = {"element_id": eid, "category": category, "family_name": family,
               "parameters": {}, "read_only_parameters": [], "read_error": None}
    requested = requested_parameters(category, family, dictionary)

    if raw["error"]:
        element["read_error"] = "讀取元件失敗：%s" % raw["error"]
        return element

    got = raw["parameters"]
    if not isinstance(got, dict) or set(got) != {n for n, _, _ in requested}:
        raise NormalizeError("element %r: parameters must be exactly the requested names %s"
                             % (eid, [n for n, _, _ in requested]))

    problems: List[str] = []
    params: Dict[str, str] = {}
    read_only: List[str] = []
    for name, _, _ in requested:
        prm = got[name]
        _check_keys(prm, PARAM_KEYS, "element %r parameter %r" % (eid, name))
        if prm["error"]:
            problems.append("讀取參數失敗：%s：%s" % (name, prm["error"]))
            continue
        if not prm["found"]:
            if prm["on_type"]:
                problems.append("參數僅存在於類型（本版只讀實例參數）：%s" % name)
            continue  # absent on instance and type: MISSING (left out of parameters)
        text, problem = _text_value(name, prm)
        if problem:
            problems.append(problem)
            continue
        params[name] = text
        if prm["read_only"]:
            read_only.append(name)

    if is_rack(category, family, dictionary):
        shared = [sp.name for sp in dictionary.shared.parameters]
        if not any(got[n]["found"] or got[n]["on_type"] or got[n]["error"] for n in shared):
            problems.append(
                "字典的 %d 個共用參數 GUID（群組 %s）在此機櫃上都找不到，無法判定參數組；"
                "可能是字典未涵蓋的機櫃族群（例如 Excel 版，見 reader_design.md 11.3）"
                % (len(shared), dictionary.shared.group))

    if problems:
        element["read_error"] = "；".join(problems)
    else:
        element["parameters"] = params
        element["read_only_parameters"] = read_only
    return element


def build_snapshot(source_file: Any, raws: Any, dictionary) -> Dict[str, Any]:
    """RAW records -> a validated Snapshot v2 document (dict ready for json.dump).

    source_file must be the saved document's full path (reader_design.md section 5); an empty
    path means the project was never saved, and is refused.
    """
    if not isinstance(source_file, str) or not source_file.strip():
        raise NormalizeError("the document has no path: save the project first, then run the "
                             "reader again (reader_design.md section 5)")
    if not isinstance(raws, list):
        raise NormalizeError("raws must be a list")
    elements = validate_elements([normalize_element(r, dictionary) for r in raws])
    for e in elements:
        if e["read_error"] is None:
            del e["read_error"]
    return {"schema_version": SCHEMA_VERSION, "source_file": source_file, "elements": elements}

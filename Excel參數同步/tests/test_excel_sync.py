# -*- coding: utf-8 -*-
"""Import rules of ExcelRevitSync.py, run without Revit on fake parameters."""
import json
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from types import SimpleNamespace
from xml.sax.saxutils import escape

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "ExcelRevitSync.py").read_text(encoding="utf-8")


class Param:
    IsReadOnly = False
    HasValue = True

    def __init__(self, value, storage="String"):
        self.value = value
        self.StorageType = storage

    def AsString(self):
        return self.value

    def AsInteger(self):
        return self.value


@pytest.fixture
def sync(tmp_path):
    """run_import() against a sheet with one text and one integer column."""
    ns = {"re": re, "os": os, "zipfile": zipfile, "ET": ET, "escape": escape,
          "StorageType": SimpleNamespace(String="String", Integer="Integer", Double="Double"),
          "FIXED": ["UniqueId"], "PARAM_NAMES": [], "RUN": True, "SHEET_NAME": "Revit",
          "XLSX_PATH": str(tmp_path / "sync.xlsx")}
    exec(SOURCE[SOURCE.index("# ---- xlsx reader"):SOURCE.index("def eid(el)")], ns)
    exec(SOURCE[SOURCE.index("def param_text("):SOURCE.index("def apply_value(")], ns)
    exec(SOURCE[SOURCE.index("def run_import("):SOURCE.index("if not XLSX_PATH:")], ns)
    ns["is_yesno"] = lambda _p: False
    ns["eid"] = lambda _el: 1
    manager = SimpleNamespace(EnsureInTransaction=lambda _doc: None, TransactionTaskDone=lambda: None)
    ns["TransactionManager"] = SimpleNamespace(Instance=manager)

    def run(model, sheet):
        """model / sheet: (text, integer). Returns (model after import, report)."""
        params = {"備註": Param(model[0]), "數量": Param(model[1], "Integer")}

        def apply_value(p, new):
            p.value = new
            return True

        ns["apply_value"] = apply_value
        ns["doc"] = SimpleNamespace(GetElement=lambda _uid: SimpleNamespace(LookupParameter=params.get))
        ns["write_xlsx"](ns["XLSX_PATH"], [["UniqueId", "備註", "數量"], ["u1"] + list(sheet)], 1)
        report = "\n".join(ns["run_import"]())
        return (params["備註"].value, params["數量"].value), report

    return run


@pytest.mark.parametrize("text", ["SCADA", "SCADA ", " SCADA", "a\nb", "a\r\nb", "a\r\nb\r\n", "a\x0bb"])
def test_unedited_text_is_left_alone(sync, text):
    after, report = sync((text, 1), (text, "1"))
    assert after == (text, 1)
    assert "已寫入 0, 相同 2" in report


@pytest.mark.parametrize("before, cell, after", [
    ("SCADA ", "SCADA", "SCADA"),      # trailing space removed on purpose
    ("old", "new ", "new"),            # typed values are still trimmed
    ("a\r\nb", "a\nc", "a\r\nc"),      # Revit line endings are kept
])
def test_edited_text_is_written(sync, before, cell, after):
    assert sync((before, 1), (cell, "1"))[0] == (after, 1)


@pytest.mark.parametrize("cell", ["nan", "inf", "-inf", "1e999", "abc", "1.5"])
def test_bad_integer_is_counted_and_other_cells_are_imported(sync, cell):
    after, report = sync(("old", 1), ("new", cell))
    assert after == ("new", 1)
    assert "已寫入 1" in report and "值無法解析 1" in report


def test_embedded_python_matches_source():
    graph = json.loads((ROOT / "ExcelRevitSync.dyn").read_text(encoding="utf-8-sig"))
    scripts = [node["Code"] for node in graph["Nodes"]
               if node["ConcreteType"].startswith("PythonNodeModels")]
    assert scripts == [SOURCE]

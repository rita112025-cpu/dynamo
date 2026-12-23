# -*- coding: utf-8 -*-
"""mode "compose" of BatchParamTools.py, run without Revit on fake elements."""
import re
from pathlib import Path
from types import SimpleNamespace

SOURCE = (Path(__file__).resolve().parents[1] / "BatchParamTools.py").read_text(encoding="utf-8")


def section(start: str, end: str) -> str:
    return SOURCE[SOURCE.index(start):SOURCE.index(end)]


class Element:
    def __init__(self, number: int, code: str = "", level: str = "B1") -> None:
        self.number = number
        self.level = level
        self.param = SimpleNamespace(IsReadOnly=False, StorageType="String", AsString=lambda: code)

    def LookupParameter(self, _name: str) -> SimpleNamespace:
        return self.param


def compose(groups, overwrite=False):
    """Returns (report lines, {element number: new code})."""
    ns = {
        "re": re,
        "StorageType": SimpleNamespace(String="String"),
        "collect_groups": lambda _doc: groups,
        "level_of": lambda _doc, el: SimpleNamespace(Name=el.level),
        "sort_key": lambda _doc, el: (el.number,),
    }
    exec(section("# ---- pure helpers", "# ---- end pure helpers"), ns)
    exec(section("def plan_compose(", "# ---- mode: space"), ns)
    lines, plan = ns["plan_compose"](None, "設備編號", "{樓層}-{#:3}", overwrite)
    return lines, {el.number: new for el, _p, new in plan}


def test_categories_share_one_serial_count():
    _, codes = compose([("電管", [Element(1), Element(3)]), ("電纜架", [Element(2), Element(4)])])
    assert codes == {1: "B1-001", 2: "B1-002", 3: "B1-003", 4: "B1-004"}


def test_numbering_continues_after_code_of_another_category():
    lines, codes = compose([("電管", [Element(1, "B1-007")]), ("電纜架", [Element(2)])])
    assert codes == {2: "B1-008"}
    assert "填入 0, 已是目標值 0, 保留既有值 1" in lines[0]
    assert "填入 1, 已是目標值 0, 保留既有值 0" in lines[1]


def test_different_text_restarts_from_one():
    _, codes = compose([("電管", [Element(1)]), ("電纜架", [Element(2, level="B2")])])
    assert codes == {1: "B1-001", 2: "B2-001"}


def test_overwrite_renumbers_all_categories_together():
    _, codes = compose([("電管", [Element(1, "B1-001")]), ("電纜架", [Element(2, "B1-001")])], overwrite=True)
    assert codes == {2: "B1-002"}


def test_category_listed_twice_is_collected_once():
    class Collector:
        def __init__(self, _doc):
            pass

        def OfCategory(self, _bic):
            return self

        def WhereElementIsNotElementType(self):
            return ["element"]

    ns = {"CAT_NAMES": ["OST_Conduit", "Conduit"], "DEFAULT_CATEGORIES": [],
          "BuiltInCategory": SimpleNamespace(OST_Conduit=1), "FilteredElementCollector": Collector,
          "cat_label": lambda _doc, _bic, name: name}
    exec(section("def collect_groups(", "def ids_text("), ns)
    assert ns["collect_groups"](None) == [("OST_Conduit", ["element"])]

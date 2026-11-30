# -*- coding: utf-8 -*-
"""Every .dyn that embeds a Python script must match the .py it was made from.

A Dynamo .dyn carries a full copy of its script, so the copy silently goes stale
when only the .py is edited. This test compares them for every .dyn in the repo.

Rules:
- By default a .dyn is checked against the .py with the same name beside it.
- PAIRS lists the .dyn files whose source has another name or location.
- VARIANTS lists .dyn files that are a copy of another script with a few
  configuration lines changed; only the named lines may differ.
- COVERED_ELSEWHERE lists .dyn files that another test already checks.
- A .dyn that is in none of these and has no same-name .py fails the test, so a
  new .dyn cannot skip the check by accident.
"""
import io
import json
import os
import re
import unittest
from typing import Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = {".git", ".claude", "node_modules", "__pycache__", "out"}

PAIRS: Dict[str, str] = {
    "SCADA機櫃/Excel_機櫃族群/SCADA_Racks_Excel.dyn": "SCADA機櫃/Excel_機櫃族群/excel_rack_runtime.py",
}
# dyn -> (source .py, regex of the only lines that may differ)
VARIANTS: Dict[str, Tuple[str, str]] = {
    "有效機櫃族群_Rev006_19台/_開門線腳本/03_RJ45加開門線.dyn":
        ("有效機櫃族群_Rev006_19台/_開門線腳本/02_批次加開門線.py", r"^ONLY = .*$"),
}
COVERED_ELSEWHERE = {
    "SCADA機櫃/SCADA_Racks_SoW_V6.dyn": "SCADA機櫃/tests/test_rack_families.py::DynamoSyncTest",
}


def find_dyn_files(root: str = ROOT) -> List[str]:
    found = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            if name.lower().endswith(".dyn"):
                found.append(os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/"))
    return found


def read_lf(path: str) -> str:
    with io.open(path, encoding="utf-8", newline="") as f:
        return f.read().replace("\r\n", "\n")


def embedded_scripts(dyn_path: str) -> List[str]:
    """Code of every Python node in the .dyn, with LF line endings."""
    with io.open(dyn_path, encoding="utf-8-sig") as f:
        graph = json.load(f)
    return [str(n["Code"]).replace("\r\n", "\n") for n in graph.get("Nodes", [])
            if str(n.get("ConcreteType", "")).startswith("PythonNodeModels") and "Code" in n]


def mask_lines(text: str, pattern: str) -> str:
    return re.sub(pattern, "<variant line>", text, flags=re.M)


def source_for(dyn: str) -> Optional[str]:
    """Relative path of the .py the .dyn is checked against, or None when not applicable."""
    if dyn in PAIRS:
        return PAIRS[dyn]
    if dyn in VARIANTS:
        return VARIANTS[dyn][0]
    same_name = dyn[:-4] + ".py"
    return same_name if os.path.exists(os.path.join(ROOT, same_name)) else None


class DynConsistencyTest(unittest.TestCase):
    def test_every_dyn_is_checked_or_explicitly_covered(self):
        unchecked = [d for d in find_dyn_files()
                     if d not in COVERED_ELSEWHERE and source_for(d) is None
                     and embedded_scripts(os.path.join(ROOT, d))]
        self.assertEqual(unchecked, [], "add these .dyn files to PAIRS, VARIANTS or COVERED_ELSEWHERE")

    def test_listed_files_exist(self):
        listed = list(PAIRS) + list(PAIRS.values()) + list(VARIANTS) + [v[0] for v in VARIANTS.values()]
        listed += list(COVERED_ELSEWHERE)
        missing = [p for p in listed if not os.path.exists(os.path.join(ROOT, p))]
        self.assertEqual(missing, [])

    def test_embedded_script_matches_source(self):
        for dyn in find_dyn_files():
            source = source_for(dyn)
            if dyn in COVERED_ELSEWHERE or source is None:
                continue
            with self.subTest(dyn=dyn):
                scripts = embedded_scripts(os.path.join(ROOT, dyn))
                self.assertEqual(len(scripts), 1, "expected exactly one Python node")
                expected = read_lf(os.path.join(ROOT, source))
                actual = scripts[0]
                if dyn in VARIANTS:
                    pattern = VARIANTS[dyn][1]
                    expected, actual = mask_lines(expected, pattern), mask_lines(actual, pattern)
                self.assertEqual(
                    actual, expected,
                    "%s is out of sync with %s; regenerate the .dyn from the .py" % (dyn, source))


class HelperTest(unittest.TestCase):
    def test_mask_lines_hides_only_matching_lines(self):
        text = "a = 1\nONLY = ['x']  # note\nb = 2\n"
        self.assertEqual(mask_lines(text, r"^ONLY = .*$"), "a = 1\n<variant line>\nb = 2\n")

    def test_a_changed_non_variant_line_is_detected(self):
        a, b = "ONLY = []\nx = 1\n", "ONLY = ['f']\nx = 2\n"
        self.assertNotEqual(mask_lines(a, r"^ONLY = .*$"), mask_lines(b, r"^ONLY = .*$"))


if __name__ == "__main__":
    unittest.main()

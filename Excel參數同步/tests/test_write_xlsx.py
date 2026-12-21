# -*- coding: utf-8 -*-
"""write_xlsx / read_xlsx without Revit: only the standard-library xlsx section is loaded."""
import ast
import io
import os
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from types import SimpleNamespace
from unittest import mock
from xml.sax.saxutils import escape

SOURCE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ExcelRevitSync.py")
BEGIN, END = "# ---- xlsx reader / writer", "# ---- end xlsx ----"


def load_xlsx_section() -> SimpleNamespace:
    with io.open(SOURCE_PATH, encoding="utf-8") as f:
        source = f.read()
    lines = source.split("\n")
    first = next(i for i, l in enumerate(lines) if l.startswith(BEGIN)) + 1
    last = next(i for i, l in enumerate(lines) if l.startswith(END)) + 1
    tree = ast.parse(source)
    tree.body = [n for n in tree.body
                 if first <= n.lineno <= last
                 or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "SHEET_NAME" for t in n.targets))]
    namespace = {"os": os, "re": re, "zipfile": zipfile, "ET": ET, "escape": escape}
    exec(compile(tree, "ExcelRevitSync.py", "exec"), namespace)
    return SimpleNamespace(**namespace)


X = load_xlsx_section()
# Blank cells are not written, so trailing blanks would not round-trip; keep every row full.
ROWS = [["UniqueId", "名稱"], ["abc", "機櫃 A"], ["def", "1.5"]]


class WriteXlsxTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.folder.name, "out.xlsx")

    def tearDown(self):
        self.folder.cleanup()

    def test_round_trip_and_no_temp_file_left(self):
        X.write_xlsx(self.path, ROWS, 1)
        self.assertEqual(X.read_xlsx(self.path), ROWS)
        self.assertEqual(os.listdir(self.folder.name), ["out.xlsx"])

    def test_failed_write_keeps_existing_file_and_removes_temp(self):
        X.write_xlsx(self.path, ROWS, 1)
        with open(self.path, "rb") as f:
            before = f.read()
        with mock.patch.object(zipfile.ZipFile, "writestr", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                X.write_xlsx(self.path, [["x"], ["y"]], 1)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(os.listdir(self.folder.name), ["out.xlsx"])

    def test_failed_replace_keeps_existing_file_and_removes_temp(self):
        X.write_xlsx(self.path, ROWS, 1)
        with mock.patch.object(os, "replace", side_effect=PermissionError("file is open in Excel")):
            with self.assertRaises(PermissionError):
                X.write_xlsx(self.path, [["x"], ["y"]], 1)
        self.assertEqual(X.read_xlsx(self.path), ROWS)
        self.assertEqual(os.listdir(self.folder.name), ["out.xlsx"])


if __name__ == "__main__":
    unittest.main()

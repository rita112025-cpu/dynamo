"""write_json_atomically keeps the previous room cache when a write fails."""

import ast
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "scada_racks.py").read_text(encoding="utf-8")


def load_writer():
    tree = ast.parse(SOURCE)
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "write_json_atomically"]
    namespace = {"json": json, "os": os}
    exec(compile(tree, "scada_racks.py", "exec"), namespace)
    return namespace["write_json_atomically"]


write_json_atomically = load_writer()


class WriteJsonAtomicallyTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.folder.name, "建築模型房間快取.json")

    def tearDown(self):
        self.folder.cleanup()

    def read(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_writes_utf8_json_without_temp_file(self):
        write_json_atomically(self.path, {"模型": {"rooms": [{"name": "SCADA室"}]}})
        self.assertEqual(self.read(), {"模型": {"rooms": [{"name": "SCADA室"}]}})
        self.assertEqual(os.listdir(self.folder.name), ["建築模型房間快取.json"])

    def test_unserialisable_data_keeps_previous_cache(self):
        write_json_atomically(self.path, {"old": 1})
        with self.assertRaises(TypeError):
            write_json_atomically(self.path, {"new": object()})
        self.assertEqual(self.read(), {"old": 1})
        self.assertEqual(os.listdir(self.folder.name), ["建築模型房間快取.json"])

    def test_failed_replace_keeps_previous_cache(self):
        write_json_atomically(self.path, {"old": 1})
        with mock.patch.object(os, "replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                write_json_atomically(self.path, {"new": 2})
        self.assertEqual(self.read(), {"old": 1})
        self.assertEqual(os.listdir(self.folder.name), ["建築模型房間快取.json"])


if __name__ == "__main__":
    unittest.main()

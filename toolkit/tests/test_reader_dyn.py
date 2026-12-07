"""Reader .dyn (stage R2): build rules, determinism, and full node runs with FAKE Revit objects.

The node program is run exactly as embedded in the .dyn (exec of the rendered program with IN set),
against fake Revit modules from tests/fake_revit.py. Real Revit behaviour is the manual acceptance
in docs/reader_acceptance_R2.md and is NOT covered here.
"""
import csv
import datetime as dt
import glob
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import fake_revit as fr  # noqa: E402
import make_dyn  # noqa: E402
import make_reader_dyn  # noqa: E402
from mep_toolkit.dictionary import load_dictionary  # noqa: E402
from mep_toolkit.snapshot import load_snapshot  # noqa: E402

DICT = load_dictionary(os.path.join(ROOT, "config", "parameter_dictionary.json"))
SHARED = [sp.guid for sp in DICT.shared.parameters]
SERVICE = "RBS_CTC_SERVICE_TYPE"
COMMENTS = "ALL_MODEL_INSTANCE_COMMENTS"
COMPLETENESS_DYN_SHA256 = "b6143d78084f041f6cc34c811fe72cf451215f1ac17f904a1c18aff4bb82e4a5"
TEXT, PROGRAM, CORE, DICT_HASH = make_reader_dyn.build_text()


class FixedDatetime(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 7, 10, 0, 0)  # naive: astimezone() keeps 10:00 local


def sample_doc(**kw):
    """2 conduits (SCADA, empty), 1 cable tray, a complete rack, equipment without comments,
    equipment whose comment exists only on the type, one element whose type cannot be read."""
    t_conduit = fr.ElementType(100, "不含配件的電管")
    t_tray = fr.ElementType(101, "含配件的電纜架")
    t_rack = fr.ElementType(102, "SCADA_機櫃_TEST01")
    t_panel = fr.ElementType(103, "配電盤", params={COMMENTS: fr.Param("SCADA")})
    t_broken = fr.ElementType(104, None, family_error=RuntimeError("type gone"))
    rack_params = dict([(COMMENTS, fr.Param("SCADA"))] + [(g, fr.Param("X")) for g in SHARED])
    instances = {
        "OST_Conduit": [fr.Element(1, 100, {SERVICE: fr.Param("SCADA")}),
                        fr.Element(2, 100, {SERVICE: fr.Param(None)})],
        "OST_CableTray": [fr.Element(3, 101, {SERVICE: fr.Param("SCADA")})],
        "OST_ElectricalEquipment": [fr.Element(4, 102, rack_params),
                                    fr.Element(5, 103, {}),
                                    fr.Element(6, 104, {})],
    }
    types_ = {"OST_Conduit": [t_conduit], "OST_CableTray": [t_tray],
              "OST_ElectricalEquipment": [t_rack, t_panel, t_broken]}
    return fr.Doc(instances=instances, types_=types_, **kw)


def run_node(out_dir, document, fixed_time=True):
    """Run the embedded node program once. Returns OUT; raises what the node raises."""
    namespace = {"IN": [out_dir], "__name__": "__dynamo_node__"}
    patches = [mock.patch.dict(sys.modules, fr.fake_modules(document))]
    if fixed_time:
        patches.append(mock.patch("datetime.datetime", FixedDatetime))
    for p in patches:
        p.start()
    try:
        exec(compile(PROGRAM, "<reader node>", "exec"), namespace)
    finally:
        for p in reversed(patches):
            p.stop()
    return namespace["OUT"]


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_two_builds_are_byte_identical(self):
        a = make_reader_dyn.write_dyn(os.path.join(self.dir, "a"), stamp="19700101-000000")
        b = make_reader_dyn.write_dyn(os.path.join(self.dir, "b"), stamp="19700101-000000")
        with open(a, "rb") as fa, open(b, "rb") as fb:
            self.assertEqual(fa.read(), fb.read())
        self.assertTrue(os.path.basename(a).startswith("完整度檢查_讀取_"))

    def test_refuses_overwrite_protected_folder_and_relative_path(self):
        make_reader_dyn.write_dyn(self.dir, stamp="19700101-000001")
        with self.assertRaisesRegex(make_reader_dyn.BuildError, "refusing to overwrite"):
            make_reader_dyn.write_dyn(self.dir, stamp="19700101-000001")
        parent = os.path.dirname(ROOT)
        with self.assertRaisesRegex(make_reader_dyn.BuildError, "existing tool folder"):
            make_reader_dyn.write_dyn(os.path.join(parent, "批次工作集"), stamp="19700101-000002")
        with self.assertRaisesRegex(make_reader_dyn.BuildError, "absolute"):
            make_reader_dyn.write_dyn("out", stamp="19700101-000003")

    def test_one_empty_input_cpython3_and_all_modules_embedded(self):
        data = json.loads(TEXT)
        strings = [n for n in data["Nodes"] if n.get("NodeType") == "StringInputNode"]
        self.assertEqual([n["InputValue"] for n in strings], [""])
        py = next(n for n in data["Nodes"] if n.get("NodeType") == "PythonScriptNode")
        self.assertEqual(py["Engine"], "CPython3")
        self.assertEqual(py["Code"], PROGRAM)
        names = [n for n, _ in make_reader_dyn.load_all_modules()]
        self.assertEqual(names[-3:], ["revit_reader", "revit_reader.normalize", "revit_reader.revit_io"])
        self.assertEqual(names[:len(make_dyn.MODULE_ORDER)], list(make_dyn.MODULE_ORDER))

    def test_completeness_check_dyn_is_unchanged(self):
        text, _, _, _ = make_dyn.build_text()
        self.assertEqual(hashlib.sha256(text.encode("utf-8")).hexdigest(), COMPLETENESS_DYN_SHA256)

    def test_write_call_in_revit_io_is_refused(self):
        modules = [(n, s + "\ndoc.Save()\n" if n == make_reader_dyn.REVIT_MODULE else s)
                   for n, s in make_reader_dyn.load_all_modules()]
        with self.assertRaisesRegex(ValueError, "reader rules"):
            make_reader_dyn.build_text(modules=modules)

    def test_revit_import_outside_revit_io_is_refused(self):
        for target in ("revit_reader.normalize", "mep_toolkit.completeness"):
            modules = [(n, "import clr\n" + s if n == target else s)
                       for n, s in make_reader_dyn.load_all_modules()]
            with self.subTest(target=target), self.assertRaises(ValueError):
                make_reader_dyn.build_text(modules=modules)

    def test_module_list_must_match_the_package(self):
        with mock.patch.object(make_reader_dyn, "READER_ORDER", ("revit_reader", "revit_reader.normalize")):
            with self.assertRaisesRegex(make_reader_dyn.BuildError, "READER_ORDER"):
                make_reader_dyn.load_reader_modules()


class NodeRunTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def outputs(self):
        return sorted(os.listdir(self.dir))

    def test_full_run_writes_snapshot_and_reports(self):
        doc = sample_doc(links=[fr.Link("建築結構_1.rvt")])
        out = run_node(self.dir, doc)
        self.assertEqual(doc.forbidden_calls, [])
        self.assertEqual(self.outputs(), ["completeness_findings_20261207-100000.csv",
                                          "completeness_scope_20261207-100000.csv",
                                          "snapshot_20261207-100000.json"])
        source, elements = load_snapshot(os.path.join(self.dir, "snapshot_20261207-100000.json"))
        self.assertEqual(source, doc.PathName)
        self.assertEqual([e["element_id"] for e in elements], [1, 2, 3, 4, 5, 6])  # no types (D1)
        by_id = {e["element_id"]: e for e in elements}
        self.assertIn("參數僅存在於類型", by_id[5]["read_error"])
        self.assertIn("讀取元件失敗：RuntimeError: type gone", by_id[6]["read_error"])

        rows = {(r["element_id"], r["check"]): r for r in read_csv(
            os.path.join(self.dir, "completeness_findings_20261207-100000.csv"))}
        self.assertEqual(rows[("1", "SCADA識別_OST_Conduit")]["result"], "PASS")
        self.assertEqual(rows[("2", "SCADA識別_OST_Conduit")]["result"], "FAIL")
        self.assertIn("為空（缺漏）", rows[("2", "SCADA識別_OST_Conduit")]["reason"])  # empty value
        self.assertEqual(rows[("3", "SCADA識別_OST_CableTray")]["result"], "PASS")
        self.assertEqual(rows[("4", "機櫃_SCADA共用參數齊全")]["result"], "PASS")
        self.assertEqual(rows[("5", "SCADA識別_OST_ElectricalEquipment")]["result"], "UNVERIFIED")
        self.assertEqual(rows[("6", "SCADA識別_OST_ElectricalEquipment")]["result"], "UNVERIFIED")
        self.assertTrue(all(r["model_file"] == "TEST-ESC-model.rvt" for r in rows.values()))

        text = "\n".join(out)
        self.assertIn("self-check: OK", text)
        self.assertIn("document path (PathName): " + doc.PathName, text)
        self.assertIn("document title: TEST-ESC-model", text)
        self.assertIn("IsModified before / after: False / False", text)
        self.assertIn('"OST_Conduit": 2', text)
        self.assertIn("unreadable, read_error: 2", text)
        self.assertIn("1 linked model instance(s) are NOT read", text)

    def test_missing_comment_on_equipment_is_missing_fail(self):
        doc = fr.Doc(instances={"OST_ElectricalEquipment": [fr.Element(7, 103, {})]},
                     types_={"OST_ElectricalEquipment": [fr.ElementType(103, "配電盤")]})
        run_node(self.dir, doc)
        [row] = [r for r in read_csv(os.path.join(self.dir, "completeness_findings_20261207-100000.csv"))
                 if r["element_id"] == "7"]
        self.assertEqual(row["result"], "FAIL")
        self.assertIn("MISSING", row["reason"])

    def test_closed_worksets_are_a_watch_note_only(self):
        doc = sample_doc(workshared=True, central="\\\\srv\\central.rvt",
                         worksets=[fr.Workset("SCADA_管線", False), fr.Workset("共用")])
        out = "\n".join(run_node(self.dir, doc))
        self.assertIn("1 workset(s) not open", out)
        self.assertIn("SCADA_管線", out)
        self.assertIn("central model: \\\\srv\\central.rvt", out)
        with open(os.path.join(self.dir, "snapshot_20261207-100000.json"), encoding="utf-8") as fh:
            self.assertNotIn("SCADA_管線", fh.read())  # never in the snapshot (D2)
        for name in self.outputs():
            if name.endswith(".csv"):
                with open(os.path.join(self.dir, name), encoding="utf-8-sig") as fh:
                    self.assertNotIn("SCADA_管線", fh.read())

    def test_unsaved_document_is_refused_and_nothing_written(self):
        with self.assertRaisesRegex(Exception, "never been saved"):
            run_node(self.dir, sample_doc(path=""))
        self.assertEqual(self.outputs(), [])

    def test_no_document_is_refused(self):
        with self.assertRaisesRegex(Exception, "no Revit document"):
            run_node(self.dir, None)

    def test_empty_or_missing_folder_is_refused(self):
        with self.assertRaisesRegex(Exception, "NOT RUN"):
            run_node("", sample_doc())
        with self.assertRaisesRegex(Exception, "does not exist"):
            run_node(os.path.join(self.dir, "missing"), sample_doc())

    def test_is_modified_change_is_refused_and_nothing_written(self):
        with self.assertRaisesRegex(Exception, "REFUSED"):
            run_node(self.dir, sample_doc(modified=(False, True)))
        self.assertEqual(self.outputs(), [])

    def test_element_count_change_is_refused(self):
        doc = sample_doc()
        calls = []

        def grow(category):
            calls.append(category)
            if category == "OST_Conduit" and len(calls) > 3:  # after the first count
                doc.instances["OST_Conduit"].append(fr.Element(len(calls) + 1000, 100, {}))
        doc.on_collect = grow
        with self.assertRaisesRegex(Exception, "REFUSED"):
            run_node(self.dir, doc)
        self.assertEqual(self.outputs(), [])

    def test_modified_before_run_gives_a_note(self):
        out = "\n".join(run_node(self.dir, sample_doc(modified=(True,))))
        self.assertIn("had unsaved changes before this run", out)

    def test_second_run_never_overwrites(self):
        run_node(self.dir, sample_doc())
        before = {n: open(os.path.join(self.dir, n), "rb").read() for n in self.outputs()}
        with self.assertRaisesRegex(Exception, "already exists"):
            run_node(self.dir, sample_doc())  # same fixed time -> same names
        after = {n: open(os.path.join(self.dir, n), "rb").read() for n in self.outputs()}
        self.assertEqual(before, after)
        self.assertEqual(glob.glob(os.path.join(self.dir, "*.tmp")), [])

    def test_tampered_embedded_module_is_refused(self):
        global PROGRAM
        original = PROGRAM
        PROGRAM = original.replace("Read-only Revit helpers", "Read-only Revit helpers!", 1)
        try:
            with self.assertRaisesRegex(Exception, "do not match their build hash"):
                run_node(self.dir, sample_doc())
        finally:
            PROGRAM = original
        self.assertEqual(self.outputs(), [])


if __name__ == "__main__":
    unittest.main()

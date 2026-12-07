"""Build the read-only Revit reader .dyn (reader stage R2, docs/reader_design.md section 9).

    python tools/make_reader_dyn.py              # writes out/完整度檢查_讀取_<timestamp>.dyn
    python tools/make_reader_dyn.py -o <folder>  # any folder EXCEPT the existing Dynamo tool folders

What goes into the .dyn:
  - the mep_toolkit modules and the revit_reader modules, as source text, registered as real
    modules when the node runs;
  - the parameter dictionary JSON, as text;
  - the build hashes of both, which the node re-checks before it does anything;
  - one empty string input (output folder). No path is ever stored.

Rules checked before anything is written:
  - mep_toolkit/*.py, revit_reader/__init__.py and revit_reader/normalize.py: strict rules
    (tools/dyn_checks.py, no Revit import at all);
  - revit_reader/revit_io.py: the reader rules (tools/reader_rules.py, read-only Revit allowlist);
  - the node program itself: base rules (no Revit import; exec is needed to register modules).

Determinism: node ids come from uuid5 of the content hashes, so two builds from the same source
give byte-identical .dyn content. Only the FILE NAME carries the build time.
tools/make_dyn.py and the completeness-check .dyn it builds are not changed by this builder.
"""
import argparse
import ast
import hashlib
import json
import os
import sys
import uuid
from datetime import datetime
from typing import Dict, List, Optional, Tuple

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
READER_PACKAGE = os.path.join(ROOT, "revit_reader")
TEMPLATE = os.path.join(TOOLS, "reader_node_template.txt")
DEFAULT_OUT = os.path.join(ROOT, "out")

sys.path.insert(0, ROOT)
sys.path.insert(0, TOOLS)
import make_dyn  # noqa: E402  (reused helpers; make_dyn itself is not changed)
from dyn_checks import assert_no_forbidden  # noqa: E402
from mep_toolkit import TOOL_VERSION  # noqa: E402
from reader_rules import assert_reader_clean  # noqa: E402

# Load order after the mep_toolkit modules: every module comes after the modules it imports.
READER_ORDER = ("revit_reader", "revit_reader.normalize", "revit_reader.revit_io")
REVIT_MODULE = "revit_reader.revit_io"  # the only module that imports the Revit API

DYN_NAME = "完整度檢查_讀取"
NAMESPACE = uuid.UUID("3c8a1f5e-7b2d-4e90-a6c4-5d1e9f0b2a77")  # fixed, separate from make_dyn and the probe
BuildError = make_dyn.BuildError


def load_reader_modules() -> List[Tuple[str, str]]:
    """(dotted name, source text) in READER_ORDER. The order must cover every revit_reader/*.py."""
    on_disk = set()
    for fname in os.listdir(READER_PACKAGE):
        if fname.endswith(".py"):
            on_disk.add("revit_reader" if fname == "__init__.py" else "revit_reader." + fname[:-3])
    if on_disk != set(READER_ORDER):
        raise BuildError("READER_ORDER does not match revit_reader/*.py: missing %s, extra %s"
                         % (sorted(on_disk - set(READER_ORDER)), sorted(set(READER_ORDER) - on_disk)))
    out = []
    for name in READER_ORDER:
        fname = "__init__.py" if name == "revit_reader" else name.split(".", 1)[1] + ".py"
        with open(os.path.join(READER_PACKAGE, fname), encoding="utf-8") as fh:
            out.append((name, fh.read()))
    return out


def load_all_modules() -> List[Tuple[str, str]]:
    return make_dyn.load_modules() + load_reader_modules()


def check_modules(modules: List[Tuple[str, str]]) -> None:
    """Strict rules for every module except revit_io, which must pass the reader rules."""
    names = [n for n, _ in modules]
    if names.count(REVIT_MODULE) != 1:
        raise BuildError("%s must be embedded exactly once" % REVIT_MODULE)
    for name, source in modules:
        ast.parse(source, feature_version=(3, 9))  # Dynamo 3.3 CPython3 is Python 3.9
        if name == REVIT_MODULE:
            assert_reader_clean(source, name)
        else:
            assert_no_forbidden(source, name, strict=True)


def render_program(modules: List[Tuple[str, str]], dictionary_text: str) -> Tuple[str, str, str]:
    """Return (program text, modules hash, dictionary hash)."""
    core = make_dyn.core_digest(modules)
    dict_hash = hashlib.sha256(dictionary_text.encode("utf-8")).hexdigest()
    with open(TEMPLATE, encoding="utf-8") as fh:
        template = fh.read()
    replacements = [
        ('"__TOOL_VERSION__"', repr(TOOL_VERSION)),
        ('"__CORE_SHA256__"', repr(core)),
        ('"__DICTIONARY_SHA256__"', repr(dict_hash)),
        ("__MODULE_SOURCES__", repr([(n, s) for n, s in modules])),
        ("__DICTIONARY_JSON__", repr(dictionary_text)),
    ]
    program = template
    for placeholder, value in replacements:
        if program.count(placeholder) != 1:
            raise BuildError("template placeholder %s must appear exactly once" % placeholder)
        program = program.replace(placeholder, value)
    ast.parse(program, feature_version=(3, 9))
    return program, core, dict_hash


def _gid(key: str) -> str:
    return uuid.uuid5(NAMESPACE, key).hex


def _port(key: str, name: str, desc: str) -> Dict:
    return {"Id": _gid(key), "Name": name, "Description": desc, "UsingDefaultValue": False,
            "Level": 2, "UseLevels": False, "KeepListStructure": False}


def build_dyn_dict(program: str, core: str, dict_hash: str) -> Dict:
    seed = core + ":" + dict_hash
    input_id = _gid(seed + ":input:output")
    input_out = _port(seed + ":input:output:out", "", "String")
    py_in = _port(seed + ":py:in0", "IN[0]", "Input #0")
    py_id = _gid(seed + ":python")
    py_out = _port(seed + ":python:out", "OUT", "Result")
    watch_id = _gid(seed + ":watch")
    watch_in = _port(seed + ":watch:in", "", "Node to show")
    nodes = [
        {"ConcreteType": "CoreNodeModels.Input.StringInput, CoreNodeModels",
         "NodeType": "StringInputNode", "InputValue": "", "Id": input_id,
         "Inputs": [], "Outputs": [input_out], "Replication": "Disabled",
         "Description": "Creates a string. Fill in the full path of an existing folder."},
        {"ConcreteType": "PythonNodeModels.PythonNode, PythonNodeModels",
         "Code": program, "Engine": "CPython3",
         "VariableInputPorts": True, "Id": py_id, "NodeType": "PythonScriptNode",
         "Inputs": [py_in], "Outputs": [py_out], "Replication": "Disabled",
         "Description": "Read-only completeness check of the open document (embedded)."},
        {"ConcreteType": "CoreNodeModels.Watch, CoreNodeModels", "WatchWidth": 500.0,
         "WatchHeight": 400.0, "Id": watch_id, "NodeType": "ExtensionNode",
         "Inputs": [watch_in], "Outputs": [_port(seed + ":watch:out", "", "Node output")],
         "Replication": "Disabled", "Description": "Shows the result lines"},
    ]
    views = [
        {"Id": input_id, "Name": "IN[0] 已存在的輸出資料夾完整路徑（必填）", "IsSetAsInput": False,
         "IsSetAsOutput": False, "Excluded": False, "ShowGeometry": True, "X": 0.0, "Y": 120.0},
        {"Id": py_id, "Name": "Completeness check (read open document)", "IsSetAsInput": False,
         "IsSetAsOutput": False, "Excluded": False, "ShowGeometry": True, "X": 520.0, "Y": 120.0},
        {"Id": watch_id, "Name": "Result", "IsSetAsInput": False, "IsSetAsOutput": False,
         "Excluded": False, "ShowGeometry": True, "X": 900.0, "Y": 120.0},
    ]
    connectors = [
        {"Start": input_out["Id"], "End": py_in["Id"], "Id": _gid(seed + ":connector:output"),
         "IsHidden": "False"},
        {"Start": py_out["Id"], "End": watch_in["Id"], "Id": _gid(seed + ":connector:watch"),
         "IsHidden": "False"},
    ]
    return {
        "Uuid": str(uuid.uuid5(NAMESPACE, seed + ":workspace")),
        "IsCustomNode": False,
        "Description": "SCADA parameter completeness check of the open document (read-only)",
        "Name": DYN_NAME, "ElementResolver": {"ResolutionMap": {}}, "Inputs": [], "Outputs": [],
        "Nodes": nodes, "Connectors": connectors, "Dependencies": [],
        "NodeLibraryDependencies": [], "Bindings": [],
        "View": {
            "Dynamo": {"ScaleFactor": 1.0, "HasRunWithoutCrash": False, "IsVisibleInDynamoLibrary": True,
                       "Version": make_dyn.DYNAMO_VERSION, "RunType": "Manual", "RunPeriod": "1000"},
            "Camera": {"Name": "_Background Preview", "EyeX": -17.0, "EyeY": 24.0, "EyeZ": 50.0,
                       "LookX": 12.0, "LookY": -13.0, "LookZ": -58.0, "UpX": 0.0, "UpY": 1.0, "UpZ": 0.0},
            "ConnectorPins": [], "NodeViews": views, "Annotations": [], "X": 0.0, "Y": 0.0, "Zoom": 1.0,
        },
    }


def build_text(modules=None, dictionary_text=None) -> Tuple[str, str, str, str]:
    """Return (dyn text, program, modules hash, dictionary hash). Pure: writes nothing."""
    modules = load_all_modules() if modules is None else modules
    dictionary_text = make_dyn.load_dictionary_text() if dictionary_text is None else dictionary_text
    check_modules(modules)
    program, core, dict_hash = render_program(modules, dictionary_text)
    assert_no_forbidden(program, "node program")  # base rules: no Revit import in the node itself
    text = json.dumps(build_dyn_dict(program, core, dict_hash), ensure_ascii=False, indent=2) + "\n"
    root = os.path.realpath(ROOT)
    if (make_dyn._DRIVE_JSON.search(text) or make_dyn._DRIVE_RAW.search(program) or root in text
            or root.replace("\\", "\\\\") in text):
        raise BuildError("the .dyn would contain a drive-letter or build-machine path; not written")
    return text, program, core, dict_hash


def write_dyn(out_dir: str, stamp: Optional[str] = None) -> str:
    """Write the .dyn into out_dir as 完整度檢查_讀取_<stamp>.dyn. Refuses an existing file."""
    if not os.path.isabs(out_dir):
        raise BuildError("output folder must be an absolute path")
    hit = make_dyn._protected_hit(out_dir)
    if hit:
        raise BuildError("refusing to write into the existing tool folder %r" % hit)
    text, _, _, _ = build_text()
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S") if stamp is None else stamp
    path = os.path.join(out_dir, "%s_%s.dyn" % (DYN_NAME, stamp))
    try:
        fh = open(path, "x", encoding="utf-8", newline="\n")  # 'x': never overwrite
    except FileExistsError as ex:
        raise BuildError("refusing to overwrite an existing file: " + path) from ex
    with fh:
        fh.write(text)
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-o", "--out", default=DEFAULT_OUT, help="output folder (default: out/ in the toolkit)")
    args = ap.parse_args(argv)
    try:
        path = write_dyn(os.path.abspath(args.out))
        _, _, core, dict_hash = build_text()
    except (BuildError, ValueError) as ex:
        print("BUILD FAILED: %s" % ex, file=sys.stderr)
        return 1
    print(path)
    print("modules SHA-256    " + core)
    print("dictionary SHA-256 " + dict_hash)
    return 0


if __name__ == "__main__":
    sys.exit(main())

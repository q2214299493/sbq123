"""Bounded local native test for the reviewed mathematical patch model only."""
import argparse
import hashlib
import importlib.util
import json
import math
import shutil
import sys
import subprocess
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OLD = ROOT / "research/fe110_transient"
INPUT = "INPUT_phase25.m"
OWNER_REQUEST = "fe8784c5556b9834373c341d97183fbadc863a2606c6de940f74373948260b6e"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, obj):
    path.write_bytes((json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode())


def main(args):
    data = json.loads((OLD / "kinetics/gates/native-gates.json").read_bytes())
    cat = Path("D:/CATKINAS.p")
    matlab = Path("D:/BaiduNetdiskDownload/bin/matlab.exe")
    assert all(sha(p) == data["native_binaries"][str(p.as_posix())] for p in (cat, matlab))
    if args.request_sha256 != OWNER_REQUEST or sha(args.request) != OWNER_REQUEST:
        raise ValueError("This probe is scoped to the original exploratory request")
    if args.run.exists():
        raise FileExistsError("Select a fresh directory for each authorized invocation")
    args.run.mkdir(parents=True)
    spec = importlib.util.spec_from_file_location("bound_preview", OLD / "director/native_preview.py")
    preview = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(preview)
    preview.preview(args.owner, args.run / "render")
    input_file = args.run / "render/catkinas" / INPUT
    assert sha(input_file) == sha(OLD / "native_preview/catkinas" / INPUT)
    profile = json.loads((OLD / "director/yin_profile.json").read_bytes())
    readback = json.loads((args.run / "render/readback.json").read_bytes())
    assert readback["catkinas"]["readback"]["coefficients_round_trip"]
    # Each token is one configuration with the same C1/O1/H4 inventory and one patch.
    ledger = {"CO_4H": (1, 1, 4), "C_O_4H": (1, 1, 4), "HCO_3H": (1, 1, 4),
              "CH_O_3H": (1, 1, 4), "COH_3H": (1, 1, 4), "C_OH_3H": (1, 1, 4)}
    assert set(ledger) == set(profile["published_relative_states_eV"])
    for step in profile["derived_edges"]:
        assert ledger[step["initial"]] == ledger[step["final"]]
        assert math.isclose(step["forward_eV"] - step["reverse_eV"], step["reaction_eV"], abs_tol=1e-10)
    folder = args.run / "native"
    folder.mkdir()
    shutil.copyfile(input_file, folder / INPUT)
    if args.request_ode_output:
        deck = input_file.read_text()
        assert deck.count("PlotMode = 0;") == deck.count("PlotType = 0;") == 1
        deck = deck.replace("PlotMode = 0;", "PlotMode = 1;").replace("PlotType = 0;", "PlotType = 4;")
        deck += "PlotOdeTime = 240;\nFigMode = 1;\n"
        (folder / INPUT).write_bytes(deck.encode())
        assert deck.split("T = ")[0] == input_file.read_text().split("T = ")[0]
    shutil.copyfile(cat, folder / cat.name)
    receipt = dict(id=str(uuid.uuid4()), scope="Authorized exploratory independent-patch solver test",
                   host="local Windows, serial", input_sha256=sha(folder / INPUT), base_input_sha256=sha(input_file),
                   requested_native_ode_plot=args.request_ode_output, data_sha256=sha(OLD / "director/yin_profile.json"),
                   request_sha256=sha(args.request), request_path=str(args.request), software=data["native_binaries"],
                   thermal_K=600, initial_CO_ML=1/16, initial_H_ML=4/16, normalization="one closed 4x4 patch, u=k_B1*t",
                   authorization_basis="Owner's explicit request §9 for local qualified exploratory kinetic execution; no production or project-result qualification.",
                   max_wall_seconds=210, configuration=INPUT, raw_directory=str(folder))
    write(args.run / "preflight.json", receipt)
    sys.path.insert(0, str(args.owner.resolve()))
    from scripts.baseline_mkm.single_point import launch
    start = time.perf_counter()
    try:
        code = launch(folder, str(matlab), timeout=210)
        receipt.update(exit_code=code, timed_out=False)
    except subprocess.TimeoutExpired:
        receipt.update(exit_code=None, timed_out=True)
        raise
    finally:
        receipt.update(wall_s=time.perf_counter() - start, raw_hashes={
            p.relative_to(folder).as_posix(): sha(p) for p in sorted(folder.rglob("*")) if p.is_file()})
        write(args.run / "receipt.json", receipt)
    print("MATLAB exit", code, "raw", folder)
    return code


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("owner", "run", "request"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--request-sha256", required=True)
    parser.add_argument("--request-ode-output", action="store_true")
    sys.exit(main(parser.parse_args()))

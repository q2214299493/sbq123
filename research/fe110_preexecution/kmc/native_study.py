"""Execute the user-authorized reduced-patch numerical benchmark in fresh local directories.

No physical Fe lattice, native project acceptance, physical time mapping, or production job.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

if not __debug__:
    raise RuntimeError("Run with validation assertions enabled")

HERE = Path(__file__).resolve().parent
CASE = HERE.parents[1] / "fe110_transient"
ENGINE_HASH = "84a8f88d6df633eeea9eeac8aa9227237cdf2564a4dc72e0cab8a18c4ce119d2"
REVIEW = json.loads((CASE / "native_preview/readback.json").read_bytes())
GATE = json.loads((CASE / "kinetics/gates/native-gates.json").read_bytes())
PROFILE = CASE / "director/yin_profile.json"
REQUEST_DIGEST = "fe8784c5556b9834373c341d97183fbadc863a2606c6de940f74373948260b6e"
EXE = Path("D:/Zacros4.0/bin/Zacros.exe")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def files_under(path):
    return {p.name: digest(p.read_bytes()) for p in sorted(path.iterdir()) if p.is_file()}


def generate(n, seed, until, sampling, absorb=False, hco_factor=1):
    reference = REVIEW["zacros"]
    assert digest(PROFILE.read_bytes()) == REVIEW["source_profile_sha256"]
    assert reference["readback"] == dict(step_count=10, species_and_dentates_round_trip=True, coefficients_round_trip=True)
    assert GATE["native_exports"]["zacros"]["status"] == "blocked"
    files = {}
    for name, expected in reference["files"].items():
        raw = (CASE / "native_preview/zacros" / name).read_bytes()
        assert digest(raw) == expected
        files[name] = raw.decode()
    lattice = files["lattice_input.dat"].replace("repeat_cell 8 8", f"repeat_cell {n} {n}")
    assert f"repeat_cell {n} {n}" in lattice
    files["lattice_input.dat"] = lattice
    files["state_input.dat"] = (
        "initial_state\n" + "".join(f"seed_on_sites COplus4H* {i}\n" for i in range(1, n * n + 1)) + "end_initial_state\n"
    )
    sim = (
        files["simulation_input.dat"]
        .replace("random_seed 21173", f"random_seed {seed}")
        .replace("max_time 3.0", ("max_time 3.0" if not sampling and until == 3.0 else f"max_time {until:.8e}"))
    )
    if sampling:
        for key in ["process_statistics", "species_numbers"]:
            sim = sim.replace(f"{key} on event 1", f"{key} on time {sampling:.8e}")
    files["simulation_input.dat"] = sim
    if hco_factor != 1:
        if hco_factor not in [10, 20]:
            raise ValueError("Unknown prespecified HCO prefactor multiplier")
        mechanism = files["mechanism_input.dat"]
        for event in ["r3_forward", "r4_reverse", "r5_forward", "r6_reverse"]:
            regex = rf"(^step {event}\n[^\n]*\n.*?^pre_expon )([^\n]+)"
            mechanism, count = re.subn(regex, lambda m: m[1] + f"{float(m[2]) * hco_factor:.17e}", mechanism, flags=re.M | re.S)
            assert count == 1
        files["mechanism_input.dat"] = mechanism
    if absorb:
        # First-passage competing causes. Stop following each patch once the C-O bond has first broken.
        # Only reverse exits from the three cleaved terminal states are excluded, by definition of the observable.
        drop = {"r2_reverse", "r6_reverse", "r10_reverse"}
        mechanism = files["mechanism_input.dat"]
        blocks = re.findall(r"^step (\S+)\n.*?^end_step\n", mechanism, re.M | re.S)
        assert len(blocks) == 10
        for name in drop:
            mechanism, count = re.subn(rf"^step {name}\n.*?^end_step\n", "", mechanism, flags=re.M | re.S)
            assert count == 1
        files["mechanism_input.dat"] = mechanism
    return {name: text.encode() for name, text in files.items()}


def execute(folder, request, n, seed, until, cadence, absorb=False, hco_factor=1):
    assert 2 <= n <= 32 and 0 < until <= 400 and 0 <= cadence <= 1
    if digest(EXE.read_bytes()) != ENGINE_HASH:
        raise ValueError("Local engine hash differs")
    if digest(request.read_bytes()) != REQUEST_DIGEST:
        raise PermissionError("Current task authorization source does not match the approved local study")
    files = generate(n, seed, until, cadence, absorb, hco_factor)
    identity = dict(
        format="exploratory-zacros-independent-patch/1",
        request_sha256=REQUEST_DIGEST,
        baseline="1d0c5dc671800fc7090675c7f100a9b8239cad79",
        source_profile_sha256=REVIEW["source_profile_sha256"],
        binary={"path": str(EXE), "sha256": ENGINE_HASH},
        seed=seed,
        patch_count=n * n,
        size=[n, n],
        until_reduced=until,
        cadence=cadence,
        absorbing_first_cleavage=absorb,
        native_max_steps=100000,
        wall_time_s=30,
        external_timeout_s=45,
        normalization="one 1 CO + 4 H microstate per entire patch (16 primitive cells)",
        reduced_unit="u = t * k_forward_B1; no physical time calibration",
        formal_execution_authorized=False,
        source_of_authority="User task sec 9: local exploratory numerical execution under explicitly scoped assumptions",
        inputs={name: digest(raw) for name, raw in files.items()},
    )
    if hco_factor != 1:
        identity["HCO_relative_prefactor"] = hco_factor
    identifier = digest(json.dumps(identity, sort_keys=True).encode())
    if folder.exists():
        receipt = json.loads((folder / "receipt.json").read_bytes())
        if receipt["plan_sha256"] != identifier or any(digest((folder / name).read_bytes()) != h for name, h in receipt["files"].items()):
            raise ValueError("Prior attempt differs or its artifacts changed")
        return receipt
    folder.mkdir(parents=True)
    save(folder / "plan.json", identity)
    for name, raw in files.items():
        (folder / name).write_bytes(raw)
    if any(digest((folder / name).read_bytes()) != h for name, h in identity["inputs"].items()) or digest(EXE.read_bytes()) != ENGINE_HASH:
        raise ValueError("Native executable or staged input changed before launch")
    start = time.monotonic()
    entered = datetime.now(timezone.utc).isoformat()
    with (folder / "console.txt").open("xb") as console:
        try:
            process = subprocess.run(
                [str(EXE)],
                cwd=folder,
                stdout=console,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                timeout=45,
                env=dict(os.environ, OMP_NUM_THREADS="1", OMP_THREAD_LIMIT="1"),
                check=False,
            )
            code = process.returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
    general = (folder / "general_output.txt").read_text(errors="replace") if (folder / "general_output.txt").exists() else ""
    receipt = dict(
        plan_sha256=identifier,
        entered_utc=entered,
        elapsed_s=time.monotonic() - start,
        exit_code=code,
        files=files_under(folder),
        final_general_lines=general.splitlines()[-12:],
    )
    save(folder / "receipt.json", receipt)
    return receipt


if __name__ == "__main__":
    p = argparse.ArgumentParser(__doc__)
    p.add_argument("--root", required=True, type=Path)
    p.add_argument("--request", required=True, type=Path)
    p.add_argument("--pilot", action="store_true")
    p.add_argument("--sensitivity", action="store_true")
    args = p.parse_args()
    if args.pilot:
        result = execute(args.root / "pilot", args.request, 8, 21173, 3.0, 0)
        if result["exit_code"] != 0 or "> Normal termination <" not in result["final_general_lines"]:
            raise RuntimeError("Native pilot failed. Inspect its raw receipt.")
        print(json.dumps({k: result[k] for k in ("exit_code", "elapsed_s", "final_general_lines")}))
    elif args.sensitivity:
        for factor, seeds in [
            (10, [91153, 102539, 112361, 124153, 137353, 149101]),
            (20, [159931, 172213, 183289, 194239, 206177, 217799]),
        ]:
            for seed in seeds:
                dest = args.root / "sensitivity" / f"first_x{factor}_08_{seed}"
                result = execute(dest, args.request, 8, seed, 240, 1, True, factor)
                if result["exit_code"] != 0 or "> Normal termination <" not in result["final_general_lines"]:
                    raise RuntimeError(f"Native sensitivity failure at {dest}")
                print(f"{dest.name} normal", flush=True)
    else:
        numbers = {
            8: [11777, 24697, 35839, 49069, 54059, 67409],
            16: [22813, 31657, 41983, 52489, 63463, 74903],
            24: [16333, 27847, 38749, 49739, 60149, 71039],
        }
        first_numbers = {
            8: [29591, 37663, 48397, 58909, 69697, 80077],
            16: [15199, 26189, 37243, 48163, 59809, 70199],
            24: [18787, 29443, 40357, 51349, 62129, 73331],
        }
        assert len(set(sum(numbers.values(), []) + sum(first_numbers.values(), []))) == 36
        for mode, group in [("reversible", numbers), ("first", first_numbers)]:
            for size, seeds in group.items():
                for seed in seeds:
                    dest = args.root / "ensemble" / f"{mode}_{size:02d}_{seed}"
                    receipt = execute(dest, args.request, size, seed, 240, 1, mode == "first")
                    if receipt["exit_code"] != 0 or "> Normal termination <" not in receipt["final_general_lines"]:
                        raise RuntimeError(f"Native failure at {dest}. See preserved receipt and logs.")
                    print(f"{dest.name} normal", flush=True)

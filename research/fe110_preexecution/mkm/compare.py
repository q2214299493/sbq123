"""Compare the six-seed reversible KMC means with the same MATLAB observable and bin."""
import argparse
import csv
from pathlib import Path


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def compare(ode_dir, ensemble, output):
    populations = {float(r["u"]): r for r in read_rows(ode_dir / "closed_transient.csv")}
    fluxes = {(float(r["u_start"]), float(r["u_end"])): r for r in read_rows(ode_dir / "window_flux.csv")}
    observed = [r for r in read_rows(ensemble) if r["mode"] == "reversible" and r["size"] == "24"]
    rows = []
    for record in observed:
        start, end = float(record["u_start"]), float(record["u_end"])
        assert record["seeds"] == "6"
        samples = [(s, float(populations[end][s]), float(record[s])) for s in
                   ("theta_C", "theta_O", "theta_HCO", "theta_COH")]
        for step in ("A", "B1", "B2", "C1", "C2"):
            for direction in ("forward", "reverse"):
                ode = float(fluxes[start, end][f"J{direction}_{step}"])
                key = f"J_{step}_{direction}"
                samples.append((key, ode, float(record[key])))
        samples.append(("J_cleavage_net", float(fluxes[start, end]["Jcleave_net"]), float(record["J_cleavage_net"])))
        for observable, ode, native in samples:
            rows.append(dict(u_start=start, u_end=end, observable=observable,
                             units="per primitive cell" if observable.startswith("theta") else "per primitive cell per u",
                             matlab_ode15s=ode, zacros_mean=native, difference=native-ode))
    assert len(observed) == len(fluxes) == 7
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("ode_dir", "ensemble", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    compare(args.ode_dir, args.ensemble, args.output)

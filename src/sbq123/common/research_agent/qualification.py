"""Purpose-limited reuse of reviewed adsorption models. No execution capability."""
from itertools import combinations

from .contracts import Blocked, fields

PURPOSES = ("relaxed_adsorption_geometry", "original_site_geometry", "stable_minimum")
ACTIONS = {"retain_candidate", "investigate_transformed_geometry", "compare_alternative_configurations",
           "request_missing_evidence", "stop_with_limitations"}


def decision(row, purpose):
    if purpose not in PURPOSES:
        raise ValueError("Unsupported qualification purpose")
    stages = ["generated"]
    if row["initial_geometry"]:
        stages.append("geometry_validated")
    if row.get("normal_completion") is True:
        stages.append("calculation_completed")
        if row.get("electronic") is True and row.get("ionic_force") is True:
            stages.append("numerically_converged")
    site = row.get("final_site")
    transformation = ("retained" if site == row["initial_site"] else "migrated") if site else "unknown"
    outcome = "unresolved"
    if row.get("mapping") and row.get("optimized_geometry") is False:
        outcome = "rejected"
    elif (len(stages) == 4 and row.get("mapping") and row.get("optimized_geometry")
          and row.get("owner_review") and site and purpose != "stable_minimum"):
        outcome = "rejected" if purpose == "original_site_geometry" and transformation == "migrated" else "scientifically_qualified"
    return dict(stages=[*stages, outcome], outcome=outcome, site_relationship=transformation)


def comparisons(rows):
    pairs = []
    for (left, a), (right, b) in combinations(sorted(rows.items()), 2):
        ea, eb = a.get("energy"), b.get("energy")
        ready = all(r.get("mapping") and r.get("optimized_geometry") and r.get("owner_review")
                    and "numerically_converged" in r["stages"] for r in (a, b))
        equal = bool(ready and ea and eb and ea["basis"] and ea["basis"] == eb["basis"])
        pairs.append(dict(left=left, right=right, comparable=equal,
                          right_minus_left_eV=eb["eV"] - ea["eV"] if equal else None,
                          reason="matching reviewed reference tuple and conditions" if equal
                          else "missing validation or different reference tuple or conditions"))
    return pairs


def check_proposal(msg, rows):
    fields(msg, "action", "candidates")
    if msg["action"] != "propose" or not isinstance(msg["candidates"], dict) or msg["candidates"].keys() != rows.keys():
        raise Blocked("Propose one decision for each assigned candidate")
    for key, row in rows.items():
        proposal = fields(msg["candidates"][key], "outcome", "recommendation")
        action = proposal["recommendation"]
        if proposal["outcome"] != row["outcome"] or action not in ACTIONS:
            raise Blocked("Proposed decision exceeds verified evidence or authority")
        if action == "retain_candidate" and row["outcome"] != "scientifically_qualified":
            raise Blocked("Retaining this candidate requires purpose-specific qualification")
        if action == "investigate_transformed_geometry" and row["site_relationship"] != "migrated":
            raise Blocked("A transformation requires mapped final geometry")


def experimental_decision(comparisons):
    """Qualify the scope of an unrelaxed experimental structure hypothesis."""
    statuses = {row["status"] for row in comparisons.values()}
    outcome = ("rejected" if "inconsistent" in statuses else
               "consistent_hypothesis" if "consistent" in statuses else "unresolved")
    return dict(outcome=outcome, purpose="exploratory_structure_comparison",
                geometry_validated=True, scientifically_qualified_for_dft=False, execution_authorization=[])

"""Read-only comparisons of numerical evidence admitted to a Specialist task."""

from math import hypot, sqrt

from sbq123.common.artifacts.artifact_io import require_sha256, sha256_json

from .contracts import Blocked, fields, identifier, string, strings

METHODS = {
    "analyze_evidence": "evidence_analysis",
    "analyze_kinetics": "kinetic_analysis",
}
SCHEMA = "sbq123-comparison/1"
RATE_UNITS = {"site^-1 s^-1", "s^-1", "mol m^-2 s^-1", "mmol m_cat^-2 h^-1", "mol kg^-1 s^-1"}


def number(value):
    if type(value) not in (int, float) or not -1e150 <= value <= 1e150:
        raise ValueError("Expected a bounded finite measurement")
    return float(value)


def references(doc):
    entries = doc["references"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= 8:
        raise Blocked("Analysis needs at least one admitted primary source")
    names = set()
    for entry in entries:
        fields(entry, "file", "sha256", "locator")
        name = string(entry["file"])
        if name in names:
            raise ValueError("An analysis source is declared twice")
        names.add(name)
        require_sha256(entry["sha256"], label="analysis source")
        string(entry["locator"])
    return entries


def operand(row, catalog):
    fields(row, "label", "value", "unit", "basis", "reference", "standard_uncertainty")
    for key in ("label", "unit", "basis"):
        string(row[key])
    if type(row["reference"]) is not int or not 1 <= row["reference"] <= len(catalog):
        raise ValueError("Use a one-based analysis reference index")
    value = number(row["value"])
    uncertainty = row["standard_uncertainty"]
    if uncertainty is not None and number(uncertainty) < 0:
        raise ValueError("Standard uncertainty must be nonnegative")
    return value, uncertainty


def contrast_uncertainty(a, b, correlation):
    if a is None or b is None or correlation is None:
        return {"status": "NOT_AVAILABLE", "standard_uncertainty": None,
                "basis": "Both standard uncertainties and their correlation are required."}
    rho = number(correlation)
    if not -1 <= rho <= 1:
        raise ValueError("Correlation must be in [-1, 1]")
    propagated = hypot(a + rho * b, sqrt(1 - rho**2) * b)
    return {"status": "PROPAGATED", "standard_uncertainty": number(propagated),
            "basis": "First-order propagation of the supplied correlated uncertainties."}


def compare(row, catalog, kind):
    fields(row, "id", "operation", "left", "right", "correlation")
    identifier(row["id"])
    a, ua = operand(row["left"], catalog)
    b, ub = operand(row["right"], catalog)
    left, right = row["left"], row["right"]
    if left["basis"] != right["basis"] or left["unit"] != right["unit"]:
        raise ValueError("Comparison requires the same unit and reference basis")
    operation = row["operation"]
    if kind == "kinetic_analysis" and (operation != "ratio" or a < 0 or b <= 0 or left["unit"] not in RATE_UNITS):
        raise ValueError("Rate comparison requires comparable rate units and a positive reference rate")
    correlation = row["correlation"]
    if correlation is not None and not -1 <= number(correlation) <= 1:
        raise ValueError("Correlation must be in [-1, 1]")
    if operation == "difference":
        result, unit = a - b, "percentage-point" if left["unit"] == "%" else left["unit"]
        contributions = (ua, -ub if ub is not None else None)
        interpretation = f"Reported {left['label']} minus {right['label']} on the declared common basis."
    elif operation == "ratio":
        if b == 0:
            raise ValueError("Comparison ratio requires a nonzero divisor")
        result, unit = a / b, "1"
        contributions = (ua / b if ua is not None else None,
                         -result * (ub / b) if ub is not None else None)
        interpretation = f"Reported {left['label']} divided by {right['label']} on the declared common basis."
    else:
        raise ValueError("Unknown comparison operation")
    return {"id": row["id"], "operation": operation, "value": number(result), "unit": unit,
            "basis": left["basis"], "operands": {"left": left, "right": right},
            "interpretation": interpretation,
            "uncertainty": contrast_uncertainty(*contributions, correlation)}


def report(packet, kind):
    doc = fields(packet["source"], "schema", "kind", "context", "references", "comparisons", "limitations")
    if doc["schema"] != SCHEMA or doc["kind"] != kind:
        raise ValueError("Analysis packet schema or Specialist kind differs")
    context = string(doc["context"])
    limitations = strings(doc["limitations"])
    if not limitations:
        raise ValueError("State the limits of the reported comparison")
    catalog = references(doc)
    if any(packet["source_hashes"].get(row["file"]) != row["sha256"] for row in catalog):
        raise Blocked("Analysis source hashes differ from the admitted artifacts")
    if not isinstance(doc["comparisons"], list) or not 1 <= len(doc["comparisons"]) <= 24:
        raise Blocked("Analysis needs completed, comparable numerical inputs")
    results = [compare(row, catalog, kind) for row in doc["comparisons"]]
    if len({item["id"] for item in results}) != len(results):
        raise ValueError("Duplicate analysis comparison identity")
    return {"analysis_validation_status": "VALIDATED_COMPARISON", "input_sha256": sha256_json(doc),
            "source_hashes": packet["source_hashes"], "provenance": catalog, "context": context,
            "method": "Bounded arithmetic on like-unit, like-basis reported values",
            "findings": results, "limitations": [
                *limitations, "Study validity, mechanism attribution, and production qualification are unassessed."]}

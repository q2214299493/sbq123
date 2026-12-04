"""Sample and acquisition admission for experimental Research Case evidence."""
import re


from sbq123.common.artifacts.artifact_io import require_sha256, sha256_bytes
from sbq123.common.evidence.trust import approved
from .contracts import Blocked, decode, fields, identifier, string

EXPERIMENTAL = "experimental_characterization"
MODALITIES = frozenset(("xrd", "hrtem", "stem", "haadf_stem", "stem_eds", "particle_size", "xps", "xafs", "raman", "ftir", "saed", "bet", "composition"))
REPRESENTATIONS = frozenset(("instrument_data", "published_figure", "reviewed_measurement"))
MAX_ARTIFACT_BYTES = 16 * 1024 * 1024
PLACEHOLDERS = frozenset(('unknown', 'unavailable', 'n/a', 'none', 'tbd'))


def known(value, label):
    value = string(value).strip()
    if value.casefold() in PLACEHOLDERS:
        raise Blocked("Missing verified " + label)
    return value


def specimen_identity(specimen):
    if not isinstance(specimen, dict):
        raise ValueError("Expected a specimen identity")
    optional = specimen.keys() & {"publication_identity", "batch_id"}
    fields(specimen, "sample_id", "precursors", "state", "treatments", *optional)
    for key in ("sample_id", "state"):
        known(specimen[key], "specimen field: " + key)
    if "publication_identity" in specimen:
        publication = fields(specimen["publication_identity"], "doi", "sample_label")
        if not re.fullmatch(r"10\.\d{4,9}/[^\s]+", string(publication["doi"])):
            raise ValueError("Publication identity requires a bare DOI")
        known(publication["sample_label"], "publication sample label")
    if specimen.get("batch_id") is not None:
        known(specimen["batch_id"], "specimen field: batch_id")
    elif "publication_identity" not in specimen:
        raise Blocked("Missing verified specimen field: batch_id")
    precursors, treatments = specimen["precursors"], specimen["treatments"]
    if not isinstance(precursors, list) or not 1 <= len(precursors) <= 16:
        raise ValueError("Declare one or more precursor identities, including an explicit as-received reference if applicable")
    for precursor in precursors:
        if string(precursor).strip().casefold() in PLACEHOLDERS:
            raise Blocked("Missing verified precursor identity")
    if not isinstance(treatments, list) or len(treatments) > 16:
        raise ValueError("Declare the ordered treatment history")
    operations = []
    for treatment in treatments:
        fields(treatment, "operation", "conditions")
        operations.append(identifier(treatment["operation"]).lower())
        if string(treatment["conditions"]).strip().casefold() in PLACEHOLDERS:
            raise Blocked("Missing treatment conditions: " + treatment["operation"])
    for operation, stem in (("reduction", "reduc"), ("annealing", "anneal")):
        if stem in specimen["state"].lower() and not any(op.startswith(stem) for op in operations):
            raise Blocked("Missing " + operation + " conditions for the stated specimen state")
    return specimen


def artifact_ref(ref):
    fields(ref, "file", "sha256", "origin")
    string(ref["file"])
    string(ref["origin"])
    require_sha256(ref["sha256"], label="experimental artifact")
    return ref


def checked_bytes(path, expected, limit=MAX_ARTIFACT_BYTES):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise Blocked("Experimental artifact exceeds the byte limit: " + path.name)
    if sha256_bytes(raw) != expected:
        raise Blocked("Experimental artifact hash changed: " + path.name)
    return raw


def inventory(resolve_path, experiment):
    fields(experiment, "specimen", "inventory")
    specimen_identity(experiment["specimen"])
    ref = artifact_ref(experiment["inventory"])
    if not approved("experimental_inventory", ref["sha256"]):
        raise Blocked("Experimental inventory lacks a separate operator review")
    raw = checked_bytes(resolve_path(ref["file"]), ref["sha256"], 256 * 1024)
    book = fields(decode(raw), "schema", "acquisitions")
    if book["schema"] != "sbq123-experimental-inventory/1" or not isinstance(book["acquisitions"], dict):
        raise ValueError("Expected a reviewed experimental acquisition inventory")
    if len(book["acquisitions"]) > 128:
        raise ValueError("Experimental inventory exceeds the acquisition limit")
    seen = {}
    for key, row in book["acquisitions"].items():
        identifier(key)
        optional = ["comparison"] if isinstance(row, dict) and "comparison" in row else []
        fields(row, "specimen", "modality", "representation", "artifact", "relationship", "review", *optional)
        specimen_identity(row["specimen"])
        if row["modality"] not in MODALITIES or row["representation"] not in REPRESENTATIONS:
            raise ValueError("Unknown experimental modality or representation")
        if row["relationship"] not in ("measured_on", "reference_only"):
            raise ValueError("Unknown evidence-to-specimen relationship")
        review = fields(row["review"], "reviewer", "source_locator")
        known(review["reviewer"], "acquisition reviewer")
        locator = known(review["source_locator"], "acquisition source locator")
        publication = row["specimen"].get("publication_identity")
        if publication:
            doi_url = "https://doi.org/" + publication["doi"].lower()
            if doi_url not in locator.lower().split() or len(locator.split()) < 2:
                raise Blocked("Publication specimen needs a DOI and acquisition locator in the reviewed inventory")
        if optional:
            context = row["comparison"]
            if not isinstance(context, dict):
                raise ValueError("Expected a reviewed comparison scope")
            fields(context, "scope", *(context.keys() & {"material", "phase", "morphology", "feature"}))
            for value in context.values():
                known(value, "comparison description")
        artifact = artifact_ref(row["artifact"])
        if seen.setdefault(artifact["sha256"], row["specimen"]) != row["specimen"]:
            raise Blocked("One experimental artifact is assigned to conflicting specimen identities")
    return book["acquisitions"]


def admit(case, ids):
    if not isinstance(ids, list) or not 1 <= len(ids) <= 32:
        raise ValueError("Expected 1–32 experimental acquisition IDs")
    book = inventory(case.source_path, case.experiment)
    ids = [identifier(key) for key in ids]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate characterization ID")
    rows = []
    for key in ids:
        row = book.get(key)
        if row is None:
            raise Blocked("Characterization is absent from the reviewed acquisition inventory: " + key)
        if row["specimen"] != case.experiment["specimen"] or row["relationship"] != "measured_on":
            raise Blocked("Characterization does not belong to the exact specimen, batch and treatment: " + key)
        ref = row["artifact"]
        raw = checked_bytes(case.source_path(ref["file"]), ref["sha256"])
        rows.append((dict(row, id=key), raw))
    return rows


def relation(left, right):
    if left is None or right is None:
        return "unknown"
    return "same" if left == right else "distinct"


def assess_relationship(left, right, left_constraints, right_constraints, *, shared_inventory, exploratory=False):
    """Compare independently admitted acquisitions. Measurements never establish identity."""
    a, b = left["specimen"], right["specimen"]
    ap, bp = (s.get("publication_identity", {}) for s in (a, b))
    publication_source = relation(ap.get("doi", "").lower() or None, bp.get("doi", "").lower() or None)
    origins = [item["artifact"]["origin"] for item in (left, right)]
    doi_locators = [re.match(r"https://doi\.org/(10\.\d{4,9}/\S+)(?:\s|$)", item["review"]["source_locator"], re.I)
                    for item in (left, right)]
    source = publication_source
    if all(doi_locators):
        source = relation(*(match[1].lower() for match in doi_locators))
    elif origins[0] == origins[1] and origins[0].startswith("https://"):
        source = "same"
    same_bytes = left["artifact"]["sha256"] == right["artifact"]["sha256"]
    if publication_source == "same" and (shared_inventory or not exploratory):
        specimen = relation(ap["sample_label"], bp["sample_label"])
    elif shared_inventory:
        specimen = relation(a["sample_id"], b["sample_id"])
    else:
        specimen = "unknown"
    batch = (relation(a.get("batch_id"), b.get("batch_id"))
             if shared_inventory or (publication_source == "same" and not exploratory) else "unknown")
    treatment = relation(*[(item["state"], item["treatments"]) if item["state"] is not None else None
                           for item in (a, b)])
    precursors = relation(a["precursors"], b["precursors"])
    ca, cb = (entry.get("comparison", {}) for entry in (left, right))
    scope = ca.get("scope") if ca.get("scope") == cb.get("scope") else None
    material = relation(ca.get("material"), cb.get("material")) if scope else "unknown"
    claims = dict(same_source=source, same_specimen=specimen, same_batch=batch,
                  same_treatment=treatment, same_material=material, same_precursors=precursors)
    basis = "reviewed acquisition provenance"
    if exploratory:
        basis = "declared hash-bound specimen linkage" if shared_inventory else "declared exploratory metadata"
    supported = [dict(claim=key, basis=basis)
                 for key, value in claims.items() if value == "same"]
    conflicts = [dict(claim=key, basis=basis)
                 for key in ("same_specimen", "same_batch", "same_treatment", "same_precursors", "same_material")
                 if claims[key] == "distinct"]
    if same_bytes:
        supported.append(dict(claim="same_artifact_bytes", basis="raw artifact SHA-256"))
    features = []
    if scope:
        for key in ("phase", "morphology"):
            comparison = relation(ca.get(key), cb.get(key))
            if comparison != "unknown":
                features.append((comparison, dict(claim=key, basis="scope-matched reviewed characterization",
                                                   left=ca[key], right=cb[key])))
        feature = ca.get("feature")
        if feature and feature == cb.get("feature") and not same_bytes:
            spacing_kinds = {"diffraction_spacing", "fringe_spacing", "interplanar_spacing"}
            x, y = [[item for item in group if item["kind"] in spacing_kinds and item["units"] == "A"]
                    for group in (left_constraints, right_constraints)]
            if len(x) == len(y) == 1 and min(x[0]["uncertainty"], y[0]["uncertainty"]) > 0:
                first, second = x[0], y[0]
                limit = 2 * (first["uncertainty"] + second["uncertainty"])
                compatible = abs(first["value"] - second["value"]) <= limit
                features.append(("same" if compatible else "distinct", dict(
                    claim="indexed_spacing", basis="compared within twice the sum of stated uncertainties",
                    feature=feature, left=first["value"], right=second["value"], unit="A", tolerance=limit,
                    measurement_sha256=[first["measurement_sha256"], second["measurement_sha256"]])))
    supported.extend(evidence for comparison, evidence in features if comparison == "same")
    structural_conflicts = [evidence for comparison, evidence in features if comparison == "distinct"]
    conflicts.extend(structural_conflicts)
    claims["structural_compatibility"] = "distinct" if structural_conflicts else "same" if features else "unknown"
    missing = [key for key, value in claims.items() if value == "unknown"]
    if conflicts:
        outcome, action = "CONFLICTED", "Keep separate evidence subsets and resolve listed contradictions"
    elif specimen == "same" and treatment == "same":
        outcome, action = "COMPATIBLE", "Use only measured constraints applicable to this specimen and model scope"
    else:
        outcome, action = "UNCERTAIN", "Retain separate exploratory candidates pending documented cross-acquisition identity"
    return dict(outcome=outcome, claims=claims, supporting_evidence=supported, contradictory_evidence=conflicts,
                missing_information=missing, uncertainty="unresolved: " + ", ".join(missing) if missing else "reviewed scope only",
                model_scope=scope or "specimen-level provenance only", recommended_next_action=action)

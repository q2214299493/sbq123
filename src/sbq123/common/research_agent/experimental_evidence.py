"""Sample and acquisition admission for experimental Research Case evidence."""

from sbq123.common.artifacts.artifact_io import require_sha256, sha256_bytes
from sbq123.common.evidence.trust import approved
from .contracts import Blocked, decode, fields, identifier, string

EXPERIMENTAL = "experimental_characterization"
MODALITIES = frozenset(("xrd", "hrtem", "stem_eds", "particle_size", "xps", "xafs", "raman", "ftir", "saed", "bet", "composition"))
REPRESENTATIONS = frozenset(("instrument_data", "published_figure", "reviewed_measurement"))
MAX_ARTIFACT_BYTES = 16 * 1024 * 1024
PLACEHOLDERS = frozenset(('unknown', 'unavailable', 'n/a', 'none', 'tbd'))


def specimen_identity(specimen):
    fields(specimen, "sample_id", "batch_id", "precursors", "state", "treatments")
    for key in ("sample_id", "batch_id", "state"):
        if string(specimen[key]).strip().casefold() in PLACEHOLDERS:
            raise Blocked("Missing verified specimen field: " + key)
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
        fields(row, "specimen", "modality", "representation", "artifact", "relationship", "review")
        specimen_identity(row["specimen"])
        if row["modality"] not in MODALITIES or row["representation"] not in REPRESENTATIONS:
            raise ValueError("Unknown experimental modality or representation")
        if row["relationship"] not in ("measured_on", "reference_only"):
            raise ValueError("Unknown evidence-to-specimen relationship")
        review = fields(row["review"], "reviewer", "source_locator")
        string(review["reviewer"])
        string(review["source_locator"])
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

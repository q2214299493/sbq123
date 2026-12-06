"""Task-scoped, read-only operations for the three Research Agent Specialists."""
import base64
import math
import os
import sys
import threading
import time

from jsonschema.exceptions import ValidationError

from sbq123.common.artifacts.artifact_io import canonical_json, sha256_bytes, sha256_json
from . import analytical_comparison
from .contracts import Blocked, decode, fields, identifier, string
from .planning_contract import assess, ids

MAX_MESSAGE = 1024 * 1024
MAX_SOURCE_BYTES = 256 * 1024
OPERATIONS = {
    "adsorption": ["compatible clean-slab, adsorbate and molecular reference inputs",
                   "owning module input review and independent execution authorization"],
    "transition_state": ["atom-mapped relaxed endpoints with a confirmed reaction event",
                         "path and geometry review, current Execution Gate decision"],
    "activation": ["relaxed reference structures and an independently reviewed activation observable"],
    "charge_transfer": ["compatible converged charge densities and reference grids",
                        "reviewed partitioning convention and charge conservation checks"],
}
CAPABILITIES = {
    "review_evidence": "evidence_review",
    "compare_mechanisms": "evidence_review",
    "review_geometry": "geometry_review",
    "prepare_atomistic": "atomistic_plan",
    "review_kinetics": "kinetic_readiness",
    **analytical_comparison.METHODS,
}
SOURCE_METHODS = {"review_geometry", "review_kinetics", *analytical_comparison.METHODS}
FAILURES = {
    "transient_tool_failure": "retry",
    "invalid_input": "revise_task",
    "missing_evidence": "request_information",
    "invalid_output": "revise_task",
    "scientific_rejection": "replace_task",
    "authorization_rejection": "await_authorization",
    "resource_exhaustion": "revise_plan",
    "timeout": "revise_plan",
    "conflicting_results": "revise_plan",
    "interrupted": "retry",
    "cancelled": "keep_history",
}


class SpecialistFailure(Blocked):
    def __init__(self, category, reason):
        super().__init__(reason)
        self.category = category


def dispatch_inputs(method, value):
    """Director input contract. Source selectors reference admitted evidence, never host paths."""
    if not isinstance(value, dict):
        raise ValueError("Expected Specialist inputs object")
    optional = {
        "review_geometry": ("source",),
        "review_evidence": ("source", "focus"),
        "compare_mechanisms": ("source", "focus"),
        "prepare_atomistic": ("operation",),
        "review_kinetics": ("source",),
        **dict.fromkeys(analytical_comparison.METHODS, ("source",)),
    }.get(method, ())
    fields(value, *(key for key in optional if key in value))
    if "source" in value:
        fields(value["source"], "evidence", "artifact")
        identifier(value["source"]["evidence"])
        index = value["source"]["artifact"]
        if type(index) is not int or not 1 <= index <= 32:
            raise ValueError("Expected a one-based registered artifact index")
    if "focus" in value:
        ids(value["focus"], value["focus"])
    if "operation" in value and value["operation"] not in OPERATIONS:
        raise ValueError("Unknown atomistic planning operation")
    return value


def source_bytes(case, observation, name):
    if name not in {ref["file"] for ref in observation.get("sources", [])}:
        raise SpecialistFailure("authorization_rejection", "Source is outside this task's admitted evidence")
    digest = next(ref["sha256"] for ref in observation["sources"] if ref["file"] == name)
    with case.source_path(name).open("rb") as source:
        raw = source.read(MAX_SOURCE_BYTES + 1)
    if len(raw) > MAX_SOURCE_BYTES:
        raise SpecialistFailure("resource_exhaustion", "Specialist source exceeds the 256 KiB file limit")
    if sha256_bytes(raw) != digest:
        raise SpecialistFailure("missing_evidence", "Selected source changed after verification")
    return raw


def selected_source(case, observations, method, inputs):
    selector = inputs.get("source")
    if not selector:
        if method in SOURCE_METHODS:
            raise SpecialistFailure("missing_evidence", "Declare a source from this task's admitted evidence")
        return None, {}
    if selector["evidence"] not in observations:
        raise SpecialistFailure("authorization_rejection", "Source evidence is outside the task's scope")
    observation = observations[selector["evidence"]]
    index = selector["artifact"]
    available = observation.get("sources", [])
    if index > len(available):
        raise SpecialistFailure("authorization_rejection", "Unregistered artifact for the selected evidence")
    name = available[index - 1]["file"]
    raw = source_bytes(case, observation, name)
    doc = decode(raw)
    sources = {name: sha256_bytes(raw)}
    if method in analytical_comparison.METHODS:
        for entry in analytical_comparison.references(doc):
            ref = entry["file"]
            if ref == name or sha256_bytes(source_bytes(case, observation, ref)) != entry["sha256"]:
                raise SpecialistFailure("missing_evidence", "Analysis reference is not independently bound")
            sources[ref] = entry["sha256"]
    if method != "review_geometry":
        return doc, sources
    fields(doc, "schema", "row", "sources")
    if doc["schema"] != "structure-assessment/1" or not isinstance(doc["sources"], dict):
        raise ValueError("Expected a scoped structure-assessment packet")
    row = doc["row"]
    if not isinstance(row, dict):
        raise ValueError("Expected a structure-assessment row")
    for key in ("id", "structure", "format", "pbc", "motif", "questions", "representation",
                "structure_kind", "adsorbate", "support", "minimum_separation_A"):
        if key not in row:
            raise ValueError("Structure assessment needs " + key)
    names = {row[k] for k in ("structure", "reference", "site_manifest", "adsmind_metadata") if k in row}
    names.update(related["source"] for related in row.get("evidence", []) if related.get("source") is not None)
    if set(doc["sources"]) != names or not 1 <= len(names) <= 8:
        raise ValueError("Scope must bind precisely the structure assessment inputs")
    encoded = {}
    for name, path in doc["sources"].items():
        identifier(name)
        data = source_bytes(case, observation, path)
        encoded[name] = base64.b64encode(data).decode("ascii")
        sources[path] = sha256_bytes(data)
    return {"row": row, "sources": encoded}, sources


def geometry(source):
    from .construction_geometry import activate_construction_runtime
    from .structure_assessment import assess_row

    activate_construction_runtime()
    row = source["row"]
    data = {key: base64.b64decode(raw, validate=True) for key, raw in source["sources"].items()}
    _, report = assess_row(row, data)
    measure = report["geometry"]
    return {key: report[key] for key in ("id", "motif", "structure_sha256", "disposition", "dimensions", "reasons")} | {
        "atom_count": len(report["index_map"]),
        "minimum_adsorbate_lattice_A": measure["minimum_adsorbate_lattice_A"],
        "mapped_reference": measure["reference_mapping"],
        "overlap_count": len(measure["overlaps"]),
        "angles": measure["angles"],
    }


def mechanism(packet):
    source = packet["source"]
    references = []
    if source is not None:
        from sbq123.common.compat import activate

        activate("mkm")
        from sbq123.common.workflow.catalysis_retrieval.records import (
            DEFAULT_SOURCES, load_source_config, validate_records,
        )

        fields(source, "records")
        records = source["records"]
        if not isinstance(records, list) or not 1 <= len(records) <= 16:
            raise ValueError("Supply one to sixteen curated retrieval records")
        errors = validate_records(records, load_source_config(DEFAULT_SOURCES))
        if errors:
            raise SpecialistFailure("invalid_input", "Literature source records failed whitelist validation")
        references = [sha256_json(record) for record in records]
    observations = packet["observations"]
    if not observations and not references:
        raise SpecialistFailure("missing_evidence", "No scoped evidence was assigned")
    scopes = sorted({name for observation in observations for name in observation["findings"]})
    return {"assessments": {name: assess(observations, name) for name in scopes},
            "observations": [observation["id"] for observation in observations],
            "retrieval_record_sha256": references}


def preparation(packet):
    operation = packet["inputs"].get("operation", "adsorption")
    reviewed = {
        key: dependency["data"]["structure_sha256"]
        for key, dependency in packet["dependencies"].items()
        if dependency["kind"] == "geometry_review"
    }
    if not reviewed:
        raise SpecialistFailure("missing_evidence", "Preparation needs a direct geometry review handoff")
    return {"operation": operation, "geometry_inputs": reviewed, "required_before_execution": OPERATIONS[operation],
            "production_status": "AWAITING_APPROVAL"}


def kinetics(source):
    from sbq123.common.evidence.kinetic_data.reaction_intake import report

    review = report([source], "kinetic_handoff")
    return {name: review[name] for name in ("reaction_id", "operation", "inputs_complete", "unresolved_fields",
                                            "warnings", "mkm_status", "execution_authorized")} | {
        "fields": {name: {k: item[k] for k in ("evidence_status", "usable", "reasons")}
                   for name, item in review["fields"].items()},
    }


def execute(packet):
    kind = CAPABILITIES[packet["method"]]
    handlers = {
        "geometry_review": lambda: geometry(packet["source"]),
        "evidence_review": lambda: mechanism(packet),
        "atomistic_plan": lambda: preparation(packet),
        "kinetic_readiness": lambda: kinetics(packet["source"]),
    }
    try:
        data = (analytical_comparison.report(packet, kind) if packet["method"] in analytical_comparison.METHODS
                else handlers[kind]())
        return {"binding": packet["binding"], "kind": kind, "data": data}
    except SpecialistFailure as exc:
        return failure(packet, exc.category, str(exc))
    except (ValidationError, ValueError, KeyError, TypeError) as exc:
        return failure(packet, "invalid_input", str(exc))
    except Blocked as exc:
        return failure(packet, "missing_evidence", str(exc))
    except (ModuleNotFoundError, MemoryError) as exc:
        return failure(packet, "resource_exhaustion", str(exc))
    except OSError as exc:
        return failure(packet, "transient_tool_failure", str(exc))


def failure(packet, category, reason):
    return {"binding": packet["binding"], "failure": category, "reason": reason[:1500] or category}


def validate(packet, response):
    """Validate the worker envelope, then return its disposition and any verified data."""
    kind = CAPABILITIES[packet["method"]]
    if not isinstance(response, dict) or response.get("binding") != packet["binding"]:
        raise ValueError("Worker result belongs to a different execution")
    timing = response.get("worker_window")
    if timing is not None:
        fields(timing, "start_epoch", "end_epoch")
        start, end = timing["start_epoch"], timing["end_epoch"]
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in (start, end)) or not 0 < start <= end:
            raise ValueError("Invalid local worker time window")
        response = {key: value for key, value in response.items() if key != "worker_window"}
    if "failure" in response:
        fields(response, "binding", "failure", "reason")
        if response["failure"] not in FAILURES:
            raise ValueError("Unknown Specialist failure")
        return response["failure"], string(response["reason"]), None
    fields(response, "binding", "kind", "data")
    if response["kind"] != kind:
        raise ValueError("Specialist result kind differs from the capability")
    data = response["data"]
    if packet["method"] in analytical_comparison.METHODS:
        try:
            expected = analytical_comparison.report(packet, kind)
        except Blocked as exc:
            raise ValueError("An insufficient packet cannot produce analytical findings") from exc
        if sha256_json(data) != sha256_json(expected):
            raise ValueError("Analytical output differs from the source-bound comparison")
        return None, None, data
    validators = {"geometry_review": validate_geometry, "evidence_review": validate_evidence,
                  "atomistic_plan": validate_plan, "kinetic_readiness": validate_kinetics}
    category, reason = validators[kind](packet, data) or (None, None)
    return category, reason, data


def validate_geometry(packet, data):
    fields(data, "id", "motif", "structure_sha256", "disposition", "dimensions", "reasons",
           "atom_count", "minimum_adsorbate_lattice_A", "mapped_reference", "overlap_count", "angles")
    row = packet["source"]["row"]
    raw = base64.b64decode(packet["source"]["sources"][row["structure"]], validate=True)
    if (data["id"] != row["id"] or data["motif"] != row["motif"] or data["structure_sha256"] != sha256_bytes(raw)
            or data["disposition"] not in {"rejected", "caution", "recommended_for_review"}
            or type(data["atom_count"]) is not int or data["atom_count"] <= 0
            or type(data["overlap_count"]) is not int or data["overlap_count"] < 0
            or (data["disposition"] == "rejected") != (data["overlap_count"] > 0)):
        raise ValueError("Invalid owning geometry report")
    distance = data["minimum_adsorbate_lattice_A"]
    if distance is not None and (type(distance) not in (float, int) or not math.isfinite(distance) or distance < 0):
        raise ValueError("Invalid adsorbate separation")
    for name in ("reasons", "angles"):
        if not isinstance(data[name], list):
            raise ValueError("Invalid geometry report field: " + name)
    fields(data["dimensions"], "structural_validity", "geometric_accessibility", "literature_support",
           "existing_calculation_support", "scientific_uncertainty", "computational_readiness")
    if not isinstance(data["dimensions"]["scientific_uncertainty"], list):
        raise ValueError("Invalid geometry uncertainty")
    if data["disposition"] == "rejected":
        return "scientific_rejection", "Owning geometry review rejected the coordinates"


def validate_evidence(packet, data):
    fields(data, "assessments", "observations", "retrieval_record_sha256")
    observations = packet["observations"]
    scopes = {name for obs in observations for name in obs["findings"]}
    if (data["observations"] != [obs["id"] for obs in observations]
            or data["assessments"] != {name: assess(observations, name) for name in scopes}
            or data["retrieval_record_sha256"] !=
            [sha256_json(record) for record in (packet["source"] or {}).get("records", [])]):
        raise ValueError("Evidence review returned unbound findings")
    if any(row["status"] == "conflict" for row in data["assessments"].values()):
        return "conflicting_results", "Scoped evidence contains conflicting findings"


def validate_plan(packet, data):
    if data != preparation(packet):
        raise ValueError("Preparation plan is incompatible with the validated geometry or approval boundary")


def validate_kinetics(packet, data):
    fields(data, "reaction_id", "operation", "inputs_complete", "unresolved_fields", "warnings",
           "mkm_status", "execution_authorized", "fields")
    if (data["reaction_id"] != packet["source"]["reaction_id"] or data["operation"] != "kinetic_handoff"
            or data["execution_authorized"] is not False or type(data["inputs_complete"]) is not bool
            or data["inputs_complete"] != (not data["unresolved_fields"])
            or not isinstance(data["fields"], dict) or not data["fields"]
            or not isinstance(data["unresolved_fields"], list)
            or not set(data["unresolved_fields"]) <= data["fields"].keys()
            or data["mkm_status"] != ("requires_existing_kinetic_contract" if data["inputs_complete"] else "blocked")):
        raise ValueError("Invalid kinetic readiness report")
    for field in data["fields"].values():
        fields(field, "evidence_status", "usable", "reasons")
        if type(field["usable"]) is not bool or not isinstance(field["reasons"], list):
            raise ValueError("Invalid kinetic evidence field")
    if any("Conflicting" in reason for row in data["fields"].values() for reason in row["reasons"]):
        return "conflicting_results", "Kinetic intake contains conflicting values"


def main():
    # The worker has no session DB, no writer and no arbitrary executable entry point.
    # Its own deadline also bounds orphaned workers after a Director process exits.
    remaining = float(sys.argv[1]) - time.time()
    if remaining <= 0:
        return 124
    watchdog = threading.Timer(remaining, os._exit, args=(124,))
    watchdog.daemon = True
    watchdog.start()
    raw = sys.stdin.buffer.read(MAX_MESSAGE + 1)
    if len(raw) > MAX_MESSAGE:
        return 1
    start = time.time()
    result = execute(decode(raw))
    result["worker_window"] = {"start_epoch": start, "end_epoch": time.time()}
    payload = canonical_json(result)
    if len(payload) > MAX_MESSAGE:
        return 1
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

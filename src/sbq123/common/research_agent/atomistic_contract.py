"""Host-owned inputs and evidence checks for the bounded atomistic assignment."""
import json
from importlib.resources import files
from pathlib import Path

from jsonschema import Draft202012Validator
from sbq123.common.artifacts.artifact_io import require_sha256, sha256_bytes
from .contracts import Blocked, decode, fields, identifier, string
from .tools import bounded_bytes

SCHEMA = json.loads(files("sbq123.common").joinpath("resources/research_agent/catalyst-model-spec-v1.json").read_bytes())
MODEL_FIELDS = tuple(SCHEMA["properties"]["model"]["required"])
VALIDATOR = Draft202012Validator(SCHEMA)


def assignment(path, digest, state, task, *, construction=False):
    raw = bounded_bytes(path)
    if sha256_bytes(raw) != require_sha256(digest, label="director assignment"):
        raise Blocked("Assignment digest differs from the Director binding")
    doc = fields(decode(raw), "version", "session_id", "task", "fingerprint", "sources", "cards", "recipe")
    version = "atomistic-construction/1" if construction else "atomistic-assignment/1"
    if (doc["version"] != version or doc["session_id"] != state["session_id"]
            or doc["task"] != task or doc["fingerprint"] != state["tasks"][task]["fingerprint"]):
        raise Blocked("Assignment belongs to different research work")
    for name in ("sources", "cards"):
        if not isinstance(doc[name], dict) or not 1 <= len(doc[name]) <= 32:
            raise ValueError("Expected a bounded assignment catalog")
    for key, source in doc["sources"].items():
        identifier(key)
        fields(source, "path", "sha256")
        string(source["path"])
        require_sha256(source["sha256"], label=key)
    if construction:
        from .construction import validate_catalog
        validate_catalog(doc)
        return doc
    for key, card in doc["cards"].items():
        identifier(key)
        fields(card, "source", "claims", "note", "polarity")
        if identifier(card["source"]) not in doc["sources"] or card["polarity"] not in ("support", "contradict"):
            raise ValueError("Invalid evidence card source or polarity")
        string(card["note"])
        if not isinstance(card["claims"], dict) or not card["claims"].keys() <= set(MODEL_FIELDS):
            raise ValueError("Unknown evidence field")
        for value in card["claims"].values():
            string(value)
    recipe = fields(doc["recipe"], "slab", "plan", "surface_family")
    for key in ("slab", "plan"):
        if identifier(recipe[key]) not in doc["sources"]:
            raise ValueError("Unregistered recipe input")
    identifier(recipe["surface_family"])
    return doc


def source_bytes(root, ref):
    name = Path(ref["path"])
    if name.is_absolute() or name.drive or ".." in name.parts:
        raise ValueError("Expected a contained assignment source")
    path = (root / name).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("Source escapes assignment directory")
    with path.open("rb") as stream:
        data = stream.read(2_000_001)
    if len(data) > 2_000_000 or sha256_bytes(data) != ref["sha256"]:
        raise Blocked("Missing or changed assigned evidence: " + name.name)
    return data


def unresolved_fields(model, cards, seen):
    unresolved = set()
    for name, claim in model.items():
        status, value, basis = claim["status"], claim["value"], claim["basis"]
        if not set(basis) <= seen:
            raise ValueError("Unregistered claim citation")
        if status == "documented":
            if not basis or not all(cards[k]["polarity"] == "support" and cards[k]["claims"].get(name) == value
                                    and value is not None for k in basis):
                raise ValueError("Undocumented field value: " + name)
            if any(name in c["claims"] and (c["polarity"] == "contradict" or c["claims"][name] != value)
                   for c in cards.values()):
                raise ValueError("Conflicting field requires a qualified hypothesis: " + name)
        else:
            unresolved.add(name)
            if status == "unknown" and (value is not None or basis):
                raise ValueError("Unknown field requires null and empty basis")
            if status == "hypothesis" and (value is None or not basis):
                raise ValueError("A hypothesis needs its rationale and evidence basis")
    return unresolved


def validate_spec(spec, cards, seen, candidates):
    error = next(VALIDATOR.iter_errors(spec), None)
    if error:
        raise ValueError("Invalid CatalystModelSpec at " + "/".join(map(str, error.absolute_path)) + ": " + error.message[:180])
    if seen != set(cards):
        raise ValueError("Read the assigned evidence before returning the specification")
    for side, field in (("support", "supporting_evidence"), ("contradict", "contradicting_evidence")):
        if set(spec[field]) != {key for key, card in cards.items() if card["polarity"] == side}:
            raise ValueError("Preserve all assigned " + side + " evidence")
    unresolved = unresolved_fields(spec["model"], cards, seen)
    if set(spec["unresolved_fields"]) != unresolved:
        raise ValueError("List every unknown or hypothetical model field")
    for name in ("catalyst_identity", "crystal_structure_reference", "structure_provenance", "adsorbates", "calculation_purpose"):
        if spec["model"][name]["status"] != "documented":
            raise ValueError("Missing required model provenance or scope: " + name)
    rows = spec["candidate_models"]
    if not candidates or len(rows) != len(candidates) or {r["id"] for r in rows} != set(candidates):
        raise ValueError("Compare all and only the host-validated candidates")

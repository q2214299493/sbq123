"""The case manifest is the authority for reads. Tool arguments carry IDs only."""
from pathlib import Path

from sbq123.common.artifacts.artifact_io import require_sha256, sha256_bytes, sha256_file
from .contracts import Blocked, decode, fields, identifier, string

from .experimental_evidence import EXPERIMENTAL, admit, artifact_ref, specimen_identity
from .planning_contract import CATEGORIES, findings, planning_case

MAX_BYTES = 65536
SCOPED = "scoped_research"
TOOLS = {"list": "List registered evidence IDs; arguments {}.",
         "read": "Read one registered document; arguments {\"id\": \"...\"}."}


def bounded_bytes(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Document exceeds the size limit")
    return data


class Case:
    def __init__(self, filename):
        self.path = Path(filename).resolve(strict=True)
        raw = bounded_bytes(self.path)
        self.digest = sha256_bytes(raw)
        case = decode(raw)
        adaptive = isinstance(case, dict) and "planning" in case
        self.kind = case.get("kind") if isinstance(case, dict) else None
        scoped = self.kind == SCOPED
        optional = (["planning"] if adaptive else []) + (["question"] if scoped else [])
        experimental = scoped and isinstance(case, dict) and "experiment" in case
        director = scoped and "director_budget" in case
        fields(case, "kind", "goal", "tasks", "evidence", *optional,
               *(["experiment"] if experimental else []), *(["director_budget"] if director else []),
               *(["reasoning"] if director and "reasoning" in case else []))
        self.director_budget = None
        if director:
            from .director_plan import budget
            self.director_budget = budget(case["director_budget"])
        self.experiment = case.get("experiment")
        if experimental:
            fields(self.experiment, "specimen", "inventory")
            specimen_identity(self.experiment["specimen"])
            artifact_ref(self.experiment["inventory"])
        if self.kind != "synthetic" and not (scoped and adaptive):
            raise ValueError("Expected a synthetic case or adaptive scoped research")
        self.question = string(case["question"]) if scoped else None
        self.goal = string(case["goal"])
        if not isinstance(case["tasks"], dict) or not (0 if director else 1) <= len(case["tasks"]) <= 64:
            raise ValueError("Invalid task catalog")
        self.tasks = {identifier(k): string(v) for k, v in case["tasks"].items()}
        if not isinstance(case["evidence"], dict) or not (0 if adaptive else 1) <= len(case["evidence"]) <= 64:
            raise ValueError("Invalid evidence catalog")
        self.entries = case["evidence"]
        self.planning = planning_case(case["planning"], self.tasks, self.entries) if adaptive else None
        self.reasoning = None
        if "reasoning" in case:
            from .reasoning import manifest
            self.reasoning = manifest(case["reasoning"], self.planning["requirements"])
        for key, entry in self.entries.items():
            identifier(key)
            fields(entry, "file", "sha256")
            name = string(entry["file"])
            if not all(part and part not in (".", "..") and
                       all(c.isascii() and (c.isalnum() or c in "._-") for c in part)
                       for part in name.split("/")):
                raise ValueError("Invalid relative evidence path")
            require_sha256(entry["sha256"], label="evidence")

    def execute(self, request, visible=None):
        allowed = self.entries if visible is None else visible
        if request["tool"] == "list":
            return {"ids": sorted(allowed)}
        key = request["arguments"]["id"]
        if key not in allowed:
            raise Blocked("Unregistered evidence ID: " + key)
        entry = self.entries[key]
        path = self.source_path(entry["file"])
        raw = bounded_bytes(path)
        digest = sha256_bytes(raw)
        if digest != entry["sha256"]:
            raise Blocked("Evidence digest changed: " + key)
        doc = decode(raw)
        extra = {}
        if self.planning:
            has_cost = isinstance(doc, dict) and "resource_notes" in doc
            scoped = isinstance(doc, dict) and doc.get("kind") == SCOPED
            optional = (["resource_notes"] if has_cost else []) + (["sources"] if scoped else [])
            experimental = isinstance(doc, dict) and doc.get("kind") == EXPERIMENTAL
            if experimental != (self.experiment is not None):
                raise Blocked("Experimental evidence must use an exact reviewed sample and acquisition inventory")
            if experimental:
                optional.append("characterizations")
            fields(doc, "kind", "text", "findings", *optional)
            extra["findings"] = findings(doc, self.planning["requirements"])
            notes = doc.get("resource_notes", {})
            if not isinstance(notes, dict) or not notes.keys() <= set(CATEGORIES):
                raise ValueError("Unknown resource estimate category")
            extra["resource_notes"] = {category: string(note) for category, note in notes.items()}
        else:
            fields(doc, "kind", "text")
        kind = doc["kind"]
        if kind == EXPERIMENTAL and self.experiment is not None:
            extra["characterizations"] = [row for row, _ in admit(self, doc["characterizations"])]
            extra["inventory_sha256"] = self.experiment["inventory"]["sha256"]
        elif kind == SCOPED and self.kind == SCOPED:
            extra["sources"] = self.verify_sources(doc["sources"])
        elif kind != "synthetic":
            raise Blocked("Unexpected evidence class")
        return {"id": key, "sha256": digest, "kind": kind, "text": string(doc["text"]), **extra}

    def source_path(self, relative):
        path = (self.path.parent / string(relative)).resolve(strict=True)
        if not path.is_relative_to(self.path.parent) or not path.is_file():
            raise Blocked("Evidence escaped its registered directory or is not a file")
        return path

    def verify_sources(self, sources):
        if not isinstance(sources, list) or not 1 <= len(sources) <= 32:
            raise ValueError("Expected 1..32 scoped source artifacts")
        seen = set()
        for record in sources:
            fields(record, "file", "sha256", "origin")
            string(record["origin"])
            path = self.source_path(record["file"])
            if path in seen:
                raise ValueError("Duplicate scoped source artifact")
            seen.add(path)
            expected = require_sha256(record["sha256"], label="source artifact")
            if sha256_file(path) != expected:
                raise Blocked("Source artifact changed: " + record["file"])
        return sources

"""The case manifest is the authority for reads. Tool arguments carry IDs only."""
from pathlib import Path

from sbq123.common.artifacts.artifact_io import require_sha256, sha256_bytes
from .contracts import Blocked, decode, fields, identifier, string

from .planning_contract import CATEGORIES, findings, planning_case

MAX_BYTES = 65536
TOOLS = {"list": "List registered evidence IDs; arguments {}.",
         "read": "Read one registered synthetic document; arguments {\"id\": \"...\"}."}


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
        fields(case, "kind", "goal", "tasks", "evidence", *(["planning"] if adaptive else []))
        if case["kind"] != "synthetic":
            raise ValueError("v0.1 accepts synthetic cases only")
        self.goal = string(case["goal"])
        if not isinstance(case["tasks"], dict) or not 1 <= len(case["tasks"]) <= 64:
            raise ValueError("Invalid task catalog")
        self.tasks = {identifier(k): string(v) for k, v in case["tasks"].items()}
        if not isinstance(case["evidence"], dict) or not (0 if adaptive else 1) <= len(case["evidence"]) <= 64:
            raise ValueError("Invalid evidence catalog")
        self.entries = case["evidence"]
        self.planning = planning_case(case["planning"], self.tasks, self.entries) if adaptive else None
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
        path = (self.path.parent / entry["file"]).resolve(strict=True)
        if not path.is_relative_to(self.path.parent) or not path.is_file():
            raise Blocked("Evidence escaped its registered directory or is not a file")
        raw = bounded_bytes(path)
        digest = sha256_bytes(raw)
        if digest != entry["sha256"]:
            raise Blocked("Evidence digest changed: " + key)
        doc = decode(raw)
        extra = {}
        if self.planning:
            has_cost = isinstance(doc, dict) and "resource_notes" in doc
            fields(doc, "kind", "text", "findings", *(["resource_notes"] if has_cost else []))
            extra["findings"] = findings(doc, self.planning["requirements"])
            notes = doc.get("resource_notes", {})
            if not isinstance(notes, dict) or not notes.keys() <= set(CATEGORIES):
                raise ValueError("Unknown resource estimate category")
            extra["resource_notes"] = {category: string(note) for category, note in notes.items()}
        else:
            fields(doc, "kind", "text")
        if doc["kind"] != "synthetic":
            raise Blocked("Unexpected evidence class")
        return {"id": key, "sha256": digest, "kind": "synthetic", "text": string(doc["text"]), **extra}

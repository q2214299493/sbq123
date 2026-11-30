"""The case manifest is the authority for reads. Tool arguments carry IDs only."""
from pathlib import Path

from sbq123.common.artifacts.artifact_io import require_sha256, sha256_bytes
from .contracts import Blocked, decode, fields, identifier, string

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
        case = fields(decode(raw), "kind", "goal", "tasks", "evidence")
        if case["kind"] != "synthetic":
            raise ValueError("v0.1 accepts synthetic cases only")
        self.goal = string(case["goal"])
        if not isinstance(case["tasks"], dict) or not 1 <= len(case["tasks"]) <= 64:
            raise ValueError("Invalid task catalog")
        self.tasks = {identifier(k): string(v) for k, v in case["tasks"].items()}
        if not isinstance(case["evidence"], dict) or not 1 <= len(case["evidence"]) <= 64:
            raise ValueError("Invalid evidence catalog")
        self.entries = case["evidence"]
        for key, entry in self.entries.items():
            identifier(key)
            fields(entry, "file", "sha256")
            name = string(entry["file"])
            if not all(part and part not in (".", "..") and
                       all(c.isascii() and (c.isalnum() or c in "._-") for c in part)
                       for part in name.split("/")):
                raise ValueError("Invalid relative evidence path")
            require_sha256(entry["sha256"], label="evidence")

    def execute(self, request):
        if request["tool"] == "list":
            return {"ids": sorted(self.entries)}
        key = request["arguments"]["id"]
        if key not in self.entries:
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
        fields(doc, "kind", "text")
        if doc["kind"] != "synthetic":
            raise Blocked("Unexpected evidence class")
        return {"id": key, "sha256": digest, "kind": "synthetic", "text": string(doc["text"])}

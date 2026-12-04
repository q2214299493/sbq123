"""Strict JSON messages shared by the host and the recording verifier."""
import json
import re


MAX_STRUCTURE_ATOMS = 384


class Blocked(Exception):
    """A prerequisite or a bounded resource is unavailable."""


def fields(value, *keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(f"Expected fields {sorted(keys)}")
    return value


def string(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 12000:
        raise ValueError("Expected nonempty bounded text")
    return value


def identifier(value):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", string(value)):
        raise ValueError("Invalid identifier")
    return value


def strings(value):
    if not isinstance(value, list) or len(value) > 64:
        raise ValueError("Expected a bounded list")
    return [string(item) for item in value]


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


def decode(raw):
    def invalid(value):
        raise ValueError(f"Invalid JSON constant {value}")
    return json.loads(raw, object_pairs_hook=unique_object, parse_constant=invalid)


def message(obj):
    if not isinstance(obj, dict):
        raise ValueError("Expected a research message")
    if obj.get("type") == "request":
        fields(obj, "type", "tool", "arguments")
        if obj["tool"] == "list":
            fields(obj["arguments"])
        elif obj["tool"] == "read":
            fields(obj["arguments"], "id")
            identifier(obj["arguments"]["id"])
        else:
            raise ValueError("Unknown research tool")
    elif obj.get("type") == "final":
        fields(obj, "type", "judgment", "hypotheses", "open_questions", "plan")
        string(obj["judgment"])
        strings(obj["hypotheses"])
        strings(obj["open_questions"])
        if not isinstance(obj["plan"], list) or not 1 <= len(obj["plan"]) <= 64:
            raise ValueError("Expected a plan for all tasks")
        for row in obj["plan"]:
            fields(row, "task", "status", "next_step", "because")
            identifier(row["task"])
            if row["status"] not in ("ready", "waiting"):
                raise ValueError("Invalid planning status")
            string(row["next_step"])
            if not strings(row["because"]):
                raise ValueError("Every decision needs observed evidence")
    else:
        raise ValueError("Unknown message type")
    return obj

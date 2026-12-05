"""Bounded, evidence-led construction within one Director assignment."""
import copy
import re
import time

from jsonschema import Draft202012Validator
from importlib.resources import files
from sbq123.common.artifacts.artifact_io import sha256_json
from .atomistic import check_critique, parse_reply
from .atomistic_contract import MODEL_FIELDS, source_bytes
from .construction_geometry import (activate_construction_runtime, construct, crystal_description,
                                    parameters, read_bulk, reviewed_adsorption)
from .contracts import Blocked, decode, fields, identifier, string, strings

NAMES = (*MODEL_FIELDS, "local_coordination")
VALIDATOR = Draft202012Validator(decode(files("sbq123.common").joinpath(
    "resources/research_agent/catalyst-model-spec-v2.json").read_bytes()))
INSTRUCTIONS = """You are the delegated atomistic modeling specialist. One JSON object per turn. No native tools.
Use {"action":"search","query":"short topic or research question"} to discover assigned bulk and literature evidence.
Use the researcher's objective to select evidence and compare alternatives. Read all registered cards using
{"action":"read","ids":["ID",...]}. Then you can build 1-4 exploratory surface models, individually, using
{"action":"build","bulk":"bulk catalog ID","miller":[h,k,l],"cut":0,"basis":["read card IDs"],"reason":"why"}.
Signed Miller components are -1,0,1, not all zero. Cut 0 or 1 selects a distinct interlayer gap in the source cell.
For an explicitly assigned slab, add "layers" and "geometry_card". The inspected orientation card must declare the
exact parent hash, plane, cut and 2–12 repeats. Primitive signed Miller components can then reach magnitude 5.
Cite the bulk card and available relevant literature. A registered ordered crystal description may supply the bulk.
Use {"action":"build-bulk","bulk":"bulk catalog ID","basis":["read card IDs"],"reason":"why"}
to reconstruct an assigned crystal description. Request missing sites or cell parameters in your open questions. Inspect each returned observation before choosing the next.
Use {"action":"build-defect","bulk":"bulk catalog ID","basis":["read bulk and defect card IDs"],"reason":"why"}
only for an assigned one-vacancy description with an explicit parent and numbered distance constraints.
Compare at least two plausible surfaces or terminations if supported. Keep indexing convention uncertainty explicit.
An optional adsorb action takes only candidate ID and needs an assigned exact placement recipe.
An exploratory recipe can contain one or several supported independent geometries. Its return is unapproved.
Conclude {"action":"propose","comparison":{"exact generated candidate ID":"trade-off",...},
"hypotheses":["..."],"questions":["..."]}. Empty comparison is valid only when construction is unsupported.
Do not claim stability or activity. In critic phase return {"action":"critique","assumption":"...",
"alternative":"...","missing":"...","failure_pattern":"...","verdict":"return" or "revise"}.
A successful return gives the Director structural candidates, not scientific qualification."""


def validate_catalog(doc):
    for key, card in doc["cards"].items():
        identifier(key)
        fields(card, "source", "kind", "polarity", "claims", "note", "locator")
        if identifier(card["source"]) not in doc["sources"] or card["kind"] not in ("observed", "literature", "hypothesis", "research_request"):
            raise ValueError("Unknown evidence source or kind")
        if card["polarity"] not in ("support", "contradict") or not isinstance(card["claims"], dict):
            raise ValueError("Invalid evidence assertions")
        for field, value in card["claims"].items():
            if field not in NAMES:
                raise ValueError("Unknown model field")
            string(value)
        string(card["note"])
        string(card["locator"])
    optional = [name for name in ("assessments", "defects") if name in doc["recipe"]]
    recipe = fields(doc["recipe"], "bulks", "placement", *optional)
    grants = recipe.get("assessments", {})
    if not isinstance(grants, dict) or len(grants) > 6:
        raise ValueError("Invalid Director assessment catalog")
    for name, key in grants.items():
        identifier(name)
        if identifier(key) not in doc["sources"]:
            raise ValueError("Unregistered assessment manifest")
    validate_bulk_catalog(recipe["bulks"], recipe.get("defects", {}), doc["cards"])
    if recipe["placement"] is not None:
        r = recipe["placement"]
        refs = ("slab", "plan", "sites") if isinstance(r, dict) and "sites" in r else ("slab", "plan")
        fields(r, *refs, "surface_family")
        if any(r[k] not in doc["sources"] for k in refs):
            raise ValueError("Unknown adsorption source")
        identifier(r["surface_family"])


def validate_bulk_catalog(bulks, defects, cards):
    if not isinstance(bulks, dict) or len(bulks) > 8:
        raise ValueError("Invalid registered bulk catalog")
    for key, entry in bulks.items():
        identifier(key)
        fields(entry, "card", "format", "family", "pair")
        if entry["card"] not in cards or len(strings(entry["pair"])) != 2:
            raise ValueError("Invalid bulk identity or coordination assignment")
        card = cards[entry["card"]]
        if entry["format"] == "crystal_description":
            if card["kind"] not in ("literature", "research_request") or card["polarity"] != "support":
                raise ValueError("Crystal description requires a supporting literature or research-request card")
        elif entry["format"] not in ("optimade", "vasp", "cif") or card["kind"] != "observed":
            raise ValueError("Invalid bulk source or format")
        if entry["family"] is not None:
            identifier(entry["family"])
    if not isinstance(defects, dict) or not defects.keys() <= bulks.keys():
        raise ValueError("Defect assignments must name registered bulk cells")
    for bulk_key, key in defects.items():
        card = cards.get(identifier(key), {})
        if (key == bulks[bulk_key]["card"] or card.get("kind") not in ("literature", "research_request")
                or card.get("polarity") != "support" or "defects" not in card.get("claims", {})):
            raise ValueError("A defect assignment requires a distinct supporting defect card")


def assessment(cards):
    model = {}
    for name in NAMES:
        claims = [dict(id=k, kind=c["kind"], polarity=c["polarity"], value=c["claims"][name])
                  for k,c in cards.items() if name in c["claims"]]
        sides = {c["polarity"] for c in claims}
        if len(sides) == 2:
            status = "contested"
        elif not claims or sides == {"contradict"}:
            status = "unresolved"
        else:
            status = "evidence_available"
        model[name] = dict(status=status, claims=claims)
    return model


def build(msg, doc, seen, snapshot, out, candidates, cache):
    bulk_only = msg["action"] == "build-bulk"
    surface_fields = () if bulk_only else ("miller", "cut")
    assigned_geometry = not bulk_only and "layers" in msg
    if assigned_geometry:
        surface_fields += ("layers",)
    fields(msg, "action", "bulk", "basis", "reason", *surface_fields, *(["geometry_card"] if assigned_geometry else []))
    bulk = doc["recipe"]["bulks"][identifier(msg["bulk"])]
    basis = strings(msg["basis"])
    if not set(basis) <= seen.keys() or bulk["card"] not in basis:
        raise ValueError("Construction requires inspected evidence including the bulk source")
    if bulk_only:
        if bulk["format"] != "crystal_description":
            raise Blocked("Bulk reconstruction requires an assigned crystal description")
    else:
        parameters(msg["miller"], msg["cut"], layers=msg.get("layers"))
    reason = string(msg["reason"])
    ref = doc["sources"][seen[bulk["card"]]["source"]]
    data = source_bytes(snapshot.parent, ref)
    geometry_source = surface_evidence(msg, doc, seen, snapshot, bulk, ref, basis) if assigned_geometry else None
    signature = sha256_json([ref["sha256"], bulk["format"], bulk["pair"], bulk["family"],
                             [msg[name] for name in surface_fields]])
    if signature in cache:
        return {"reused": cache[signature]}
    if len(candidates) >= 4:
        raise ValueError("Candidate budget exhausted")
    if bulk_only:
        from .experimental_models import export
        atoms = read_bulk(data, bulk["format"])
        recipe = dict(kind="reference")
        row = export(out, "bulk_" + signature[:20], atoms, data, [], recipe)
        row.update(bulk_sha256=ref["sha256"], structure_type="bulk", authorization=[],
                   qualification=dict(outcome="unresolved", geometry_validated=True,
                                      scientifically_qualified_for_dft=False),
                   limitations=["Ordered reconstruction from assigned sites; applicability is unresolved"])
    else:
        row = construct(data, bulk["format"], bulk["family"], bulk["pair"], msg["miller"], msg["cut"], out,
                        layers=msg.get("layers"))
        row["limitations"] = ["Unrelaxed bulk cut; termination stability and operando activity unresolved"]
        if geometry_source:
            row["surface_parameter_source"] = geometry_source
    row.update(bulk=msg["bulk"], basis=basis, rationale=reason, scientific_support="hypothesis",
               parameter_source=dict(card=bulk["card"], structure_format=bulk["format"],
                                     locator=seen[bulk["card"]]["locator"], sha256=ref["sha256"]))
    source = dict(row["parameter_source"], kind={"literature": "original_literature",
                  "research_request": "user_provided", "observed": "assigned_structure_record"}[seen[bulk["card"]]["kind"]])
    if bulk["format"] == "crystal_description":
        row["parameter_provenance"] = {field: source for field in crystal_description(data)}
    else:
        row["parameter_provenance"] = {"parent_structure": source}
    if not bulk_only:
        row["parameter_provenance"]["slab_geometry"] = geometry_source or dict(
            kind="algorithmic_inference", basis=basis, scope="exploratory selected cut")
    candidates[row["id"]] = row
    cache[signature] = row["id"]
    return {"constructed": row["id"]}


def surface_evidence(msg, doc, seen, snapshot, bulk, ref, basis):
    key = identifier(msg["geometry_card"])
    card = seen.get(key, {})
    if (key == bulk["card"] or key not in basis or msg["layers"] is None or card.get("polarity") != "support"
            or card.get("kind") not in ("observed", "literature", "research_request")
            or "surface_orientation" not in card.get("claims", {})):
        raise Blocked("Explicit slab geometry requires a distinct inspected supporting orientation card")
    source = doc["sources"][card["source"]]
    required = dict(parent_sha256=ref["sha256"], miller=msg["miller"], cut=msg["cut"], layers=msg["layers"])
    actual = fields(decode(source_bytes(snapshot.parent, source)), *required)
    parameters(actual["miller"], actual["cut"], layers=actual["layers"])
    if actual != required:
        raise Blocked("Explicit slab parameters differ from the inspected orientation record")
    return dict(card=key, locator=card["locator"], sha256=source["sha256"])


def search(doc, query):
    activate_construction_runtime()
    from scripts.catalysis_retrieval.ranking import bm25_scores
    keys = sorted(doc["cards"])
    descriptions = [" ".join([c["note"], c["locator"], *c["claims"].values()]) for c in (doc["cards"][k] for k in keys)]
    scores = bm25_scores(string(query), descriptions)
    return dict(scope="local assigned catalog navigation", matches=[
        dict(id=keys[i], kind=doc["cards"][keys[i]]["kind"], locator=doc["cards"][keys[i]]["locator"],
             score=float(scores[i])) for i in sorted(range(len(keys)), key=lambda i: -scores[i])])


def defect_description(raw):
    """Extract explicitly labeled single-vacancy statements from the assigned excerpt."""
    keys = ("parent_formula", "formula", "vacancy", "anchors_A")
    if raw.lstrip().startswith(b"{"):
        return fields(decode(raw), *keys)
    stated = {}
    anchors = []
    for line in raw.decode("utf-8-sig").splitlines():
        label, _, value = line.partition(":")
        label, value = label.strip(), value.strip()
        if label in keys[:3]:
            if label in stated or not re.fullmatch(r"[A-Za-z0-9()]+", value):
                raise ValueError("Invalid or duplicate defect field: " + label)
            stated[label] = value
        elif label == "anchor_A":
            index, distance, sigma = value.split()
            anchors.append(dict(parent_index=int(index), distance_A=float(distance), uncertainty_A=float(sigma)))
    if anchors:
        stated["anchors_A"] = anchors
    return stated


def build_defect(msg, doc, seen, snapshot, out, candidates, cache):
    from .experimental_models import export, locate_vacancy

    fields(msg, "action", "bulk", "basis", "reason")
    bulk_key = identifier(msg["bulk"])
    bulk = doc["recipe"]["bulks"][bulk_key]
    key = doc["recipe"].get("defects", {}).get(bulk_key)
    if key is None:
        raise Blocked("No assigned vacancy description for this bulk")
    basis = strings(msg["basis"])
    if not set(basis) <= seen.keys() or not {key, bulk["card"]} <= set(basis):
        raise ValueError("Defect construction requires inspected bulk and defect evidence")
    reason = string(msg["reason"])
    defect_ref, parent_ref = (doc["sources"][seen[k]["source"]] for k in (key, bulk["card"]))
    defect = defect_description(source_bytes(snapshot.parent, defect_ref))
    missing = {"parent_formula", "formula", "vacancy", "anchors_A"} - defect.keys()
    if missing:
        raise Blocked("Explicit vacancy description is missing: " + ", ".join(sorted(missing)))
    raw = source_bytes(snapshot.parent, parent_ref)
    signature = sha256_json([parent_ref["sha256"], bulk["format"], defect_ref["sha256"], key])
    if signature in cache:
        return {"reused": cache[signature]}
    if len(candidates) >= 4:
        raise ValueError("Candidate budget exhausted")
    atoms = locate_vacancy(read_bulk(raw, bulk["format"]), defect)
    row = export(out, "vacancy_" + signature[:20], atoms, raw, [], dict(kind="vacancy"))
    row.update(bulk=bulk_key, bulk_sha256=parent_ref["sha256"], structure_type="vacancy", authorization=[],
               basis=basis, rationale=reason, scientific_support="hypothesis", declared_defect=defect,
               parameter_source=dict(card=key, locator=seen[key]["locator"], sha256=defect_ref["sha256"]),
               qualification=dict(outcome="unresolved", geometry_validated=True, scientifically_qualified_for_dft=False),
               limitations=["Host coordinates inherited from assigned parent; relaxation and applicability unresolved"])
    candidates[row["id"]] = row
    cache[signature] = row["id"]
    return {"constructed": row["id"]}


def read_card(key, doc, snapshot):
    card = doc["cards"][identifier(key)]
    ref = doc["sources"][card["source"]]
    raw = source_bytes(snapshot.parent, ref)
    record = dict(card, sha256=ref["sha256"])
    bulk = next((b for b in doc["recipe"]["bulks"].values() if b["card"] == key), None)
    if bulk:
        atoms = read_bulk(raw, bulk["format"])
        record["structure"] = dict(formula=atoms.get_chemical_formula(), atoms=len(atoms), cell_A=atoms.cell.tolist())
        if bulk["format"] == "crystal_description":
            record["structure"]["coordinate_origin"] = "symmetry_expansion_of_declared_sites"
            record["structure"]["declared_parameters"] = crystal_description(raw)
    elif key in doc["recipe"].get("defects", {}).values():
        record["declared_defect"] = defect_description(raw)
    elif raw.lstrip().startswith(b"{"):
        data = decode(raw)
        if "surface_orientation" in card["claims"] and set(data) == {"parent_sha256", "miller", "cut", "layers"}:
            record["declared_surface_geometry"] = data
        elif data.get("status_scope") == "retrieval_ranking_only":
            if data.get("whitelist_valid") is not True or data.get("production_ready") is not True:
                raise ValueError("Unverified retrieval ranking")
            record["retrieval"] = dict(query=data["query"], backend=data["semantic_backend"],
                                       results=[dict(id=row["record"]["id"], title=row["record"]["title"],
                                                     url=row["record"]["source_url"], score=row["hybrid_score"])
                                                for row in data["results"][:5]])
        elif data.get("message-type") == "work":
            work = data["message"]
            if card["locator"] != "https://doi.org/" + work["DOI"]:
                raise ValueError("Literature locator differs from the assigned DOI")
            record["publication"] = dict(doi=work["DOI"], title=work["title"])
    return record


def act(msg, doc, seen, snapshot, out, candidates, cache):
    if msg["action"] == "search":
        fields(msg, "action", "query")
        return search(doc, msg["query"])
    if msg["action"] == "read":
        fields(msg, "action", "ids")
        for key in strings(msg["ids"]):
            seen[key] = read_card(key, doc, snapshot)
        return {"inspected": sorted(seen)}
    if msg["action"] == "assess":
        from .structure_assessment import export, verify
        fields(msg, "action", "group")
        group = identifier(msg["group"])
        key = doc["recipe"].get("assessments", {}).get(group)
        if key is None:
            raise Blocked("Unknown Director assessment group")
        folder = out / ("assessment-" + group)
        review = cache.setdefault("assessments", {})
        if group not in review:
            raw = source_bytes(snapshot.parent, doc["sources"][key])
            review[group] = export(raw, doc["sources"], snapshot.parent, folder)
        verify(folder, review[group])
        return review[group]
    if msg["action"] in ("build", "build-bulk"):
        return build(msg, doc, seen, snapshot, out, candidates, cache)
    if msg["action"] == "build-defect":
        return build_defect(msg, doc, seen, snapshot, out, candidates, cache)
    fields(msg, "action", "candidate")
    if msg["action"] != "adsorb" or not doc["recipe"]["placement"]:
        raise ValueError("Missing exact AdsMind placement assignment")
    row = candidates[identifier(msg["candidate"])]
    if row.get("structure_type") in ("bulk", "vacancy"):
        raise Blocked("AdsMind placement requires a reviewed slab")
    row["adsorbates"] = reviewed_adsorption(doc["recipe"]["placement"], snapshot, out, row)
    return {"adsorbates": row["adsorbates"]}


def proposal(msg, seen, doc, candidates, task):
    fields(msg, "action", "comparison", "hypotheses", "questions")
    if seen.keys() != doc["cards"].keys() or not isinstance(msg["comparison"], dict) or msg["comparison"].keys() != candidates.keys():
        raise ValueError("Read all evidence and compare every returned model")
    if not strings(msg["questions"]) or not strings(msg["hypotheses"]):
        raise ValueError("State open scientific questions and modeling hypotheses")
    for text in msg["comparison"].values():
        string(text)
    spec = dict(version="CatalystModelSpec/2", purpose=task["objective"], model=assessment(seen),
                supporting_evidence=sorted(k for k,c in seen.items() if c["polarity"] == "support"),
                contradicting_evidence=sorted(k for k,c in seen.items() if c["polarity"] == "contradict"),
                candidate_models=list(candidates), comparisons=msg["comparison"],
                hypotheses=msg["hypotheses"], unresolved_questions=msg["questions"])
    spec["surface_hypotheses"] = [dict(id=k, bulk=r["bulk"], miller=r["parameters"]["miller"],
                                       termination=r["termination"], cut=r["parameters"]["cut"], basis=r["basis"],
                                       contradicting_evidence=spec["contradicting_evidence"], status="hypothesis")
                                  for k, r in candidates.items() if "termination" in r]
    VALIDATOR.validate(spec)
    return spec


def construction_assignment(doc, task):
    assigned = dict(assignment=task, cards=sorted(doc["cards"]), bulk_catalog=doc["recipe"]["bulks"])
    if doc["recipe"].get("assessments"):
        assigned["available_assessment_requests"] = [dict(action="assess", group=name) for name in sorted(doc["recipe"]["assessments"])]
    if doc["recipe"].get("defects"):
        assigned["defect_catalog"] = doc["recipe"]["defects"]
    return assigned


def decision_loop(answer, doc, task, snapshot, out, deadline, turns, actions, journal):
    seen, candidates, cache = {}, {}, {}
    spec, feedback, used = None, None, 0
    assigned = construction_assignment(doc, task)
    for _ in range(turns):
        if time.monotonic() >= deadline:
            break
        payload = dict(phase="critic" if spec else "proposer", **assigned, observations=seen, candidates=candidates,
                       proposal=spec, feedback=feedback, actions_remaining=actions-used)
        raw, binding = answer(payload)
        digest = sha256_json(payload)
        if binding and binding["input_sha256"] != digest:
            raise Blocked("Invalid model turn binding")
        event = dict(input=copy.deepcopy(payload), input_sha256=digest, response=raw, transport=binding, actions_used=used)
        journal.append(event)
        if time.monotonic() >= deadline:
            break
        try:
            msg = parse_reply(raw)
            if spec is not None:
                check_critique(msg)
                if msg["verdict"] == "return":
                    for candidate in candidates.values():
                        source_bytes(out, candidate)
                        for adsorbate in candidate.get("adsorbates", {}).values():
                            source_bytes(out, adsorbate)
                    result = dict(status="completed", spec=spec, candidates=candidates, critic=msg, authorization=[])
                    if cache.get("assessments"):
                        from .structure_assessment import verify
                        for name, record in cache["assessments"].items():
                            verify(out / ("assessment-" + name), record)
                        result["assessments"] = cache["assessments"]
                    return result
                spec, feedback = None, msg
            elif msg.get("action") == "propose":
                spec = proposal(msg, seen, doc, candidates, task)
            elif used < actions:
                used += 1
                event["actions_used"] = used
                feedback = act(msg, doc, seen, snapshot, out, candidates, cache)
            else:
                break
        except (ValueError, KeyError, TypeError, Blocked, OSError) as exc:
            feedback = {"gate_error": str(exc)[:500]}
            event["rejected"] = feedback["gate_error"]
    return dict(status="budget_exhausted", candidates=candidates, missing=["Host-checked proposal and critique"],
                feedback=feedback, authorization=[])

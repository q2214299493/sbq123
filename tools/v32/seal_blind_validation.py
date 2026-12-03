"""Register and seal a blind run. Run in the reference custodian's workspace."""

from datetime import datetime, timezone
from hashlib import file_digest
from io import BytesIO
from math import isfinite
from pathlib import Path
import argparse
import json
import re

from ase.formula import Formula
from ase.io import read
from ase.io.cif import parse_cif

REGISTRATION = "BLIND_INPUT_REGISTRATION.json"
FREEZE = "BLIND_PREDICTION_FREEZE.json"


def digest(raw):
    from hashlib import sha256
    return sha256(raw).hexdigest()


def sha(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def safe_path(root, relative):
    path = (root / relative).resolve(strict=True)
    if not path.is_file() or not path.is_relative_to(root.resolve()):
        raise ValueError("Artifact is outside its declared directory or is not a file")
    return path


def write_once(path, details):
    with path.open("x", encoding="utf-8") as handle:
        json.dump({"utc": datetime.now(timezone.utc).isoformat(), **details}, handle, indent=2)
        handle.write("\n")


def equal_formula(formula, expected):
    return Formula(formula.replace(" ", "")).reduce()[0].count() == Formula(expected).reduce()[0].count()


def identity_tag(block, claim, allowed):
    if set(claim) != {"field", "value"} or claim["field"] not in allowed:
        raise ValueError("Unexpected reference identity metadata field")
    actual = block.get(claim["field"])
    if not isinstance(actual, str) or actual.strip().casefold() != claim["value"].strip().casefold():
        raise ValueError(f"Reference metadata mismatch for {claim['field']}")


def validate_reference(vault, expected):
    fields = {"path", "sha256", "formula", "accession", "reference_type", "source_identity", "sample", "temperature_K"}
    if set(expected) != fields or expected["reference_type"] != "experimental_cod_crystal":
        raise ValueError("This validator requires an experimental COD CIF and explicit metadata")
    accession = expected["accession"]
    if not isinstance(accession, str) or not re.fullmatch(r"[0-9]{7}", accession):
        raise ValueError("Expected a COD accession")
    path = safe_path(vault, expected["path"])
    if path.stat().st_size > 16*1024*1024:
        raise ValueError("Reference exceeds the bounded CIF validation size")
    raw = path.read_bytes()
    if digest(raw) != expected["sha256"]:
        raise ValueError("Reference file SHA-256 changed or disagrees with the declaration")
    blocks = list(parse_cif(BytesIO(raw)))
    if len(blocks)!=1 or blocks[0].name != accession:
        raise ValueError("Incorrect COD accession")
    block = blocks[0]
    if str(block.get("_cod_database_code", accession)) != accession:
        raise ValueError("Incorrect COD accession in the CIF metadata")
    formula = block.get("_chemical_formula_sum")
    atoms = read(BytesIO(raw),format="cif")
    if not (isinstance(formula,str) and equal_formula(formula,expected["formula"])
            and equal_formula(atoms.get_chemical_formula(),expected["formula"])):
        raise ValueError("Incorrect reference formula or expanded element composition")
    tags = block.get("_atom_site_occupancy")
    if tags is not None and any(float(i)!=1.0 for i in tags):
        raise ValueError("This blind reference check supports ordered fully occupied CIF sites")
    identity_tag(block,expected["source_identity"],{"_journal_paper_doi","_journal_name_full","_publ_section_title"})
    identity_tag(block,expected["sample"],{"_chemical_name_mineral","_chemical_name_systematic","_chemical_name_common","_pd_spec_description"})
    temperature = block.get("_diffrn_ambient_temperature",block.get("_cell_measurement_temperature"))
    if type(temperature) not in (int,float) or not isfinite(temperature) or not 0 < temperature or temperature != expected["temperature_K"]:
        raise ValueError("Missing or incorrect reference temperature")
    if not any(block.get(field) is not None for field in (
        "_exptl_crystal_density_diffrn","_diffrn_measurement_device_type","_diffrn_radiation_type",
        "_diffrn_reflns_number","_refine_ls_R_factor_gt"
    )):
        raise ValueError("Reference CIF lacks experimental crystallography metadata")
    return {**expected,"expanded_formula":atoms.get_chemical_formula()}


def pin_tree(root, relative):
    folder=root/relative
    if not folder.is_dir() or folder.resolve()!=folder:
        raise ValueError("Blind stage must use an ordinary directory")
    paths=sorted(folder.rglob("*"))
    if any(p.is_symlink() or p.is_junction() for p in paths):
        raise ValueError("Blind stage does not accept links or junctions")
    return {p.relative_to(root).as_posix():sha(safe_path(folder,p.relative_to(folder))) for p in paths if p.is_file()}


def load_verified_registration(root):
    registration=read_json(root/REGISTRATION)
    for name,val in registration["prediction_inputs"].items():
        if sha(safe_path(root,name))!=val:
            raise ValueError("Registered prediction input replaced")
    if {p:pins for p,pins in registration["prediction_inputs"].items() if p.startswith("prediction_inputs/")} != pin_tree(root,"prediction_inputs"):
        raise ValueError("Prediction input inventory changed")
    if read_json(root/"reference_vault"/"references.json") != {
        key:{name:value for name,value in row.items() if name!="expanded_formula"}
        for key,row in registration["references"].items()
    }:
        raise ValueError("Registered reference declarations changed")
    for record in registration["references"].values():
        source=safe_path(root/"reference_vault",record["path"])
        if sha(source)!=record["sha256"]:
            raise ValueError("Registered reference replaced")
    return registration


def register(root):
    if (root/"predictions").exists():
        raise ValueError("Register references before launching predictions")
    sources=read_json(root/"reference_vault"/"references.json")
    if not isinstance(sources,dict) or not sources:
        raise ValueError("Register at least one blind reference")
    cases=read_json(root/"prediction_inputs"/"preregistration.json")["cases"]
    if set(cases)!=set(sources) or any(Formula(cases[case]["formula"]).reduce()[0].count()
          != Formula(sources[case]["formula"]).reduce()[0].count() for case in cases):
        raise ValueError("References must declare the preregistered material for each blind case")
    verified={case:validate_reference(root/"reference_vault",entry) for case,entry in sources.items()}
    pins=pin_tree(root,"prediction_inputs")
    if not pins:
        raise ValueError("The prediction input directory is empty")
    pins["predict.py"]=sha(safe_path(root,"predict.py"))
    write_once(root/REGISTRATION,dict(prediction_inputs=pins,references=verified))


def freeze(root):
    registration=load_verified_registration(root)
    predictions=pin_tree(root,"predictions")
    if not predictions:
        raise ValueError("No prediction artifacts to freeze")
    write_once(root/FREEZE,dict(registration_sha256=sha(root/REGISTRATION),predictions=predictions,
                                references=registration["references"]))


def verify(root):
    registration=load_verified_registration(root)
    receipt=read_json(root/FREEZE)
    if receipt["registration_sha256"]!=sha(root/REGISTRATION) or receipt["references"]!=registration["references"]:
        raise ValueError("Frozen reference registry changed")
    if datetime.fromisoformat(receipt["utc"]) < datetime.fromisoformat(registration["utc"]):
        raise ValueError("Prediction freeze predates reference registration")
    if receipt["predictions"]!=pin_tree(root,"predictions"):
        raise ValueError("Frozen predictions changed")
    return receipt


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("stage",choices=("register","freeze","verify"))
    args=parser.parse_args()
    {"register":register,"freeze":freeze,"verify":verify}[args.stage](args.root.resolve())
    print(args.stage, "complete")


if __name__=="__main__":
    main()

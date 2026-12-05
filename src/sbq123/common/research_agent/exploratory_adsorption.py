"""Evidence-bound, unapproved starting geometries using the AdsMind placement worker."""
from io import BytesIO, StringIO
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from ase.geometry import find_mic
from ase.io import read, write
from ase.neighborlist import neighbor_list

from sbq123.common.artifacts.artifact_io import sha256_bytes, write_json_exclusive
from .atomistic_contract import source_bytes
from .atomistic_geometry import append_reviewed_fragment, slab_face
from .configuration_geometry import structure
from .contracts import Blocked, decode, fields, identifier, string, strings
from .experimental_models import export, validate_geometry
from .measurement_images import number

SCHEMA = "sbq123-exploratory-adsorption/1"
SLAB_PBC = [True, True, False]
PLACEMENT = ("site", "fragment", "sha256", "surface_atom", "binding_atom", "rotation", "offset_A",
             "contact_bounds_A")


def request_fields(record, names):
    if isinstance(record, dict) and (missing := set(names) - record.keys()):
        raise Blocked("Supply adsorption input: " + ", ".join(sorted(missing)))
    return fields(record, *names)


def evidence(basis, sources):
    request_fields(basis, ("kind", "source", "locator", "rationale", "assumptions"))
    key = identifier(basis["source"])
    if key not in sources or basis["kind"] not in ("user_provided", "literature", "geometric_hypothesis"):
        raise Blocked("Every alternative needs a registered evidence source and declared basis")
    string(basis["locator"])
    string(basis["rationale"])
    strings(basis["assumptions"])
    if basis["kind"] == "geometric_hypothesis" and not basis["assumptions"]:
        raise Blocked("State the assumptions of the geometric hypothesis")
    return dict(basis, source_sha256=sources[key]["sha256"])


def square_sites(slab, outward, count):
    """One local representative per square-net site, with no facet-name inference."""
    height = slab.positions @ outward
    top = np.flatnonzero(height.max()-height <= .10)
    if len(top) != count or len(top) < 9 or len(set(slab.numbers[top])) != 1:
        raise Blocked("Supply mapped support indices and offsets: no verified single-element square top layer")
    points = slab.positions[top]
    delta, length = find_mic((points[None, :, :]-points[:, None, :]).reshape(-1,3), slab.cell, slab.pbc)
    length = length.reshape(len(top),len(top))
    np.fill_diagonal(length,np.inf)
    shortest = float(np.min(length))
    near = np.isclose(length, shortest, atol=.025, rtol=0)
    if shortest < .8 or not np.all(near.sum(axis=1)==4):
        raise Blocked("Supply mapped support indices and offsets: square coordination is unresolved")
    vectors = delta.reshape(len(top),len(top),3)[0]
    adjacent = np.flatnonzero(near[0])
    for a,b in combinations(adjacent,2):
        v,w = vectors[a],vectors[b]
        if abs(v @ w) > .02*shortest**2:
            continue
        corner_error,_ = find_mic(vectors-v-w,slab.cell,slab.pbc)
        corner = int(np.argmin(np.linalg.norm(corner_error,axis=1)))
        if np.linalg.norm(corner_error[corner]) <= .04:
            return int(top[0]), {
                "top": (np.zeros(3), [int(top[0])]),
                "bridge": (v/2, [int(top[0]), int(top[a])]),
                "fourfold": ((v+w)/2, [int(top[0]), int(top[a]), int(top[b]), int(top[corner])])}
    raise Blocked("Supply mapped support indices and offsets: cannot close a square in the exposed layer")


def suggest(spec, slab, outward, count, data):
    request_fields(spec, ("site_model", "fragment", "fragment_sha256", "contact_A", "sites"))
    if spec["site_model"] != "square_net":
        raise Blocked("Supply a mapped placement or select the supported square-net suggestion model")
    raw = data.get(identifier(spec["fragment"]))
    if raw is None or sha256_bytes(raw) != spec["fragment_sha256"]:
        raise Blocked("Suggestion needs the exact adsorbate fragment")
    if len(structure(raw,"xyz",[False,False,False])) != 1:
        raise Blocked("Supply binding atom, rotation and offset for a molecular adsorbate")
    contact = number(spec["contact_A"], .65, 7.9)
    anchor, options = square_sites(slab,outward,count)
    if not isinstance(spec["sites"],list) or not spec["sites"]:
        raise Blocked("Supply evidence for the plausible square-net site classes")
    rows = []
    for item in spec["sites"]:
        request_fields(item, ("site", "basis"))
        site = identifier(item["site"])
        if site not in options:
            raise Blocked("Square-net suggestion supports top, bridge and fourfold")
        offset, support = options[site]
        tangent = offset-(offset@outward)*outward
        height2 = contact**2-tangent@tangent
        if height2 <= 0:
            raise Blocked(f"Supply a longer contact or a mapped placement for {site}")
        # Position above the lateral center. The normal component uses the stated
        # contact to the mapped first surface atom, not a transferred binding energy.
        offset = tangent + np.sqrt(height2)*outward
        rows.append(dict(id=site, basis=item["basis"], support=support, placements=[
            dict(site=site, fragment=spec["fragment"], sha256=spec["fragment_sha256"],
                 surface_atom=anchor, binding_atom=0, rotation=np.eye(3).tolist(),
                 offset_A=offset.tolist(), contact_bounds_A=[contact-.01,contact+.01])]))
    return rows


def format_receipt(destination, stage, output_name, atoms, poscar):
    grouped = structure(poscar.read_bytes(),"vasp",SLAB_PBC)
    formats = {"POSCAR": poscar}
    for fmt,name in (("cif","model.cif"),("extxyz","model.xyz")):
        stream = BytesIO() if fmt=="cif" else StringIO()
        write(stream,grouped,format=fmt)
        encoded = stream.getvalue() if fmt=="cif" else stream.getvalue().encode("utf-8")
        back = (structure(encoded,"cif",SLAB_PBC) if fmt=="cif"
                else read(StringIO(encoded.decode("utf-8")),format="extxyz"))
        delta = (back.get_scaled_positions(wrap=False)-grouped.get_scaled_positions(wrap=False))@grouped.cell
        _,error = find_mic(delta,grouped.cell,pbc=SLAB_PBC)
        if (back.get_chemical_symbols()!=grouped.get_chemical_symbols()
                or not np.allclose(back.cell.cellpar(),grouped.cell.cellpar(),atol=1e-6,rtol=0)
                or np.max(error)>1e-6):
            raise Blocked("Exploratory format failed coordinate or element round trip")
        with (destination/name).open("xb") as target:
            target.write(encoded)
        formats["CIF" if fmt=="cif" else "XYZ"] = destination/name
    records = {kind:dict(path=(output_name+"/"+path.relative_to(stage).as_posix()),
                         sha256=sha256_bytes(path.read_bytes())) for kind,path in formats.items()}
    coordinates = [dict(index_0based=i, element=a.symbol, cartesian_A=a.position.tolist(),
                        fractional=frac.tolist()) for i,(a,frac) in
                   enumerate(zip(grouped,grouped.get_scaled_positions(wrap=False),strict=True))]
    return dict(formats=records,coordinates=coordinates,lattice_A_deg=grouped.cell.cellpar().tolist(),
                minimum_interatomic_distance_A=float(np.min(neighbor_list("d",atoms,8.5))))


def generate_exploratory(sources,data,recipe,plan,output):
    mode = plan.get("mode")
    choice = {"user_specified":"alternatives","suggested":"suggestion"}.get(mode)
    if choice is None:
        raise Blocked("Specify adsorption mode: user_specified or suggested")
    request_fields(plan, ("schema","mode","slab_sha256","surface_family","face","coverage",choice))
    raw = data[recipe["slab"]]
    plan_raw = data[recipe["plan"]]
    if (sha256_bytes(plan_raw)!=sources[recipe["plan"]]["sha256"] or decode(plan_raw)!=plan
            or sha256_bytes(raw)!=plan["slab_sha256"] or plan["slab_sha256"]!=sources[recipe["slab"]]["sha256"]
            or identifier(plan["surface_family"])!=recipe["surface_family"] or plan["face"] not in ("top","bottom")):
        raise Blocked("Exploratory placement must bind the exact plan, slab and face")
    coverage = request_fields(plan["coverage"], ("adsorbates","surface_sites"))
    n = coverage["adsorbates"]
    count = coverage["surface_sites"]
    if type(n) is not int or type(count) is not int or not 1<=n<=4 or not n<=count:
        raise Blocked("Supply adsorbate count and physical surface-site denominator")
    slab = structure(raw,"vasp",SLAB_PBC)
    if np.linalg.det(slab.cell.array)<=0 or count>len(slab):
        raise Blocked("Expected a right-handed slab and a bounded surface-site denominator")
    outward,outer = slab_face(slab,plan["face"])
    alternatives = (suggest(plan[choice],slab,outward,count,data) if mode=="suggested" else plan[choice])
    if not isinstance(alternatives,list) or not 1<=len(alternatives)<=4:
        raise Blocked("Supply one to four supported alternatives")
    pending = {}
    for row in alternatives:
        request_fields(row,("id","basis","placements","support") if mode=="suggested"
                       else ("id","basis","placements"))
        key = identifier(row["id"])
        if key in pending:
            raise Blocked("Alternative IDs must be unique")
        basis = evidence(row["basis"],sources)
        if not isinstance(row["placements"],list) or len(row["placements"])!=n:
            raise Blocked("Each alternative must match the declared adsorbate count")
        atoms = slab.copy()
        placed = [append_reviewed_fragment(atoms,request_fields(place,PLACEMENT),sources,data,slab,outward,outer)
                  for place in row["placements"]]
        if len({p["site"] for p in placed}) != n:
            raise Blocked("Duplicate placements within one alternative")
        validate_geometry(atoms)
        periodic = atoms.copy()
        periodic.pbc = True
        validate_geometry(periodic)
        for prior, _, _, _ in pending.values():
            if prior.get_chemical_symbols() == atoms.get_chemical_symbols():
                _, distances = find_mic(prior.positions-atoms.positions, slab.cell, slab.pbc)
                if np.max(distances) <= 1e-6:
                    raise Blocked("Duplicate alternative geometry")
        pending[key] = (atoms,placed,basis,row.get("support",[]))
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(prefix=".exploratory-", dir=output.parent) as directory:
        stage = Path(directory)/"payload"
        stage.mkdir()
        write_candidates(stage,output.name,pending,slab,raw,plan,sources[recipe["plan"]]["sha256"],outward,outer)
        stage.rename(output)


def write_candidates(stage,output_name,pending,slab,raw,plan,plan_sha,outward,outer):
    result = {}
    for key,(atoms,placed,basis,support) in pending.items():
        folder = stage/key
        folder.mkdir()
        receipt = export(folder,key,atoms,raw,[],dict(kind="reference"))
        poscar = folder/"POSCAR"
        (folder/receipt["path"]).rename(poscar)
        mapping = {idx:i for i,idx in enumerate(receipt["output_to_generated_index_0based"])}
        for placement in placed:
            placement["output_indices_0based"] = [mapping[i] for i in placement.pop("atoms")]
            placement["parent_atom_output_index_0based"] = mapping[placement["surface_atom_0based"]]
        receipt.update(format_receipt(folder,stage,output_name,atoms,poscar))
        coverage = plan["coverage"]
        receipt.update(path=receipt["formats"]["POSCAR"]["path"],mode=plan["mode"],basis=basis,
            coverage=dict(coverage,ML=coverage["adsorbates"]/coverage["surface_sites"]), support_indices_0based=support,
            recommended_start=plan["mode"]=="suggested" and key==next(iter(pending)),
            support_output_indices_0based=[mapping[i] for i in range(len(slab))], placements=placed,
            slab_sha256=plan["slab_sha256"],placement_sha256=plan_sha,
            face=plan["face"],outward_normal=outward.tolist(),surface_family=plan["surface_family"],
            outermost_plane_A=outer,status="EXPLORATORY",placement_approval="UNAPPROVED",
            energetic_validation="NOT_ENERGETICALLY_VALIDATED",scientifically_qualified_for_dft=False,
            authorization=[],execution_authorization=[],production_status="AWAITING_APPROVAL")
        result[key] = receipt
    write_json_exclusive(stage/"result.json",result)


def explore(manifest,output):
    """Public installed command deliberately accepts only the exploratory contract."""
    assignment = request_fields(decode(manifest.read_bytes()),("sources","recipe"))
    sources = assignment["sources"]
    recipe = request_fields(assignment["recipe"],("slab","plan","surface_family"))
    data = {key:source_bytes(manifest.parent,ref) for key,ref in sources.items()}
    plan = decode(data[recipe["plan"]])
    if plan.get("schema")!=SCHEMA:
        raise Blocked("This command accepts only an explicit exploratory AdsMind plan")
    generate_exploratory(sources,data,recipe,plan,output)

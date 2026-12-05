# Exploratory AdsMind placement

Run `python -I -m sbq123.common.research_agent explore-adsorption --manifest assignment.json --out new-output`
with an installed common wheel and its geometry dependencies. The existing Director construction
assignment also accepts an exact exploratory plan with the same slab and source hashes.
The reviewed placement route, scientific qualification and production authorization retain their own contracts.

The manifest binds source keys to contained relative paths and their SHA-256. The recipe has
`slab`, `plan` and `surface_family`. The exploratory plan schema is
`sbq123-exploratory-adsorption/1`. It declares the exact slab hash, surface family, face and
coverage as a number of adsorbate fragments and a physical surface-site denominator.

- `mode: user_specified` takes ordered `alternatives`. Each has a unique ID, a basis and an array of
  placements. A placement specifies the fragment key and hash, mapped surface and binding atom,
  proper rotation, anchor offset and acceptable contact range. Indices are zero-based.
  The caller retains the user's exact choices and addresses any named missing inputs before retrying.
- `mode: suggested` takes a `suggestion` containing the site model, bound fragment, contact
  length and an ordered list of supported site classes with their bases. The supported square-net
  model derives top, bridge and fourfold positions from the supplied exposed layer. It requires a
  single-element layer with at least nine distinct atoms, a verified square local neighborhood and
  a monatomic fragment. Ordered sites express the evidence priority supplied by the caller. Each
  site comes from a separate starting-geometry hypothesis. Other surfaces and molecular
  orientations use mapped inputs; an unsupported detection returns missing geometry without output.

Every basis records its source key, locator, rationale and assumptions. Accepted kinds are
`user_provided`, `literature`, and `geometric_hypothesis`. Give one alternative when the evidence
supports one geometry. Distinct labels cannot create duplicate coordinates. Multiple placements
in a single alternative represent simultaneous adsorbates, while alternatives are distinct structures.

The worker keeps existing source, mapping, orientation, periodic overlap and surface-accessibility checks.
It publishes a batch only after the candidate formats can be read back. The receipt records its source,
geometry, coverage, mappings and POSCAR/CIF/XYZ digests. All candidate receipts have
`EXPLORATORY`, `UNAPPROVED`, and `NOT_ENERGETICALLY_VALIDATED` states. They carry no
scientific qualification, registry promotion or execution authorization.

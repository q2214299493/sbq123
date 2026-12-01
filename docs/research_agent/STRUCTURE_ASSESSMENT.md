# Coordinate visualization and configuration review

The Atomistic Strategy Specialist can request a Director-assigned comparison when the scientific objective calls for a closer look at a structure or local motif. The host reads bound inputs, measures geometry, renders the requested views and returns six independent assessment dimensions. Each configuration has its own open questions and disposition. The operation has no execution or scientific qualification authority.

## Reuse and gaps

| Existing capability | Reused behavior | Addition |
|---|---|---|
| ASE and the common wheel’s geometry extra | Coordinates, species, unit cells, CIF/XYZ/POSCAR parsing, minimum-image vectors, neighbor-list image offsets and element colors | Bounded single-frame input and explicit periodicity per configuration |
| Fe(110) CH+H figure exporter and Matplotlib visualization extra | Existing plot export remains available for its original fixed indices. The generic exporter uses the same plotting library. | Element-based display, shared orthographic cameras, per-structure support and adsorbate mappings |
| AdsMind generation and validation | Read original POSCAR and atom-role mappings; reuse the owning minimum cross-distance calculation. Stage proposals can retain their explicit site IDs and clean-slab digest. | Read-only comparison can inspect clean supports even when placement remains pending |
| VASP and pymatgen preflights, atomistic qualification | Retain package and operation-specific validation of real calculations | Coordinate inspection uses ASE and does not require pymatgen or infer electronic/ionic convergence |
| Retrieval ranking, reviewed external evidence, CatalystModelSpec | Existing Specialist search/read can inspect hash-bound hybrid results. Reviewed direct claims pass the existing transferability gate. Validate supplied CatalystModelSpec/2 against its packaged schema. | Distinguish direct literature, related literature, existing calculations, geometry hypotheses and unsupported assumptions |
| Director snapshots and artifact IO | Local contained paths, original bytes, source hashes, existing turn budget and journal | An optional named comparison in the existing recipe; its images and report are verified before return |

## Run from installed wheels

Install the matching common and MKM wheels with the common geometry and visualization extras. Run in an environment with ASE and Matplotlib. The CLI also works independently of a model.

```powershell
$digest = (Get-FileHash .\request.json -Algorithm SHA256).Hash.ToLower()
python -I -m sbq123.common.research_agent assess-structures --manifest request.json --sha256 $digest --out new-review
```

A request uses `version: structure-assessment/1`, a scientific `objective`, `sources` keyed by ID with relative paths and SHA-256 values, and one to six `candidates`. Optional `spec` names a registered CatalystModelSpec source. Use null for a transfer fixture without a scientific model spec. The audit closure package contains four complete example requests.

Each candidate declares an ID, descriptive `structure_kind` and `motif`, coordinate source, explicit `format` and three Boolean `pbc` flags. Supported formats are `vasp`, `cif` and `xyz`. Supply an ordered structure of 1–256 atoms; split trajectories into individual bound frames. For bulk, defect, interface, adsorption, co-adsorption, endpoint or NEB comparisons, describe the physical role in the request and keep atom identities stable. CIF indices follow the ASE-expanded cell. Compare frames in a common Cartesian basis. The renderer does not align independent crystal settings. Face normals use the first two lattice vectors; nonperiodic structures without a cell use Cartesian axes.

Supply one-based `support` and `adsorbate` arrays, a declared positive `minimum_separation_A` for the coarse clash screen, and nonempty `questions`. `representation: coordinates` displays supplied coordinates. `representation: schematic` displays the supplied substrate and the proposed support center, with an empty adsorbate list. Mark synthetic transfer inputs with `fixture: true`. Optional inputs include the following.

| Field | Meaning |
|---|---|
| `face`, `approach_radius_A` | Positive or negative face, radial width of a normal-direction access probe in Å |
| `axis`, `angles` | Directed pair of adsorbate indices for inclination to the face; triples with the angle at the middle index |
| `reference`, `reference_map`, `reference_tolerance_A` | Original substrate, ordered reference-to-current index map, displacement tolerance. Default 0.000001 Å tests coordinate identity. Same-cell maximum displacement is measured using minimum images. |
| `adsmind_metadata` | Exact metadata source for an existing generated pose. Substrate count, adsorbate identities and supplied substrate permutation must agree. Supplied motif ID, requested site class and available coordinate hashes must match. A slab digest requires a hash-matched reference. |
| `site_manifest`, `site_id` | Exact slab-bound explicit-site source for a clean structure. The bound entry supplies the support indices, fractional xy center and site class. Only a literal JSON `true` for `explicitly_validated` on that entry grants validated-site status. Other entries remain proposals and receive caution. |
| `evidence` | List of kind, note and source ID. Related literature is context only. Direct literature or an existing calculation needs a transferable reviewed record with matching claim type, objective scope, phase, setting, facet, conditions, motif and structure digest. The report takes its statement from that record. |
| `views`, `local_radius_A` (request-level) | Select global top/side, local top/side/3D or comparison using the names in the example requests. Default local radius is 4.5 Å. Each figure uses a common scale and camera across its panels. |

To delegate through `construct-atomistic`, register the request and its input IDs in the existing Director snapshot. Add `recipe.assessments = {"group_name":"request_source_id"}`. The model can issue `{"action":"assess","group":"group_name"}`; the host resolves all paths and verifies both bindings. Existing `build` and reviewed `adsorb` actions remain available for authorized generation. A repeated assessment request verifies the previously written artifacts. Standalone exports require a fresh directory. Invalid mappings, changed evidence or unverified direct transfer stop the affected request before publication.

## Interpreting the outputs

The package includes original structure and evidence bytes, the request and site definitions, per-atom source indices, a model spec reference when supplied, PNGs, camera matrices and a SHA-256 manifest. The source inventory maps each archived file back to its logical ID. Detection of periodic clashes includes self-images. Neighbor lines use a covalent-radius convention (1.15 times the sum), with edges ordered by atom indices and lattice offset. Global views draw edges between displayed primary-cell atoms. Local views enumerate atom images within the viewing radius along enabled periodic axes and retain the selected motif. Each contact joins two displayed instances. Diamonds distinguish translated copies, and labels on selected copies include the lattice offset. They describe geometric neighbors and carry no bond-order claim. Support and adsorbate outlines and index labels preserve their distinct roles even when they share the same element.

Structural screening, access probe, literature, calculations, uncertainty and readiness are reported separately. A minimum distance violation gives a rejection with one-based indices, image offset and distance. A schematic, transfer fixture, detected obstruction, missing substrate map or unsupported assumption merits caution. A clean coordinate screen can recommend a configuration for review. These dispositions apply to inspection. Computation, energetic stability and acceptance require the owning scientific workflow. The access cylinder tests atom centers above the highest support. It does not model a finite or flexible adsorbate approaching along a reactive pathway. Color and geometry alone cannot resolve a missing phase, site or atom mapping.

The report retains each transferable claim's source ID, source digest, claim ID and reviewed relationship. `supports` contributes positive support. `contradicts`, `refutes`, `disputes` and `opposes` trigger caution. Opposing claims in the same evidence dimension yield `contested`. Unclassified relationships also trigger caution. An independent geometric rejection can still apply.

## Limits of this assessment

The caller must check that `reference_tolerance_A` is physically meaningful. The axial access probe has no scientific validation for a periodic third axis or for left-handed surface conventions. A negative face reverses the access probe while the camera retains its positive-normal orientation. Projected atom labels can overlap in crowded views. Specialist assessment group names are available in the assigned recipe payload; the action instructions do not enumerate them individually.

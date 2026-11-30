# Evidence-grounded model construction

## Capability review before implementation

| Existing capability | Reuse and boundary |
| --- | --- |
| CatalystModelSpec v1 and Director delegation | Keep v1 assignments and qualification intact. Extend the versioned model contract for field-scoped conflicting evidence and a set of proposed surfaces. Share the existing session lifecycle and recorded model transport. |
| Fe(110) and AdsMind | The reviewed Fe construction path already handles a specified slab. It cannot resolve an unspecified carbide phase. Carbide adsorption needs explicit lattice-carbon roles and reviewed sites/templates. Use the existing detector and placement gate when those inputs exist. |
| Crystal acquisition and interpretation | Use the retrieval module's authorized sources. ASE reads CIF and POSCAR. NOMAD OPTIMADE entries provide ordered Cartesian coordinates, units and periodicity. Separate source identity from active-phase assignment. |
| Surface construction | Use ASE surface on an existing bulk cell. Miller indices refer to that exact basis. Keep the bulk origin for a named termination hypothesis. No second slab algorithm or pymatgen dependency is needed for these cuts. |
| Local coordination | ASE periodic neighbor lists can describe unlike-element contacts near the exposed face. Record the cutoff convention, atom indices and distances. A geometric contact has no activity authority. |
| Governance | Use the existing Research Session, hash-bound assignment, Proposer–Critic–Gate and receipt. Registry qualification and execution remain in their existing modules. The return is an unrelaxed model package. |

## Running the Specialist

Create or inspect an active Research Session with a ready task whose method is `atomistic_strategy`. Put the original natural-language question in the task objective. Give the Director a catalog of hash-bound source files and evidence cards. A construction assignment uses `atomistic-construction/1` and binds session ID, task ID and task fingerprint. Its bulk catalog declares the card, structure format, supported surface family and coordination elements. The catalog does not prescribe a Miller index, termination or candidate coordinates.

Run `python -I -m sbq123.common.research_agent construct-atomistic --db SESSION --task TASK --assignment ASSIGNMENT --sha256 DIGEST --out NEW_DIR` and select either `--model-config FILE` or `--script FILE`. The existing delegation budgets apply. The support envelope is fully occupied, ordered three-dimensional bulk models up to 128 atoms, signed low-index cuts and up to four generated candidates per delegation. Read POSCAR, CIF or an ordered OPTIMADE record. The Director controls file bindings. The Specialist can search, inspect, choose cuts, compare and revise within one delegation.

The whitelist owner can retrieve and hybrid-rank records before delegation. In a running session, search navigates the assigned evidence using the owner's BM25 function. Read returns hash-checked source information, deposited cell and composition, DOI/title, or the verified retrieval packet. Catalog notes are Director-supplied interpretations. There is no unrestricted online search or model-controlled file path. A deposited structure and a paper describing a similarly named phase can require separate crystallographic basis mapping.

## Output and scientific scope

`result.json` includes the CatalystModelSpec/2 field assessments, explicit source kinds and polarities, unresolved questions, per-surface hypotheses, comparisons, critique and candidate package. Each candidate binds its input and output SHA-256, construction basis, zero-based indices, initial rationale, signed source-cell Miller index, gap, actual cut offset, cell, plane normal and area. Candidates carry two-dimensional analysis periodicity; VASP's POSCAR encoding itself has no PBC flag. Source and generated structures use angstroms.

ASE constructs three oriented bulk repeats with 8 Å of vacuum on each side. The two gap choices select midpoints before the first or second distinct projected atomic plane in the input cell. These inexpensive screening sizes and gap choices have no convergence or equilibrium significance. Validation checks bulk and slab geometry, composition, signed input plane, area, vacuum, periodicity, overlaps and serialized coordinates. Coordination reports directed contacts between the assigned elements within the top 2.5 Å and 1.2 times summed ASE covalent radii. The overlap screen flags distances below 0.55 times summed radii. Image shifts disambiguate periodic neighbors. The report retains up to sixteen example contacts and the full count. These geometric descriptors are exploration criteria, not scientific acceptance rules.

AdsMind owns adsorption. Without an exact reviewed site manifest on a carbide it reports `explicit_site_label_required`. An optional placement recipe binds the slab and reviewed plan plus optional explicit site manifest by registered source ID. The existing placement owner validates its prerequisites, receipts and generated structures. The model supplies only a candidate ID. It cannot authorize an adsorption site, calculation, relaxation, stability judgment or active-site assignment.

The session retains the original delegation, a completed/failed research-task receipt and the Director's return hash. Inspect `turns.json` for the actual sequential model inputs, transport evidence, outputs and rejected actions. On replay, compare scientific specification, model bytes, evidence hashes, turn inputs and gate decisions. Fresh session and live transport identifiers are run-specific.

## Independent review question

For a proposed Fe–C pair on a bulk-truncated iron-carbide slab, which basis/origin mapping, surface composition and near-surface carbon occupancy, chemical potentials and condition-matched phase observations would establish correspondence to a reported termination? Which symmetry analysis, relaxation and site-resolved evidence would then distinguish different cleavage gaps or physical adsorption motifs? The candidate package records the inputs for that review.

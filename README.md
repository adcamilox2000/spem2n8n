# SPEM2n8n: Five-Metaclass Model-Driven Bridge (SPEM 2.0 to n8n)

Artifacts, metamodels, Eclipse Epsilon transformations, case models, reference runner, and empirical data for:

> **SPEM2n8n: A Five-Metaclass Model-Driven Bridge from Abridged SPEM Process Models to n8n Workflows**  
> Adrián Camilo Bergaño Ortega, Yeixon Julián Gembuel, Jonathan David Guejia Burbano  
> Advisor: Prof. Julio Ariel Hurtado Alegría — Systems Engineering, Universidad del Cauca (2026)

## Repository Structure

```text
.
├── paper/                          # IEEEtran short paper (LaTeX source + PDF)
│   ├── main.tex
│   ├── references.bib
│   └── main.pdf
├── poster/                         # A0 institutional poster (841 x 1189 mm, LaTeX + PDF)
│   ├── poster_speM2n8n.tex
│   ├── fig_gemini.png
│   ├── escudo_unicauca.png
│   └── poster_speM2n8n.pdf
└── spem2n8n/                       # Executable MDE prototype & empirical dataset
    ├── metamodels/
    │   ├── spem.ecore              # Source SPEM 2.0 metamodel (5 subpackages)
    │   ├── n8n.emf                 # Target n8n metamodel in EMFatic (5 classes)
    │   └── n8n.ecore               # Target n8n metamodel in Ecore XMI
    ├── transformations/
    │   ├── SPEM2n8n.etl            # M2M rules (Activity2Workflow, TaskUse2Node, ...)
    │   ├── n8n2JSON.egl            # M2T template emitting importable n8n JSON
    │   └── build.xml               # Apache Ant build script for Eclipse Epsilon
    ├── models/
    │   ├── process_a_scrum.xmi     # Case A: Agile Scrum sprint (with cycle edge)
    │   └── process_b_rup_design.xmi# Case B: Structured RUP Design (2 phases)
    ├── scripts/
    │   └── run_spem2n8n.py         # Deterministic Python stdlib runner & validator
    └── output/
        ├── process_a_scrum.n8n.xmi
        ├── process_a_scrum.json
        ├── process_b_rup_design.n8n.xmi
        ├── process_b_rup_design.json
        └── metrics_summary.json    # Empirical Loss_elem, Loss_struct, Comp_n8n data
```

## Five-Metaclass Bridge (*Empalme*)

| Empalme Metaclass | SPEM Projection (`spem.ecore`) | n8n Target (`n8n.ecore`) |
|---|---|---|
| `Process` | `DeliveryProcess` / `Activity` | `Workflow` (`name`, `executionOrder="v1"`) |
| `Task` | `TaskUse -> TaskDefinition` | `Node` (`<<Trigger>>`, `<<Action>>`, `<<Core>>`) |
| `ControlFlow` | Acyclic `WorkBreakDownElement.next` | `Connection` (`source`, `target`, ports) |
| `WorkProduct` | `WorkProductUse` (`inputs`/`outputs`) | `Parameter` (inside `Node`) |
| `Role` | `RoleUse` (`performer`) | `Credential` placeholder (inside `Node`) |

**Explicit scope exclusions:** cyclic back-edges, non-`main` AI cluster connections, runtime expressions (`={{ ... }}`), and SPEM variability (`VariabilityElement` / `MethodConfiguration`).

## Reproducing the Prototype & Empirical Metrics

### 1. Deterministic Python Reference Runner (No External Dependencies)

Requires Python 3.10+ (standard library only):

```bash
python3 spem2n8n/scripts/run_spem2n8n.py --all --validate
```

*(In Fish shell: the exact same command works directly.)*

This validates `spem.ecore` and `n8n.ecore` conformance, runs the ETL/EGL mapping logic on both XMI models, checks DAG acyclicity, unique UUIDv5 identifiers, and `executionOrder == "v1"`, and writes `spem2n8n/output/metrics_summary.json`.

### 2. Native Eclipse Epsilon Execution

With Eclipse Modeling Tools + Epsilon installed and JVM configured, execute `spem2n8n/transformations/build.xml` (`run-all` target) inside Eclipse Ant.

## Summary of Empirical Findings

| Metric | Process A (Scrum) | Process B (RUP Design) |
|---|---|---|
| Source Elements ($\|E_{\mathrm{SPEM}}\|$) | 21 (0 `Phase`, 1 cycle) | 40 (2 `Phase`, 0 cycles) |
| Mapped Elements ($\|E_{\mathrm{mapped}}\|$) | 12 (4 nodes, 3 connections) | 22 (6 nodes, 5 connections) |
| Element Loss ($\mathrm{Loss}_{\mathrm{elem}}$) | **9** (57.1% preserved) | **18** (55.0% preserved) |
| Structural Flattening ($\mathrm{Loss}_{\mathrm{struct}}$) | **11** | **27** (2.45x higher) |
| Target Completeness ($\mathrm{Comp}_{\mathrm{n8n}}$) | **0.250 (25.0%)** (`4/16`) | **0.250 (25.0%)** (`6/24`) |

*Honesty boundary:* Native execution of `build.xml` inside Eclipse Epsilon (JVM) could not run locally because Eclipse/JVM were absent on the workstation; automated outputs and metrics were produced and verified via `scripts/run_spem2n8n.py` against the actual `.ecore` and `.xmi` models.

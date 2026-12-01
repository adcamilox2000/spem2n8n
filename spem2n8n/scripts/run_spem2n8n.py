#!/usr/bin/env python3
"""Deterministic reference runner, validator, and metric evaluator for SPEM2n8n.

Mirrors SPEM2n8n.etl (M2M) and n8n2JSON.egl (M2T) over Eclipse EMF XMI inputs
conforming to spem.ecore and emits:
  - output/<case>.n8n.xmi   (conforming to n8n.ecore)
  - output/<case>.json      (importable n8n workflow JSON)
  - output/metrics_summary.json (Eq. 1 and Eq. 2 counts)
"""

from __future__ import annotations

import argparse
import json
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
XMI_NS = "http://www.omg.org/XMI"
N8N_NS = "http://n8n.io/workflow/1.0"
ECORE_NS = "http://www.eclipse.org/emf/2002/Ecore"

UUID_NAMESPACE = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")


@dataclass
class SpemElement:
    """In-memory representation of a parsed XMI element."""

    xmi_path: str
    tag: str
    xsi_type: str
    name: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[SpemElement] = field(default_factory=list)


@dataclass
class N8nParameter:
    key: str
    value: str


@dataclass
class N8nCredential:
    cred_type: str
    cred_name: str


@dataclass
class N8nNode:
    id: str
    name: str
    type: str
    stereotype: str
    parameters: list[N8nParameter] = field(default_factory=list)
    credentials: list[N8nCredential] = field(default_factory=list)


@dataclass
class N8nConnection:
    source: N8nNode
    target: N8nNode
    out_port: int = 0
    in_port: int = 0


@dataclass
class N8nWorkflow:
    name: str
    execution_order: str = "v1"
    nodes: list[N8nNode] = field(default_factory=list)
    connections: list[N8nConnection] = field(default_factory=list)


def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def short_type(raw_type: str) -> str:
    return raw_type.split(":", 1)[1] if ":" in raw_type else raw_type


def clean_name(name: str | None, fallback: str = "Element") -> str:
    if not name or not name.strip():
        return fallback
    return name.strip().replace(" ", "_")


def deterministic_uuid(seed: str) -> str:
    return str(uuid.uuid5(UUID_NAMESPACE, seed))


def load_ecore_metaclasses(ecore_path: Path) -> set[str]:
    """Extract all EClass names declared in an Ecore metamodel file."""
    tree = ET.parse(ecore_path)
    root = tree.getroot()
    classes: set[str] = set()
    for elem in root.iter():
        if strip_ns(elem.tag) == "eClassifiers":
            xtype = elem.attrib.get(f"{{{XSI_NS}}}type", "")
            if short_type(xtype) == "EClass" and "name" in elem.attrib:
                classes.add(elem.attrib["name"])
    return classes


def parse_spem_xmi(xmi_path: Path, valid_spem_classes: set[str]) -> tuple[SpemElement, dict[str, SpemElement]]:
    """Parse SPEM XMI and index every node by its EMF containment path."""
    tree = ET.parse(xmi_path)
    xml_root = tree.getroot()
    by_path: dict[str, SpemElement] = {}

    def build(node: ET.Element, emf_path: str) -> SpemElement:
        xsi_raw = node.attrib.get(f"{{{XSI_NS}}}type", "")
        inferred_type = short_type(xsi_raw) if xsi_raw else strip_ns(node.tag)
        if emf_path != "/" and xsi_raw and inferred_type not in valid_spem_classes:
            raise ValueError(f"Unknown SPEM EClass '{xsi_raw}' at {emf_path}")

        el = SpemElement(
            xmi_path=emf_path,
            tag=strip_ns(node.tag),
            xsi_type=inferred_type,
            name=node.attrib.get("name", ""),
            attrs={k: v for k, v in node.attrib.items() if not k.startswith("{")},
        )
        by_path[emf_path] = el

        tag_counts: dict[str, int] = {}
        for child in node:
            ctag = strip_ns(child.tag)
            idx = tag_counts.get(ctag, 0)
            tag_counts[ctag] = idx + 1
            prefix = "//" if emf_path == "/" else f"{emf_path}/"
            child_path = f"{prefix}@{ctag}.{idx}"
            el.children.append(build(child, child_path))
        return el

    root_el = build(xml_root, "/")
    validate_spem_constraints(root_el, by_path)
    return root_el, by_path


def validate_spem_constraints(root: SpemElement, by_path: dict[str, SpemElement]) -> None:
    """Validate structural references and mandatory spem.ecore multiplicities."""
    ref_attrs = ("linkTask", "linkRole", "linkWorkProduct", "linkedProcessElement",
                 "next", "performer", "participant", "inputs", "outputs",
                 "processPerformer", "processParameter")

    def walk(el: SpemElement) -> None:
        if el.xsi_type == "TaskDefinition":
            if not el.attrs.get("performer", "").strip():
                raise ValueError(
                    f"spem.ecore constraint violated: TaskDefinition '{el.name}' missing mandatory performer"
                )
        for attr in ref_attrs:
            raw = el.attrs.get(attr, "").strip()
            if not raw:
                continue
            for ref in raw.split():
                if ref not in by_path:
                    raise ValueError(
                        f"Dangling XMI reference '{ref}' in {attr} of {el.xsi_type} '{el.name}'"
                    )
        for ch in el.children:
            walk(ch)

    walk(root)


def collect_task_uses(activity: SpemElement) -> list[SpemElement]:
    """Recursively flatten TaskUse nodes inside DeliveryProcess / Phase / Iteration."""
    tasks: list[SpemElement] = []
    for ch in activity.children:
        if ch.xsi_type == "TaskUse":
            tasks.append(ch)
        elif ch.xsi_type in ("Activity", "Phase", "Iteration", "Process", "DeliveryProcess"):
            tasks.extend(collect_task_uses(ch))
    return tasks


def collect_all_by_type(root: SpemElement, *xsi_types: str) -> list[SpemElement]:
    found: list[SpemElement] = []

    def walk(el: SpemElement) -> None:
        if el.xsi_type in xsi_types:
            found.append(el)
        for ch in el.children:
            walk(ch)

    walk(root)
    return found


def infer_stereotype(
    task: SpemElement, acyclic_edges: list[tuple[SpemElement, SpemElement]]
) -> str:
    has_acyclic_incoming = any(tgt.xmi_path == task.xmi_path for _, tgt in acyclic_edges)
    if not has_acyclic_incoming:
        return "<<Trigger>>"
    tokens = clean_name(task.name).lower().split("_")
    if any(tok in ("approve", "gate", "decide", "if") for tok in tokens):
        return "<<Core>>"
    return "<<Action>>"


def infer_node_type(task_name: str, stereotype: str) -> str:
    if stereotype == "<<Trigger>>":
        return "n8n-nodes-base.webhook"
    if stereotype == "<<Core>>":
        return "n8n-nodes-base.if"
    nm = task_name.lower()
    if any(k in nm for k in ("review", "daily", "standup", "retro", "notify", "slack")):
        return "n8n-nodes-base.slack"
    return "n8n-nodes-base.httpRequest"


def infer_cred_type(role_name: str) -> str:
    nm = role_name.lower()
    if any(k in nm for k in ("review", "scrum", "master")):
        return "slackApi"
    return "httpHeaderAuth"


def type_version_for(node_type: str) -> int:
    if node_type == "n8n-nodes-base.httpRequest":
        return 4
    return 2


def run_spem2n8n_etl(
    root: SpemElement, by_path: dict[str, SpemElement]
) -> tuple[N8nWorkflow, list[tuple[SpemElement, SpemElement]], list[tuple[SpemElement, SpemElement]]]:
    """Execute the five SPEM2n8n ETL rules deterministically."""
    processes = collect_all_by_type(root, "DeliveryProcess", "Process")
    if not processes:
        raise ValueError("No root DeliveryProcess or Process found in SPEM model")
    proc = processes[0]

    all_tasks = collect_task_uses(proc)
    role_uses = collect_all_by_type(root, "RoleUse")
    wp_uses = collect_all_by_type(root, "WorkProductUse")

    # Detect acyclic ordering and cyclic back-edges along TaskUse.next
    visited_order: list[SpemElement] = []
    acyclic_edges: list[tuple[SpemElement, SpemElement]] = []
    back_edges: list[tuple[SpemElement, SpemElement]] = []

    entry = next(
        (t for t in all_tasks if not any(o.attrs.get("next") == t.xmi_path for o in all_tasks)),
        all_tasks[0] if all_tasks else None,
    )
    current = entry
    while current is not None and current not in visited_order:
        visited_order.append(current)
        next_path = current.attrs.get("next")
        if next_path and next_path in by_path and by_path[next_path].xsi_type == "TaskUse":
            nxt = by_path[next_path]
            if nxt in visited_order:
                back_edges.append((current, nxt))
                break
            acyclic_edges.append((current, nxt))
            current = nxt
        else:
            break

    wf = N8nWorkflow(name=clean_name(proc.name, "SPEM_Workflow"), execution_order="v1")
    node_map: dict[str, N8nNode] = {}
    used_role_uses: set[str] = set()
    used_wp_uses: set[str] = set()

    # Rule 2: TaskUse2Node + @lazy WorkProduct2Parameter & RoleUse2Credential
    for task in all_tasks:
        t_name = clean_name(task.name)
        stereo = infer_stereotype(task, acyclic_edges)
        node = N8nNode(
            id=deterministic_uuid(f"{wf.name}::{t_name}"),
            name=t_name,
            type=infer_node_type(t_name, stereo),
            stereotype=stereo,
        )
        if stereo == "<<Trigger>>":
            node.parameters.append(N8nParameter(key="path", value="<context-required>"))
        if stereo == "<<Core>>":
            node.parameters.append(N8nParameter(key="conditions", value="={{$json.approved}}"))

        # Explicit WorkProductUse elements linked to this TaskUse
        for wpu in wp_uses:
            if wpu.attrs.get("linkedProcessElement") == task.xmi_path:
                wp_def_path = wpu.attrs.get("linkWorkProduct", "")
                wp_name = (
                    clean_name(by_path[wp_def_path].name)
                    if wp_def_path in by_path
                    else clean_name(wpu.name)
                )
                node.parameters.append(N8nParameter(key=f"artifact:{clean_name(wpu.name)}", value=wp_name))
                used_wp_uses.add(wpu.xmi_path)

        task_def_path = task.attrs.get("linkTask", "")
        if task_def_path in by_path:
            tdef = by_path[task_def_path]
            existing_vals = {p.value for p in node.parameters}
            for wp_ref in tdef.attrs.get("inputs", "").split():
                wp_nm = clean_name(by_path[wp_ref].name)
                if wp_nm not in existing_vals:
                    node.parameters.append(N8nParameter(key=f"input:{wp_nm}", value=wp_nm))
                    existing_vals.add(wp_nm)
            for wp_ref in tdef.attrs.get("outputs", "").split():
                wp_nm = clean_name(by_path[wp_ref].name)
                if wp_nm not in existing_vals:
                    node.parameters.append(N8nParameter(key=f"output:{wp_nm}", value=wp_nm))
                    existing_vals.add(wp_nm)

            perf_ref = tdef.attrs.get("performer", "")
            if perf_ref in by_path:
                matching_ru = next((ru for ru in role_uses if ru.attrs.get("linkRole") == perf_ref), None)
                if matching_ru is not None:
                    used_role_uses.add(matching_ru.xmi_path)
                    if stereo != "<<Core>>":
                        r_name = clean_name(by_path[perf_ref].name)
                        node.credentials.append(
                            N8nCredential(cred_type=infer_cred_type(r_name), cred_name=f"<role:{r_name}>")
                        )

        wf.nodes.append(node)
        node_map[task.xmi_path] = node

    # Rule 3: Next2Connection (acyclic only)
    for src, tgt in acyclic_edges:
        wf.connections.append(N8nConnection(source=node_map[src.xmi_path], target=node_map[tgt.xmi_path]))

    return wf, acyclic_edges, back_edges


def serialize_n8n_xmi(wf: N8nWorkflow, out_xmi: Path) -> None:
    """Serialize N8nWorkflow as XMI conforming to n8n.ecore."""
    ET.register_namespace("xmi", XMI_NS)
    ET.register_namespace("n8n", N8N_NS)
    root = ET.Element(
        f"{{{N8N_NS}}}Workflow",
        {
            f"{{{XMI_NS}}}version": "2.0",
            "name": wf.name,
            "executionOrder": wf.execution_order,
        },
    )
    node_index: dict[str, int] = {}
    for idx, node in enumerate(wf.nodes):
        node_index[node.name] = idx
        n_el = ET.SubElement(
            root,
            "nodes",
            {
                "id": node.id,
                "name": node.name,
                "type": node.type,
                "stereotype": node.stereotype,
            },
        )
        for p in node.parameters:
            ET.SubElement(n_el, "parameters", {"key": p.key, "value": p.value})
        for c in node.credentials:
            ET.SubElement(n_el, "credentials", {"credType": c.cred_type, "credName": c.cred_name})

    for conn in wf.connections:
        ET.SubElement(
            root,
            "connections",
            {
                "source": f"//@nodes.{node_index[conn.source.name]}",
                "target": f"//@nodes.{node_index[conn.target.name]}",
                "outPort": str(conn.out_port),
                "inPort": str(conn.in_port),
            },
        )

    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    tree.write(out_xmi, encoding="utf-8", xml_declaration=True)


def validate_n8n_xmi(xmi_path: Path, valid_n8n_classes: set[str]) -> None:
    """Verify serialized .n8n.xmi conforms to n8n.ecore structural features."""
    required = {"Workflow", "Node", "Connection", "Parameter", "Credential"}
    if not required.issubset(valid_n8n_classes):
        raise ValueError(f"n8n.ecore missing classes: {required - valid_n8n_classes}")
    root = ET.parse(xmi_path).getroot()
    if strip_ns(root.tag) != "Workflow":
        raise ValueError(f"Root element of {xmi_path} is not Workflow")
    nodes = [ch for ch in root if ch.tag == "nodes"]
    conns = [ch for ch in root if ch.tag == "connections"]
    for c in conns:
        for attr in ("source", "target"):
            ref = c.attrib.get(attr, "")
            if not ref.startswith("//@nodes."):
                raise ValueError(f"Invalid n8n XMI reference {ref}")
            idx = int(ref.split(".")[-1])
            if not (0 <= idx < len(nodes)):
                raise ValueError(f"Out-of-bounds n8n XMI reference {ref}")


def render_n8n_json(wf: N8nWorkflow) -> dict[str, Any]:
    """Mirror n8n2JSON.egl (M2T) cleanly."""
    nodes_json: list[dict[str, Any]] = []
    for idx, n in enumerate(wf.nodes):
        node_obj: dict[str, Any] = {
            "id": n.id,
            "name": n.name,
            "type": n.type,
            "typeVersion": type_version_for(n.type),
            "position": [250 + idx * 260, 300],
            "parameters": {p.key: p.value for p in n.parameters},
        }
        if n.credentials:
            node_obj["credentials"] = {
                c.cred_type: {"id": c.cred_name, "name": c.cred_name}
                for c in n.credentials
            }
        nodes_json.append(node_obj)

    connections_json: dict[str, Any] = {}
    for c in wf.connections:
        src_entry = connections_json.setdefault(c.source.name, {"main": [[]]})
        src_entry["main"][0].append({"node": c.target.name, "type": "main", "index": c.in_port})

    return {
        "name": wf.name,
        "nodes": nodes_json,
        "connections": connections_json,
        "settings": {"executionOrder": wf.execution_order},
    }


def validate_n8n_json(payload: dict[str, Any]) -> None:
    """Assert structural integrity of generated n8n workflow JSON."""
    for key in ("name", "nodes", "connections", "settings"):
        if key not in payload:
            raise ValueError(f"Missing top-level n8n JSON key: {key}")
    if payload["settings"].get("executionOrder") != "v1":
        raise ValueError("settings.executionOrder must equal 'v1'")

    ids = [n["id"] for n in payload["nodes"]]
    names = [n["name"] for n in payload["nodes"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate node UUIDs detected")
    if len(names) != len(set(names)):
        raise ValueError("Duplicate node names detected (would corrupt n8n connections map)")

    name_set = set(names)
    adj: dict[str, list[str]] = {n: [] for n in names}
    for src, ports in payload["connections"].items():
        if src not in name_set:
            raise ValueError(f"Connection source '{src}' does not exist in nodes[]")
        for edge in ports.get("main", [[]])[0]:
            tgt = edge["node"]
            if tgt not in name_set:
                raise ValueError(f"Connection target '{tgt}' does not exist in nodes[]")
            adj[src].append(tgt)

    # Check acyclicity (DAG)
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(u: str) -> None:
        visiting.add(u)
        for v in adj[u]:
            if v in visiting:
                raise ValueError(f"Cycle detected in generated n8n JSON at edge {u} -> {v}")
            if v not in visited:
                dfs(v)
        visiting.remove(u)
        visited.add(u)

    for n in names:
        if n not in visited:
            dfs(n)


def compute_metrics(
    root: SpemElement,
    by_path: dict[str, SpemElement],
    wf: N8nWorkflow,
    acyclic_edges: list[tuple[SpemElement, SpemElement]],
    back_edges: list[tuple[SpemElement, SpemElement]],
) -> dict[str, Any]:
    """Compute Eqs. (1) and (2): Loss_elem, Loss_struct, and Comp_n8n."""
    procs = collect_all_by_type(root, "DeliveryProcess", "Process")
    phases = collect_all_by_type(root, "Phase", "Iteration")
    task_uses = collect_all_by_type(root, "TaskUse")
    role_uses = collect_all_by_type(root, "RoleUse")
    wp_uses = collect_all_by_type(root, "WorkProductUse")
    task_defs = collect_all_by_type(root, "TaskDefinition")
    role_defs = collect_all_by_type(root, "RoleDefinition")
    wp_defs = collect_all_by_type(root, "WorkProductDefinition")
    total_next = len(acyclic_edges) + len(back_edges)

    e_spem = (
        len(procs) + len(phases) + len(task_uses) + total_next
        + len(role_uses) + len(wp_uses)
        + len(task_defs) + len(role_defs) + len(wp_defs)
    )
    e_mapped = (
        len(procs) + len(task_uses) + len(acyclic_edges)
        + len(role_uses) + len(wp_uses)
    )
    loss_elem = e_spem - e_mapped

    # Structural relationships flattened (R_flat):
    # 1) performer->Credential flattening per TaskDefinition (mapped to technical token ref)
    # 2) TaskDefinition.participant collaborations dropped
    # 3) Typed TaskDefinition inputs/outputs collapsed into untyped string parameters
    # 4) Phase -> child TaskUse containment flattened
    performer_flattened = sum(1 for td in task_defs if td.attrs.get("performer"))
    participant_dropped = sum(len(td.attrs.get("participant", "").split()) for td in task_defs)
    dataflow_flattened = sum(
        len(td.attrs.get("inputs", "").split()) + len(td.attrs.get("outputs", "").split())
        for td in task_defs
    )
    phase_flattened = sum(len(collect_task_uses(ph)) for ph in phases)
    loss_struct = performer_flattened + participant_dropped + dataflow_flattened + phase_flattened

    # Target completeness (Comp_n8n): 4 required runtime fields per generated node:
    # (1) node type binding, (2) endpoint URL/path/channel or rule params,
    # (3) onError policy, (4) real credential vault ID / trigger schedule / typed condition schema
    f_required = 4 * len(wf.nodes)
    f_populated = len(wf.nodes)  # Only tentative node.type binding comes from SPEM without placeholders
    comp_n8n = round(f_populated / f_required, 4) if f_required else 0.0

    return {
        "workflow_name": wf.name,
        "spem_counts": {
            "DeliveryProcess": len(procs),
            "Phase_Iteration": len(phases),
            "TaskUse": len(task_uses),
            "Next_edges_total": total_next,
            "Next_edges_acyclic": len(acyclic_edges),
            "Next_edges_cyclic_excluded": len(back_edges),
            "RoleUse": len(role_uses),
            "WorkProductUse": len(wp_uses),
            "TaskDefinition": len(task_defs),
            "RoleDefinition": len(role_defs),
            "WorkProductDefinition": len(wp_defs),
        },
        "n8n_counts": {
            "Workflow": 1,
            "Nodes": len(wf.nodes),
            "Connections": len(wf.connections),
            "Parameters": sum(len(n.parameters) for n in wf.nodes),
            "Credentials": sum(len(n.credentials) for n in wf.nodes),
        },
        "metrics": {
            "E_SPEM": e_spem,
            "E_mapped": e_mapped,
            "Loss_elem": loss_elem,
            "preservation_pct": round(100.0 * e_mapped / e_spem, 1) if e_spem else 0.0,
            "Loss_struct": loss_struct,
            "Loss_struct_breakdown": {
                "performer_to_credential": performer_flattened,
                "participant_dropped": participant_dropped,
                "dataflow_io_flattened": dataflow_flattened,
                "phase_hierarchy_flattened": phase_flattened,
            },
            "F_populated": f_populated,
            "F_required": f_required,
            "Comp_n8n": comp_n8n,
            "Comp_n8n_pct": round(100.0 * comp_n8n, 1),
        },
    }


def main() -> None:
    base_dir = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Run and validate SPEM2n8n ETL+EGL pipeline.")
    parser.add_argument("--all", action="store_true", help="Run both Scrum and RUP Design cases")
    parser.add_argument("--validate", action="store_true", help="Run strict Ecore & n8n JSON checks")
    args = parser.parse_args()

    valid_spem = load_ecore_metaclasses(base_dir / "metamodels" / "spem.ecore")
    valid_n8n = load_ecore_metaclasses(base_dir / "metamodels" / "n8n.ecore")

    cases = [
        ("process_a_scrum", base_dir / "models" / "process_a_scrum.xmi"),
        ("process_b_rup_design", base_dir / "models" / "process_b_rup_design.xmi"),
    ]
    if not args.all:
        cases = cases[:1]

    out_dir = base_dir / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {}

    for case_id, xmi_path in cases:
        root, by_path = parse_spem_xmi(xmi_path, valid_spem)
        wf, acyclic_edges, back_edges = run_spem2n8n_etl(root, by_path)

        out_xmi = out_dir / f"{case_id}.n8n.xmi"
        serialize_n8n_xmi(wf, out_xmi)

        out_json_path = out_dir / f"{case_id}.json"
        payload = render_n8n_json(wf)
        out_json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

        if args.validate:
            validate_n8n_xmi(out_xmi, valid_n8n)
            validate_n8n_json(payload)

        summary[case_id] = compute_metrics(root, by_path, wf, acyclic_edges, back_edges)

    metrics_path = out_dir / "metrics_summary.json"
    metrics_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""IR -> runnable ALFWorld ESSA spec (C+P+M; deterministic; NEVER reads golden).

The ALFWorld sibling of compile.py (telecom) / compile_toolsandbox.py. Reads a
workspace's ir/{workflow_ir,tools_ir}.json (emitted by gen_ir.py against
alfworld_data/) and writes <WS>/compile_alf/{task_specs.json, subtask_specs.json}
in the format consumed by ESSAAgent (LightWM-teamwork, memory/ESSA layout).

Run the result:  ESSA_SPEC_DIR=<WS>/compile_alf  bash scripts/run_essa_with_local_model.sh ...

IR shapes (see alfworld_data/prompt.md):
  workflow_ir: {"families": {"<task_type>": {goal_template, state_fields, init_rules, sequence}}}
  tools_ir:    "<SUBTASK_TYPE>": {goal_template, context_fields, memory_fields, return_fields,
                                  done_when_all, base_actions, executor_rules, state_ops,
                                  caller_mapping}

Lints (all repairs logged; structure is repaired, text is preserved):
  A1  family keys must be the 6 canonical ALFWorld task types; unknown dropped, missing reported
  A2  every sequence step's subtask_type must exist in tools_ir; else drop step; empty seq drops family
  A3  every produces-field is added to the family's state_fields (returned values written to an
      undeclared macro field are silently dropped by the runtime)
  A4  canonical macro fields the runtime observer parses into (goal, target_object, agent_position,
      inventory, all_receptacles, target_receptacle_id) are force-declared per family
  A5  done_when_all entries must be 'return.<f>' with f declared AND settable by a state_op;
      else rewritten to the first settable return field (unsatisfiable done = a hung subtask)
  A6  state_ops: op must be set/list_remove/list_append_unique; path must be return./memory. and
      the field is auto-declared in the right section; patch_ops_policy.allowed is generated from
      state_ops (the IR never emits it)
  A7  executor_rules truncated to 3 (the runtime only reads the first 3)
  A8  base_actions normalized to {action, when}; commands with a verb outside the ALFWorld
      vocabulary are dropped (the env answers them with 'Nothing happens.')
  A9  caller_mapping targets are auto-declared (context for inject, memory for map); a mapping
      whose source field exists in no family using the subtask is logged
  A10 SEARCH_* subtasks are forced onto the frontier pattern: memory.unsearched_receptacle_ids
      declared, seeded from all_receptacles, with a gated list_remove op
  A11 TAKE_OBJECT/TAKE_OBJECT_SECONDARY must declare return.inventory (the runtime's done-veto
      inspects it); auto-added with a pickup-gated set op
  A12 goal_template placeholders not present in macro state_fields are logged (runtime renders "")
  A13 sys_output_format + operation_space are always generated from state_ops; the return section
      always carries subtask_accomplished; core always carries subtask_type/status/step_count
  A17 a set op on return.moved_* must require the DESTINATION to be the target receptacle
      (memory.target_receptacle_id) in its precondition — the action legalizer can rewrite an
      inadmissible 'move X to <target>' into 'move X to <current receptacle>', and an untied
      precondition records that wrong-destination move as success (done fires, task lost)
  A16 a set op on a return.*location* path must write '<object id> at <receptacle id>' —
      the runtime evidence gate rejects values without the concrete object id, so a
      receptacle-only value can never land; the op's value template is overwritten
  A14 the Executor prompt only shows core/memory/return — context is caller-plumbing it never
      sees. Every inject_context_from_task_state entry is mirrored into map_context_to_memory
      (memory field auto-declared), and 'context.<f>' references in executor_rules are rewritten
      to 'memory.<f>' (a context reference = an executor rule that can never match)
  A15 goal_template placeholders are rendered ONCE at episode reset from macro state; a
      placeholder for a field only produced later renders "" forever. Such templates are
      replaced with the subtask type's human name

K repairs (run-log feedback loop; same discipline as telecom compile.py):
  <WS>/repairs.json (from distill_alfworld.py + analyze_runlog_alf.py) is auto-injected when
  present (skip with --no-repairs, override with --repairs). Injection is WRITE-SCOPE LOCKED to
  two text surfaces of an existing subtask type:
    field=executor_rules  -> REPLACES executor_sys_rules (max 3 rules; runtime reads only 3)
    field=operation_note  -> APPENDS one line to operation_space under [EXPERIENCE NOTES]
  Anything else (STRUCTURAL, unknown subtask, unknown field) is reported and skipped — the loop
  self-evolves text but never drifts the structure.

Provenance: ir/provenance.json (written by gen_ir.py, records whether golden was attached) is
copied into compile_alf/ so the golden-assisted flag follows the spec to eval.

Run:  python3 compile_alfworld.py --input GPT_ALF
      (reads GPT_ALF/ir/, writes GPT_ALF/compile_alf/)
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

FAMILIES = [
    "pick_and_place_simple",
    "look_at_obj_in_light",
    "pick_clean_then_place_in_recep",
    "pick_cool_then_place_in_recep",
    "pick_heat_then_place_in_recep",
    "pick_two_obj_and_place",
]

# Macro fields the runtime observer writes into / reads from (AlfworldObserver).
CANONICAL_MACRO_FIELDS = {
    "goal": "string",
    "target_object": "string (surface form, e.g. apple)",
    "target_receptacle": "string (surface form, e.g. desk)",
    "target_receptacle_id": "string|null (a concrete destination id, e.g. 'desk 1'; deterministic: choose the smallest number)",
    "all_receptacles": "list[string] (extract from initial observation)",
    "agent_position": "string|null (best effort, from observation)",
    "inventory": "list[string] (update using observation after inventory/take/move)",
}

ALLOWED_OPS = {"set", "list_remove", "list_append_unique"}

ACTION_VERBS = (
    "inventory", "look", "help", "go to ", "open ", "close ", "take ",
    "move ", "use ", "heat ", "clean ", "cool ", "slice ", "examine ",
)

repairs: list[str] = []


def log(tag: str, msg: str) -> None:
    line = f"[{tag}] {msg}"
    repairs.append(line)
    print(line)


def _abs(p: str) -> str:
    return p if os.path.isabs(p) else os.path.join(HERE, p)


def _as_list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _field_of(path: str) -> tuple[str, str]:
    """'return.target_object_location' -> ('return', 'target_object_location')."""
    seg, _, field = str(path).partition(".")
    return seg, field


# ---------------------------------------------------------------------------
# Subtask compilation
# ---------------------------------------------------------------------------

def compile_subtask(stype: str, ir: dict, macro_fields_by_family: dict[str, set],
                    produced_fields: set) -> dict:
    ctx = dict(ir.get("context_fields") or {})
    mem = dict(ir.get("memory_fields") or {})
    ret = dict(ir.get("return_fields") or {})

    # --- A6: state_ops -> validated op list + auto-declared fields -----------
    ops: list[dict] = []
    for op in _as_list(ir.get("state_ops")):
        if not isinstance(op, dict):
            continue
        kind = str(op.get("op") or "").strip()
        path = str(op.get("path") or "").strip()
        seg, field = _field_of(path)
        if kind not in ALLOWED_OPS:
            log("A6", f"{stype}: drop state_op {op.get('name')!r} — unsupported op {kind!r}")
            continue
        if seg not in ("return", "memory") or not field:
            log("A6", f"{stype}: drop state_op {op.get('name')!r} — bad path {path!r}")
            continue
        target = ret if seg == "return" else mem
        if field not in target:
            target[field] = [] if kind != "set" else None
            log("A6", f"{stype}: auto-declare {seg}.{field} (referenced by state_op {op.get('name')!r})")
        value = str(op.get("value") or "")
        precond = str(op.get("precondition") or "")
        # A17: wrong-destination moves must not be recorded as success
        if kind == "set" and field.startswith("moved_") and "target_receptacle_id" not in precond:
            precond = ('OBSERVATION matches "You move the <object_id> to the <receptacle_id>." AND '
                       '<receptacle_id> equals memory.target_receptacle_id (a move to any OTHER '
                       'receptacle is NOT success — output {"patch_ops":[]} for it)')
            log("A17", f"{stype}: tie {path} precondition to memory.target_receptacle_id")
        # A16: the runtime gate on location writes demands the concrete object id
        if kind == "set" and "location" in field and " at " not in value:
            value = ('"<concrete object id> at <receptacle id>" — BOTH parts REQUIRED, '
                     'e.g. "alarmclock 1 at desk 2" (a receptacle-only value is rejected)')
            log("A16", f"{stype}: force '<object id> at <receptacle id>' value format on {path}")
        ops.append({
            "name": str(op.get("name") or f"op_{len(ops)}"),
            "precondition": precond,
            "op": kind, "path": path,
            "value": value,
        })

    # --- A10: frontier pattern for SEARCH_* subtasks --------------------------
    if stype.startswith("SEARCH"):
        if "unsearched_receptacle_ids" not in mem:
            mem["unsearched_receptacle_ids"] = []
            log("A10", f"{stype}: force memory.unsearched_receptacle_ids (frontier pattern)")
        if not any(o["op"] == "list_remove" and o["path"] == "memory.unsearched_receptacle_ids" for o in ops):
            ops.append({
                "name": "mark_searched",
                "precondition": "OBSERVATION contains \"You arrive at <receptacle>.\" (or you just opened it)",
                "op": "list_remove", "path": "memory.unsearched_receptacle_ids",
                "value": "the receptacle id you arrived at, e.g. \"drawer 2\"",
            })
            log("A10", f"{stype}: add frontier list_remove op")

    # --- A11: TAKE_OBJECT done-veto needs return.inventory --------------------
    if stype in ("TAKE_OBJECT", "TAKE_OBJECT_SECONDARY") and "inventory" not in ret:
        ret["inventory"] = []
        ops.append({
            "name": "set_inventory",
            "precondition": "OBSERVATION matches \"You pick up the <object_id> from the <receptacle_id>.\"",
            "op": "set", "path": "return.inventory",
            "value": "the new carried list, e.g. [\"mug 1\"]",
        })
        log("A11", f"{stype}: force return.inventory + pickup-gated set op (runtime done-veto reads it)")

    # --- A5: done_when_all closure --------------------------------------------
    settable = {o["path"] for o in ops if o["path"].startswith("return.")}
    done: list[str] = []
    for d in _as_list(ir.get("done_when_all")):
        d = str(d).strip()
        seg, field = _field_of(d)
        if seg == "return" and field in ret and d in settable:
            done.append(d)
        else:
            log("A5", f"{stype}: drop done_when_all entry {d!r} (undeclared or no op can set it)")
    if not done:
        if settable:
            done = [sorted(settable)[0]]
            log("A5", f"{stype}: done_when_all empty — rewrite to {done[0]!r}")
        else:
            log("A5", f"{stype}: NO settable return field — subtask can never finish; dropping subtask")
            return {}

    # --- A9: caller_mapping ----------------------------------------------------
    cm_in, cm_mem = [], []
    raw_cm = ir.get("caller_mapping") or {}
    for entry in _as_list(raw_cm.get("inject_context_from_task_state")):
        if isinstance(entry, dict) and entry.get("from") and entry.get("to"):
            if entry["to"] not in ctx:
                ctx[entry["to"]] = None
                log("A9", f"{stype}: auto-declare context.{entry['to']} (inject target)")
            cm_in.append({"from": str(entry["from"]), "to": str(entry["to"])})
    for entry in _as_list(raw_cm.get("map_context_to_memory")):
        if isinstance(entry, dict) and entry.get("from") and entry.get("to"):
            if entry["to"] not in mem:
                mem[entry["to"]] = None
                log("A9", f"{stype}: auto-declare memory.{entry['to']} (mapping target)")
            cm_mem.append({"from": str(entry["from"]), "to": str(entry["to"])})
    if stype.startswith("SEARCH") and not any(m["to"] == "unsearched_receptacle_ids" for m in cm_mem):
        cm_mem.append({"from": "all_receptacles", "to": "unsearched_receptacle_ids"})
        log("A10", f"{stype}: seed frontier from all_receptacles via caller_mapping")
    # A14: the executor never sees context — mirror context injections into memory
    for m in cm_in:
        if not any(x["to"] == m["to"] for x in cm_mem):
            cm_mem.append(dict(m))
            if m["to"] not in mem:
                mem[m["to"]] = None
            log("A14", f"{stype}: mirror context injection {m['from']!r} into memory (executor cannot see context)")
    for m in cm_in + cm_mem:
        if not any(m["from"] in fields for fields in macro_fields_by_family.values()):
            log("A9", f"{stype}: mapping source {m['from']!r} exists in no family's state_fields")

    # --- A8: base_actions -------------------------------------------------------
    actions = []
    for a in _as_list(ir.get("base_actions")):
        if isinstance(a, str):
            a = {"action": a, "when": ""}
        if not isinstance(a, dict) or not a.get("action"):
            continue
        low = str(a["action"]).strip().lower()
        if not low.startswith(ACTION_VERBS):
            log("A8", f"{stype}: drop base_action {a['action']!r} — verb outside the env vocabulary")
            continue
        actions.append({"action": str(a["action"]), "when": str(a.get("when") or "")})
    if not actions:
        actions = [{"action": "look", "when": "Refresh the current observation."}]
        log("A8", f"{stype}: no valid base_actions — fall back to 'look'")

    # --- A7: executor rules ------------------------------------------------------
    rules = [str(r) for r in _as_list(ir.get("executor_rules")) if str(r).strip()]
    if len(rules) > 3:
        log("A7", f"{stype}: truncate executor_rules {len(rules)} -> 3 (runtime reads only 3)")
        rules = rules[:3]
    # A14: rewrite context.* references — those fields are only visible as memory.*
    fixed_rules = []
    for r in rules:
        if "context." in r:
            log("A14", f"{stype}: rewrite 'context.' -> 'memory.' in executor rule {r[:60]!r}...")
            r = r.replace("context.", "memory.")
        fixed_rules.append(r)
    rules = fixed_rules

    # --- A13: generated protocol texts -------------------------------------------
    allowed = [{"op": o["op"], "path": o["path"]} for o in ops]
    seen = set()
    allowed = [a for a in allowed if not (tuple(a.values()) in seen or seen.add(tuple(a.values())))]

    # M scaffolding: an 8B updater emits ONE op unless told otherwise, starving the
    # frontier removal — the policy below makes multi-op responses and no-reset explicit.
    frontier_op = next((o for o in ops if o["op"] == "list_remove"
                        and o["path"] == "memory.unsearched_receptacle_ids"), None)
    op_lines = []
    for o in ops:
        effect = {"set": f"set {o['path']} = {o['value'] or '<value>'}",
                  "list_remove": f"remove the value from {o['path']}",
                  "list_append_unique": f"append the value to {o['path']} (unique)"}[o["op"]]
        example = json.dumps({"patch_ops": [{"op": o["op"], "path": o["path"], "value": "<json value>"}]})
        line = f"{o['name']}:\n- precondition: {o['precondition']}\n- function: {effect}.\n- MUST output: {example}"
        if frontier_op is not None and o is not frontier_op and o["op"] == "set" and o["path"].startswith("return."):
            combined = json.dumps({"patch_ops": [
                {"op": "set", "path": o["path"], "value": "<json value>"},
                {"op": "list_remove", "path": "memory.unsearched_receptacle_ids", "value": "<receptacle id>"},
            ]})
            line += ("\n- If the receptacle you inspected is in memory.unsearched_receptacle_ids, you MUST "
                     f"include list_remove in the SAME response: {combined}")
        op_lines.append(line)
    policy = ["", "[SELECTION POLICY]",
              "- Evaluate the ops IN THE ORDER LISTED. Include EVERY op whose precondition holds "
              "in ONE patch_ops list (multiple ops per response are expected).",
              "- NEVER re-set a return field that already holds a non-null value (check [SUBTASK_STATE]); "
              "emit the remaining applicable ops instead.",
              "- Only if no precondition holds, output {\"patch_ops\":[]}."]
    if frontier_op is not None:
        policy.insert(3, "- Do NOT remove a receptacle you have not inspected yet (a closed container "
                         "stays in memory.unsearched_receptacle_ids until opened).")
    operation_space = "\n\n".join(op_lines) + "\n".join(policy)

    sys_output_format = (
        "NOTE: Output JSON only. You do NOT output context.\n\n"
        "[OUTPUT PROTOCOL]\n- Return JSON ONLY.\n"
        "- Top-level MUST be an object with key \"patch_ops\" (a list).\n"
        "- Even for ONE op, you MUST wrap it: {\"patch_ops\":[{...}]}\n"
        "- If you output a single op object without \"patch_ops\", the program will DISCARD your update.\n\n"
        "[OUTPUT FORMAT]\n{\n  \"patch_ops\": [\n    {\n      \"op\": \"<set|list_remove|list_append_unique>\",\n"
        "      \"path\": \"<one of: " + ", ".join(a["path"] for a in allowed) + ">\",\n"
        "      \"value\": \"<json value>\"\n    }\n  ]\n}")

    ret.setdefault("subtask_accomplished", False)

    # A15: goal templates render ONCE at reset — a placeholder for a later-produced
    # macro field is empty forever; fall back to the type's human name.
    import re as _re
    goal_template = str(ir.get("goal_template") or stype)
    late = [ph for ph in _re.findall(r"\{(\w+)\}", goal_template) if ph in produced_fields]
    if late:
        fallback = stype.lower().replace("_", " ")
        log("A15", f"{stype}: goal_template references later-produced field(s) {late} — replace with {fallback!r}")
        goal_template = fallback

    return {
        "goal_template": goal_template,
        "output_para": [f for f in ret if f != "subtask_accomplished"],
        "done_when_all": done,
        "base_actions": actions,
        "executor_sys_rules": rules,
        "caller_mapping": {"inject_context_from_task_state": cm_in, "map_context_to_memory": cm_mem},
        "patch_ops_policy": {"allowed": allowed},
        "sys_output_format": sys_output_format,
        "operation_space": operation_space,
        "subtask_status_schema": {
            "core": {"subtask_type": stype, "status": "running|done|failed", "step_count": 0},
            "context": ctx,
            "memory": mem,
            "return": ret,
        },
    }


# ---------------------------------------------------------------------------
# Family compilation
# ---------------------------------------------------------------------------

def compile_family(key: str, ir: dict, subtask_types: set) -> dict:
    fields = dict(ir.get("state_fields") or {})

    # A4: canonical observer-facing fields
    for f, desc in CANONICAL_MACRO_FIELDS.items():
        if f not in fields:
            fields[f] = desc
            log("A4", f"{key}: force macro field {f!r} (runtime observer reads/writes it)")

    # A2: sequence closure
    sequence = []
    for step in _as_list(ir.get("sequence")):
        if not isinstance(step, dict):
            continue
        stype = str(step.get("subtask_type") or "").strip()
        if stype not in subtask_types:
            log("A2", f"{key}: drop step {step.get('name')!r} — unknown subtask_type {stype!r}")
            continue
        sequence.append({
            "name": str(step.get("name") or stype.lower()),
            "subtask_type": stype,
            "expects": [str(x) for x in _as_list(step.get("expects"))],
            "produces": [str(x) for x in _as_list(step.get("produces"))],
        })
    if not sequence:
        log("A2", f"{key}: EMPTY sequence after lint — dropping family")
        return {}

    # A3: produces closure
    for step in sequence:
        for f in step["produces"]:
            if f not in fields:
                fields[f] = "string|null"
                log("A3", f"{key}: auto-declare state field {f!r} (produced by {step['name']})")

    return {
        "task_state_schema": {
            "task_type": key,
            "goal_template": str(ir.get("goal_template") or key),
            "fields": fields,
        },
        "init_rules": [str(r) for r in _as_list(ir.get("init_rules"))],
        "base_subtask_sequence": sequence,
    }


# ---------------------------------------------------------------------------
# K repairs injection (run-log feedback loop; text-only, write-scope locked)
# ---------------------------------------------------------------------------

def inject_repairs(subtask_specs: dict, reps: list) -> None:
    for i, r in enumerate(reps if isinstance(reps, list) else []):
        if not isinstance(r, dict):
            continue
        stype, field = str(r.get("subtask_type") or ""), r.get("field")
        tag = f"K{i + 1}"
        if stype not in subtask_specs:
            log(tag, f"SKIP repair for unknown subtask {stype!r} (field={field})")
            continue
        spec = subtask_specs[stype]
        if field == "executor_rules":
            rules = [str(x) for x in (r.get("proposed_rules") or []) if str(x).strip()]
            if not rules:
                log(tag, f"SKIP {stype}: executor_rules repair with no proposed_rules")
                continue
            if len(rules) > 3:
                log(tag, f"{stype}: truncate repair rules {len(rules)} -> 3 (runtime reads only 3)")
                rules = rules[:3]
            log(tag, f"{stype}: REPLACE executor_sys_rules ({r.get('diagnosis', '')[:80]})")
            spec["executor_sys_rules"] = rules
        elif field == "operation_note":
            text = str(r.get("proposed_text") or "").strip()
            if not text:
                log(tag, f"SKIP {stype}: operation_note repair with no proposed_text")
                continue
            if "[EXPERIENCE NOTES]" not in spec["operation_space"]:
                spec["operation_space"] += "\n\n[EXPERIENCE NOTES]"
            spec["operation_space"] += f"\n- {text}"
            log(tag, f"{stype}: APPEND operation note ({r.get('diagnosis', '')[:80]})")
        else:
            log(tag, f"SKIP {stype}: field={field!r} is out of write scope (structural — needs a human)")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description="IR -> ALFWorld ESSA spec (task_specs + subtask_specs)")
    ap.add_argument("--input", required=True, help="workspace with ir/{workflow_ir,tools_ir}.json")
    ap.add_argument("--repairs", help="repairs.json path (default: <WS>/repairs.json when present)")
    ap.add_argument("--no-repairs", action="store_true", help="compile without the K repairs layer")
    args = ap.parse_args()

    ws = _abs(args.input)
    ir_dir = os.path.join(ws, "ir")
    out_dir = os.path.join(ws, "compile_alf")
    workflow = json.load(open(os.path.join(ir_dir, "workflow_ir.json"), encoding="utf-8"))
    tools = json.load(open(os.path.join(ir_dir, "tools_ir.json"), encoding="utf-8"))

    families_ir = workflow.get("families") or {}
    for k in list(families_ir):
        if k not in FAMILIES:
            log("A1", f"drop unknown family {k!r}")
            del families_ir[k]
    for k in FAMILIES:
        if k not in families_ir:
            log("A1", f"MISSING family {k!r} — the runtime cannot handle those tasks")

    macro_fields_by_family = {k: set((v.get("state_fields") or {}).keys()) | set(CANONICAL_MACRO_FIELDS)
                              for k, v in families_ir.items()}
    produced_fields = {str(f)
                       for v in families_ir.values() if isinstance(v, dict)
                       for step in _as_list(v.get("sequence")) if isinstance(step, dict)
                       for f in _as_list(step.get("produces"))}

    subtask_specs = {}
    for stype, ir in tools.items():
        if not isinstance(ir, dict):
            continue
        compiled = compile_subtask(str(stype), ir, macro_fields_by_family, produced_fields)
        if compiled:
            subtask_specs[str(stype)] = compiled

    task_specs = {}
    for key, ir in families_ir.items():
        compiled = compile_family(key, ir if isinstance(ir, dict) else {}, set(subtask_specs))
        if compiled:
            task_specs[key] = compiled

    # K repairs (run-log loop) — text-only, after all structural lints
    rep_path = _abs(args.repairs) if args.repairs else os.path.join(ws, "repairs.json")
    if args.no_repairs:
        print("K repairs: skipped (--no-repairs)")
    elif os.path.exists(rep_path):
        inject_repairs(subtask_specs, json.load(open(rep_path, encoding="utf-8")))
    elif args.repairs:
        sys.exit(f"missing --repairs file {rep_path}")

    # A12: goal_template placeholder coverage (subtask goals render from macro state)
    import re as _re
    for stype, spec in subtask_specs.items():
        for ph in _re.findall(r"\{(\w+)\}", spec["goal_template"]):
            if not any(ph in fields for fields in macro_fields_by_family.values()):
                log("A12", f"{stype}: goal_template placeholder {{{ph}}} not in any family's state_fields (renders empty)")

    os.makedirs(out_dir, exist_ok=True)
    json.dump(task_specs, open(os.path.join(out_dir, "task_specs.json"), "w"), indent=1, ensure_ascii=False)
    json.dump(subtask_specs, open(os.path.join(out_dir, "subtask_specs.json"), "w"), indent=1, ensure_ascii=False)
    prov = os.path.join(ir_dir, "provenance.json")
    if os.path.exists(prov):
        shutil.copy(prov, os.path.join(out_dir, "provenance.json"))
    with open(os.path.join(out_dir, "report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(repairs) + "\n")
    print(f"OK -> {os.path.relpath(out_dir, HERE)}/  families={list(task_specs)}  subtasks={list(subtask_specs)}")
    print(f"repairs: {len(repairs)}  (report.txt)")
    print(f"run: ESSA_SPEC_DIR={os.path.relpath(out_dir, HERE)} bash scripts/run_essa_with_local_model.sh ...")


if __name__ == "__main__":
    main()

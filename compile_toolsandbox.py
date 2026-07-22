#!/usr/bin/env python3
"""IR -> runnable ToolSandbox spec (C+P+M; deterministic; NEVER reads golden).

The ToolSandbox sibling of compile.py (telecom). Reads a workspace's
ir/{workflow_ir,tools_ir}.json (emitted by gen_ir.py against toolsandbox_data/)
plus toolsandbox_data/tasks.json (task names + per-task tool ALLOW LISTS — these
come from the scenario definitions the agent is given at run time, not from
milestones) and writes <WS>/compile_ts/{task_spec.json, subtask_spec.json} in the
format consumed by MySLMAgent (ToolSandbox/tool_sandbox/roles/schema_single_agent.py).

IR shapes (see toolsandbox_data/prompt.md):
  tools_ir:    "<TYPE>": {goal, tool, args, writes, parse, done, hazard?}
  workflow_ir: {"families": {"<task>": {goal, state_fields, init, sequence, respond}}}

Lints (all repairs are logged; structure is repaired, text is preserved):
  T1  family keys must match tasks.json; unknown families dropped, missing reported
  T2  every sequence step's type must exist in tools_ir (RESPOND reserved); else drop step
  T3  a step whose tool is NOT in the family's allow list is dropped (the runtime agent
      cannot call it; keeping it would stall the walk)
  T4  the last step must be RESPOND; appended if missing
  T5  *timestamp_lowerbound args are clamped to >= 315529200 (tool-source minimum)
  T6  null/None arg values are dropped (optional params must be omitted, not null)
  T7  predicates: strip parentheses, ensure the 'task_state.' prefix on bare fields
  T8  every field referenced by a family's steps' writes/args/preds is added to
      task_state_schema.fields if the IR forgot to declare it; 'resolved: bool' is forced
  T9  done_when_all entries referencing fields outside the type's writes are rewritten
      to '<first write> != null' (an unsatisfiable done = a stalled walk)
  T10 patch_ops_policy.allowed is generated from writes (the IR never emits it)

K-layer repairs (from analyze_runlog_ts.py): if <WS>/repairs_ir.json exists (or --repairs
is given) its ops are injected BEFORE linting — IR-level ops (add_type/edit_type/
set_sequence/set_init/set_respond/set_state_fields) patch the IR in memory and then go
through the same T1–T10 lints as generated IR; text ops (add_parse_rule/add_exec_rule)
append to the compiled spec, idempotent. The IR files on disk are never modified.

Run:  python3 compile_toolsandbox.py --input GPT_TS
      (reads GPT_TS/ir/, writes GPT_TS/compile_ts/)
      python3 compile_toolsandbox.py --input GPT_TS --no-repairs   # ignore repairs_ir.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

TIMESTAMP_LOWERBOUND_MIN = 315529200  # from the tool source's validated range
RESERVED_TYPES = {"RESPOND"}


def _abs(p: str) -> str:
    return p if os.path.isabs(p) else os.path.join(HERE, p)


def log(tag: str, msg: str) -> None:
    print(f"[{tag}] {msg}")


# --------------------------------------------------------------------------- #
# predicate / template hygiene
# --------------------------------------------------------------------------- #

_FIELD_RE = re.compile(r"\btask_state\.([A-Za-z_][A-Za-z0-9_]*)")
_BARE_FIELD_RE = re.compile(r"(?<![\w.'\"])([a-z_][a-z0-9_]*)\s*(==|!=)")


def fix_pred(pred: str) -> str:
    """T7: flat DSL — no parentheses, task_state.-prefixed fields."""
    if not isinstance(pred, str) or not pred.strip():
        return "always"
    p = pred.strip()
    if p == "always":
        return p
    p = p.replace("(", " ").replace(")", " ")
    p = _BARE_FIELD_RE.sub(lambda m: f"task_state.{m.group(1)} {m.group(2)}", p)
    return re.sub(r"\s+", " ", p).strip()


def pred_fields(pred: str) -> set[str]:
    return set(_FIELD_RE.findall(pred or ""))


def template_fields(value) -> set[str]:
    """Fields referenced as <task_state.f> inside arg templates / respond text."""
    out: set[str] = set()
    for m in re.finditer(r"<task_state\.([A-Za-z_][A-Za-z0-9_]*)>", json.dumps(value)):
        out.add(m.group(1))
    return out


def clean_args(args: dict, type_name: str) -> dict:
    """T5 + T6."""
    cleaned = {}
    for k, v in (args or {}).items():
        if v is None:
            log("T6", f"{type_name}: dropped null arg {k!r}")
            continue
        if k.endswith("timestamp_lowerbound") and isinstance(v, (int, float)):
            if v < TIMESTAMP_LOWERBOUND_MIN:
                log("T5", f"{type_name}: clamped {k} {v} -> {TIMESTAMP_LOWERBOUND_MIN}")
                v = TIMESTAMP_LOWERBOUND_MIN
        cleaned[k] = v
    return cleaned


# --------------------------------------------------------------------------- #
# K-layer repair injection (IR-level ops; text ops applied post-compile)
# --------------------------------------------------------------------------- #

IR_FAMILY_OPS = {"set_sequence": "sequence", "set_init": "init",
                 "set_respond": "respond", "set_state_fields": "state_fields"}
TEXT_OPS = {"add_parse_rule": "parse_rules", "add_exec_rule": "executor_sys_rules"}


def apply_ir_repairs(workflow_ir: dict, tools_ir: dict, repairs: list) -> list:
    """Patch the IR in memory; returns the text ops for post-compile injection.
    Every structural patch still passes through the T1–T10 lints afterwards."""
    families = workflow_ir.get("families", workflow_ir)
    text_ops = []
    for r in repairs:
        op = r.get("op")
        if op in ("add_type", "edit_type"):
            name, node = r.get("type_name"), r.get("def")
            if not name or not isinstance(node, dict) or not node.get("tool"):
                log("K", f"{op} {name!r}: malformed def; skipped")
                continue
            verb = "replaced" if name in tools_ir else "added"
            tools_ir[name] = node
            log("K", f"{op}: {verb} type {name} (tool={node['tool']})")
        elif op in IR_FAMILY_OPS:
            fam, key = r.get("family"), IR_FAMILY_OPS[op]
            if fam not in families:
                # Scenario-level override: clone the base family, then patch it.
                base = next(
                    (t for t in sorted(families, key=len, reverse=True) if fam and fam.startswith(t + "_")),
                    None,
                )
                if base is None:
                    log("K", f"{op}: unknown family {fam!r}; skipped")
                    continue
                families[fam] = json.loads(json.dumps(families[base]))
                log("K", f"{op}: created override family {fam} (clone of {base})")
            if key == "state_fields":  # merge, don't wipe declared fields
                families[fam].setdefault("state_fields", {}).update(r.get("state_fields") or {})
            else:
                families[fam][key] = r.get(key) or r.get("value")
            log("K", f"{op}: {fam}.{key} patched")
        elif op in TEXT_OPS:
            text_ops.append(r)
        else:
            log("K", f"unknown op {op!r}; skipped")
    return text_ops


def apply_text_repairs(subtask_spec: dict, text_ops: list) -> None:
    for r in text_ops:
        name, field = r.get("type_name"), TEXT_OPS[r["op"]]
        txt = (r.get("text") or "").strip()
        if name not in subtask_spec or not txt:
            log("K", f"{r['op']}: unknown type {name!r} or empty text; skipped")
            continue
        lst = subtask_spec[name].setdefault(field, [])
        if txt not in lst:  # idempotent
            lst.append(txt)
            log("K", f"{r['op']}: {name}.{field} += {txt[:70]!r}")


# --------------------------------------------------------------------------- #
# compile
# --------------------------------------------------------------------------- #


def compile_subtasks(tools_ir: dict) -> dict:
    spec: dict = {}
    for type_name, node in tools_ir.items():
        if type_name in RESERVED_TYPES:
            log("T2", f"IR defined reserved type {type_name}; ignored")
            continue
        if not isinstance(node, dict) or not node.get("tool"):
            log("T2", f"{type_name}: no tool; dropped")
            continue
        writes = [w for w in node.get("writes", []) if isinstance(w, str)]
        if not writes:
            log("T10", f"{type_name}: no writes declared; using ['result']")
            writes = ["result"]
        done = [fix_pred(d) for d in node.get("done", [])] or [
            f"task_state.{writes[0]} != null"
        ]
        # T9: done may only test written fields.
        safe_done = []
        for d in done:
            if pred_fields(d) - set(writes):
                repaired = f"task_state.{writes[0]} != null"
                log("T9", f"{type_name}: done {d!r} tests unwritten fields -> {repaired!r}")
                d = repaired
            safe_done.append(d)
        parse = node.get("parse", [])
        if isinstance(parse, str):
            parse = [parse]
        rules = [f"Call {node['tool']} for this step."]
        if node.get("goal"):
            rules.insert(0, str(node["goal"]))
        if node.get("hazard"):
            hazards = node["hazard"] if isinstance(node["hazard"], list) else [node["hazard"]]
            rules += [f"Caution: {h}" for h in hazards]
        example_field = writes[0]
        spec[type_name] = {
            "goal_template": str(node.get("goal", type_name.lower().replace("_", " "))),
            "base_actions": [
                {
                    "tool": node["tool"],
                    "args": clean_args(node.get("args", {}), type_name),
                    "when": "always",
                }
            ],
            "executor_sys_rules": rules,
            "parse_rules": [str(r) for r in parse],
            "patch_ops_policy": {
                "allowed": [{"op": "set", "path": f"task_state.{w}"} for w in writes]
            },
            "done_when_all": safe_done,
            "sys_output_format": json.dumps(
                {"patch_ops": [{"op": "set", "path": f"task_state.{example_field}", "value": "..."}]}
            ),
        }
    return spec


def compile_tasks(workflow_ir: dict, subtask_spec: dict, tasks: dict) -> dict:
    families = workflow_ir.get("families", workflow_ir)
    out: dict = {}
    for task_name, fam in families.items():
        base_task = task_name
        if task_name not in tasks:
            # Scenario-level override (e.g. <task>_alt): inherits the base task's
            # allow list; the runtime agent matches exact scenario names first.
            base_task = next(
                (t for t in sorted(tasks, key=len, reverse=True) if task_name.startswith(t + "_")),
                None,
            )
            if base_task is None:
                log("T1", f"unknown family {task_name!r} (not in tasks.json); dropped")
                continue
            log("T1", f"{task_name}: scenario override of task {base_task}")
        allow = set(tasks[base_task].get("tools") or [])
        fields = dict(fam.get("state_fields", {}))
        sequence = []
        for step in fam.get("sequence", []):
            s_type = step.get("type") or step.get("subtask_type")
            s_name = step.get("name") or (s_type or "step").lower()
            if s_type == "RESPOND":
                continue  # re-appended once, last, below (T4)
            if s_type not in subtask_spec:
                log("T2", f"{task_name}: step {s_name} has unknown type {s_type}; dropped")
                continue
            tool = subtask_spec[s_type]["base_actions"][0]["tool"]
            if allow and tool not in allow:
                log("T3", f"{task_name}: step {s_name} uses {tool} not in allow list; dropped")
                continue
            sequence.append(
                {
                    "name": s_name,
                    "subtask_type": s_type,
                    "when": fix_pred(step.get("when", "always")),
                }
            )
        sequence.append({"name": "respond", "subtask_type": "RESPOND", "when": "always"})

        # T8: close the field set over everything the family references.
        referenced: set[str] = set()
        for step in sequence:
            referenced |= pred_fields(step["when"])
            st = subtask_spec.get(step["subtask_type"])
            if st:
                referenced |= {
                    a["path"].split("task_state.", 1)[1]
                    for a in st["patch_ops_policy"]["allowed"]
                }
                referenced |= template_fields(st["base_actions"][0]["args"])
        respond = str(fam.get("respond", "Report the result to the user."))
        referenced |= template_fields(respond)
        for f in sorted(referenced):
            if f not in fields:
                log("T8", f"{task_name}: undeclared field {f}; added")
                fields[f] = "unknown|null"
        fields["resolved"] = "bool"

        out[task_name] = {
            "goal_template": str(fam.get("goal", tasks[base_task]["request"])),
            "task_state_schema": {"fields": fields},
            "init_rules": [str(r) for r in fam.get("init", [])] or [
                "Extract any literal values named in the request; everything else starts null.",
                "resolved := false.",
            ],
            "base_subtask_sequence": sequence,
            "respond_rules": [f"Answer exactly in this shape: {respond}"],
        }
    for missing in sorted(set(tasks) - set(out)):
        log("T1", f"MISSING family for task {missing!r} — the agent will fail this task")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True, help="workspace folder containing ir/")
    ap.add_argument(
        "--data", default="toolsandbox_data", help="domain folder with tasks.json"
    )
    ap.add_argument("--repairs", help="repairs_ir.json (default: <WS>/repairs_ir.json if present)")
    ap.add_argument("--no-repairs", action="store_true", help="skip repair injection")
    args = ap.parse_args()

    ws = _abs(args.input)
    ir_dir = os.path.join(ws, "ir")
    tasks = json.load(open(os.path.join(_abs(args.data), "tasks.json")))
    workflow_ir = json.load(open(os.path.join(ir_dir, "workflow_ir.json")))
    tools_ir = json.load(open(os.path.join(ir_dir, "tools_ir.json")))

    text_ops: list = []
    repairs_path = args.repairs or os.path.join(ws, "repairs_ir.json")
    if not args.no_repairs and os.path.exists(repairs_path):
        repairs = json.load(open(repairs_path))
        log("K", f"injecting {len(repairs)} repairs from {os.path.relpath(repairs_path, HERE)}")
        text_ops = apply_ir_repairs(workflow_ir, tools_ir, repairs)

    subtask_spec = compile_subtasks(tools_ir)
    apply_text_repairs(subtask_spec, text_ops)
    task_spec = compile_tasks(workflow_ir, subtask_spec, tasks)

    out_dir = os.path.join(ws, "compile_ts")
    os.makedirs(out_dir, exist_ok=True)
    # Effective (post-repair) IR — the next analyzer round must see what actually ran.
    json.dump(workflow_ir, open(os.path.join(out_dir, "ir_effective_workflow.json"), "w"), indent=2, ensure_ascii=False)
    json.dump(tools_ir, open(os.path.join(out_dir, "ir_effective_tools.json"), "w"), indent=2, ensure_ascii=False)
    json.dump(task_spec, open(os.path.join(out_dir, "task_spec.json"), "w"), indent=2, ensure_ascii=False)
    json.dump(subtask_spec, open(os.path.join(out_dir, "subtask_spec.json"), "w"), indent=2, ensure_ascii=False)
    print(
        f"OK -> {os.path.relpath(out_dir, HERE)}/  families={len(task_spec)}/{len(tasks)}  "
        f"subtask_types={len(subtask_spec)}"
    )
    if len(task_spec) < len(tasks):
        sys.exit(0)


if __name__ == "__main__":
    main()

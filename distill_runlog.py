#!/usr/bin/env python3
"""Distill a tau2 run (results.json) into compact failure CASES — the input for the external
run-log analyzer.

A tau2 run dir (e.g. data/simulations/<run>/) has results.json: {info, tasks, simulations[]}.
Each simulation carries the env-facing trajectory (assistant tool_calls + tool results), the
termination_reason, and reward_info (what the env asserted / which actions were expected). It does
NOT carry the agent's internal active-subtask or task_state (those StateUpdater/MacroInit side
calls never land in results.json) — so a case includes the tool sequence and the eval criteria, and
the analyzer infers the offending subtask by matching tools against the schema.

This script is PURE LOCAL distillation (no model call, no golden). The external big-model analyzer
(separate, user-run) consumes cases.json + the current subtask_spec.json + workflow doc.

Usage:
    python3 distill_runlog.py --run /path/to/data/simulations/compiled4 [--out cases.json] [--all]
    python3 distill_runlog.py --run .../compiled4 --output GPT     # writes GPT/cases.json
"""
import argparse, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))

def parse_id(tid):
    m = re.match(r"\[([^\]]+)\](.*?)(?:\[PERSONA:([^\]]+)\])?$", tid)
    if not m:
        return {"family_prefix": None, "fault_tags": [], "persona": None}
    prefix, body, persona = m.group(1), m.group(2), m.group(3)
    tags = [t for t in body.split("|") if t]
    return {"family_prefix": prefix, "fault_tags": tags, "persona": persona}

def collapse(seq):
    """Collapse consecutive identical (tool,args) calls into one entry with a repeat count —
    a long run of the same call is the loop signature, no need to dump 44 copies."""
    out = []
    for st in seq:
        key = (st["tool"], json.dumps(st["args"], sort_keys=True))
        if out and out[-1]["_key"] == key:
            out[-1]["repeats"] += 1
            out[-1]["result"] = st["result"]; out[-1]["error"] = st["error"]
        else:
            e = dict(st); e["_key"] = key; e["repeats"] = 1; out.append(e)
    for e in out:
        e.pop("_key")
    return out

def trim(s, n=140):
    s = s if isinstance(s, str) else json.dumps(s)
    return s if len(s) <= n else s[:n] + "…"

def trajectory(messages):
    # pair assistant tool_calls with their tool results by tool-call id
    results = {m["id"]: m for m in messages if m.get("role") == "tool"}
    steps = []
    for m in messages:
        if m.get("role") != "assistant":
            continue
        for tc in (m.get("tool_calls") or []):
            tr = results.get(tc["id"], {})
            steps.append({
                "tool": tc["name"],
                "args": tc.get("arguments") or {},
                "result": trim(tr.get("content", "")),
                "error": bool(tr.get("error")),
            })
    return collapse(steps)

def distill(sim):
    ri = sim.get("reward_info") or {}
    unmet = [a["env_assertion"]["func_name"] for a in (ri.get("env_assertions") or []) if not a.get("met")]
    bad_act = [a["action"]["name"] for a in (ri.get("action_checks") or []) if not a.get("action_match")]
    traj = trajectory(sim.get("messages", []))
    loop = next(({"tool": e["tool"], "repeats": e["repeats"]} for e in traj if e["repeats"] >= 5), None)
    crit = {  # what success REQUIRED (the env's ground truth, not golden traces)
        "expected_actions": [a["action"]["name"] for a in (ri.get("action_checks") or [])],
        "env_assertions": [a["env_assertion"]["func_name"] for a in (ri.get("env_assertions") or [])],
    }
    return {
        "task_id": sim["task_id"],
        **parse_id(sim["task_id"]),
        "reward": ri.get("reward"),
        "termination_reason": sim.get("termination_reason"),
        "num_tool_calls": sum(e["repeats"] for e in traj),
        "failure_signal": {
            "unmet_env_assertions": unmet,
            "missing_or_wrong_actions": bad_act,
            "loop": loop,
        },
        "success_criteria": crit,
        "trajectory": traj,
    }

ap = argparse.ArgumentParser(description="Distill a tau2 run into failure cases for the analyzer.")
ap.add_argument("--run", required=True, help="path to a simulations/<run> dir or its results.json")
ap.add_argument("--out", help="output cases.json path")
ap.add_argument("--output", help="workspace folder; writes <output>/cases.json")
ap.add_argument("--all", action="store_true", help="include passing tasks too (default: failures only)")
args = ap.parse_args()

run = args.run
res = run if run.endswith(".json") else os.path.join(run, "results.json")
if not os.path.exists(res):
    sys.exit(f"no results.json at {res}")
r = json.load(open(res))
sims = r["simulations"]
cases = [distill(s) for s in sims if (args.all or (s.get("reward_info") or {}).get("reward") == 0.0)]

out = args.out or (os.path.join(args.output if os.path.isabs(args.output) else os.path.join(HERE, args.output), "cases.json")
                   if args.output else os.path.join(HERE, "cases.json"))
os.makedirs(os.path.dirname(out), exist_ok=True)
meta = {"run": os.path.basename(run.rstrip("/")), "agent": r["info"].get("agent_info", {}).get("llm"),
        "total": len(sims), "failures": sum(1 for s in sims if (s.get("reward_info") or {}).get("reward") == 0.0)}
json.dump({"meta": meta, "cases": cases}, open(out, "w"), indent=2)
print(f"{meta['failures']}/{meta['total']} failures -> {os.path.relpath(out, HERE)}  ({len(cases)} cases written)")
for c in cases:
    fs = c["failure_signal"]
    print(f"  [{c['task_id'][:50]}] {c['termination_reason']:10s} "
          f"unmet={fs['unmet_env_assertions']} miss_act={fs['missing_or_wrong_actions']} loop={fs['loop']}")

#!/usr/bin/env python3
"""Distill a ToolSandbox eval run into compact failure CASES — the ToolSandbox sibling of
distill_runlog.py (telecom/tau2).

Reads an eval_my_slm.py output dir (eval_my_slm_results.json + trajectories/<scenario>/
conversation.json) and writes cases.json for the external run-log analyzer
(analyze_runlog_ts.py).

PURE LOCAL distillation, and leakage-safe by construction: a case carries the user request,
the agent's tool trajectory (calls + truncated results), the dialogue tail and the final
answer — the things the agent itself saw and did. It carries NO milestone content and no
expected phrasing; the similarity score is included only as the selection signal (it is the
same number the runner prints on the console).

Usage:
    python3 distill_toolsandbox.py --run /tmp/eval_gen1 --output GPT_TS   # -> GPT_TS/cases.json
    python3 distill_toolsandbox.py --run /tmp/eval_gen1 --all             # include passes too
"""
import argparse, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def trim(s, n=300):
    s = s if isinstance(s, str) else json.dumps(s, ensure_ascii=False, default=str)
    return s if len(s) <= n else s[:n] + "…"


def collapse(seq):
    """Collapse consecutive identical (tool,args) calls — a repeat run is the loop signature."""
    out = []
    for st in seq:
        key = (st["tool"], json.dumps(st["args"], sort_keys=True))
        if out and out[-1]["_key"] == key:
            out[-1]["repeats"] += 1
            out[-1]["result"] = st["result"]
        else:
            e = dict(st); e["_key"] = key; e["repeats"] = 1; out.append(e)
    for e in out:
        e.pop("_key")
    return out


def distill(name, rec, traj_dir):
    conv_path = os.path.join(traj_dir, name, "conversation.json")
    request, steps, dialogue = None, [], []
    if os.path.exists(conv_path):
        conv = json.load(open(conv_path))
        pending = {}  # tool_call id -> step (filled when its result arrives)
        for m in conv:
            role = m.get("role")
            if role == "user" and request is None:
                request = m.get("content")
            elif role == "user":
                dialogue.append({"user": trim(m.get("content"), 160)})
            elif role == "assistant" and m.get("tool_calls"):
                for tc in m["tool_calls"]:
                    fn = tc.get("function", {})
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except Exception:
                        args = {"_raw": fn.get("arguments")}
                    step = {"tool": fn.get("name"), "args": args, "result": None}
                    steps.append(step)
                    pending[tc.get("id")] = step
            elif role == "assistant" and m.get("content"):
                dialogue.append({"agent": trim(m.get("content"), 160)})
            elif role == "tool":
                step = pending.get(m.get("tool_call_id"))
                if step is not None:
                    step["result"] = trim(m.get("content"))
    traj = collapse(steps)
    loop = next(({"tool": e["tool"], "repeats": e["repeats"]} for e in traj if e["repeats"] >= 4), None)
    final = next((d["agent"] for d in reversed(dialogue) if "agent" in d), None)
    return {
        "scenario": name,
        "similarity": rec.get("similarity"),
        "turn_count": rec.get("turn_count"),
        "exception": trim(rec.get("exception"), 200) if rec.get("exception") else None,
        "request": request,
        "num_tool_calls": sum(e["repeats"] for e in traj),
        "loop": loop,
        "trajectory": traj,
        "dialogue_after_first_answer": dialogue[1:] if len(dialogue) > 1 else [],
        "final_answer": final,
    }


ap = argparse.ArgumentParser(description="Distill a ToolSandbox eval run into failure cases.")
ap.add_argument("--run", required=True, help="eval output dir (has eval_my_slm_results.json)")
ap.add_argument("--out", help="explicit output cases.json path")
ap.add_argument("--output", help="workspace folder; writes <output>/cases.json")
ap.add_argument("--all", action="store_true", help="include passing scenarios too")
args = ap.parse_args()

run = args.run
res_path = os.path.join(run, "eval_my_slm_results.json")
if not os.path.exists(res_path):
    sys.exit(f"no eval_my_slm_results.json in {run}")
records = json.load(open(res_path))
traj_dir = os.path.join(run, "trajectories")

cases = [
    distill(r["name"], r, traj_dir)
    for r in records
    if args.all or (r.get("similarity") or 0) < 1.0
]

out = args.out or (
    os.path.join(args.output if os.path.isabs(args.output) else os.path.join(HERE, args.output), "cases.json")
    if args.output else os.path.join(HERE, "cases.json")
)
os.makedirs(os.path.dirname(out), exist_ok=True)
meta = {
    "run": os.path.basename(run.rstrip("/")),
    "total": len(records),
    "failures": sum(1 for r in records if (r.get("similarity") or 0) < 1.0),
}
json.dump({"meta": meta, "cases": cases}, open(out, "w"), indent=2, ensure_ascii=False)
print(f"{meta['failures']}/{meta['total']} failures -> {os.path.relpath(out, HERE)}  ({len(cases)} cases)")
for c in cases:
    print(f"  [{c['scenario'][:55]:55s}] sim={c['similarity']:.2f} calls={c['num_tool_calls']:2d} "
          f"loop={c['loop']} answer={trim(c['final_answer'] or '', 60)!r}")

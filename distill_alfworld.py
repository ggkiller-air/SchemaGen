#!/usr/bin/env python3
"""Distill an ESSA ALFWorld smoke run into compact failure CASES — the input for the external
run-log analyzer (analyze_runlog_alf.py). ALFWorld sibling of distill_runlog.py (tau2/telecom).

An ESSA run log (logs/essa_smoke_<ts>/<ts>.json) has episodes[], each with agent_calls[]
(MacroStateInitializer / Executor / StateUpdater / SubtaskCaller) and result{success, subtasks}.
The StateUpdater calls carry the whole step: [SUBTASK_STATE] + [LAST_ACTION] + [OBSERVATION] in the
prompt, and the emitted patch_ops in the response — so a case is the collapsed (action, observation,
patch_ops) tail of the episode plus where the subtask sequence was stuck when the step budget ran out.

PURE LOCAL distillation (no model call, no golden).

Usage:
    python3 distill_alfworld.py --run ../LightWM-teamwork/logs/essa_smoke_20260703_144414 --output GPT_ALF_G
"""
import argparse, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
def _abs(p): return p if os.path.isabs(p) else os.path.join(HERE, p)

TAIL_STEPS = 18       # collapsed steps kept per case (failures live at the end)
OBS_TRIM = 220

def trim(s, n=OBS_TRIM):
    s = s if isinstance(s, str) else json.dumps(s, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + "…"

def parse_updater(call):
    """One StateUpdater call = one env step: (subtask, action, observation, patch_ops, state)."""
    content = call["prompt"]["messages"][-1]["content"]
    m = re.search(r"\[LAST_ACTION\]\n(.*?)\n\n\[OBSERVATION\]\n(.*?)\n\nReturn JSON only", content, re.S)
    ms = re.search(r"\[SUBTASK_STATE\]\n(\{.*?\})\n\n\[LAST_ACTION\]", content, re.S)
    state = None
    if ms:
        try:
            state = json.loads(ms.group(1))
        except Exception:
            state = None
    try:
        ops = json.loads(call.get("response") or "{}").get("patch_ops")
    except Exception:
        ops = f"UNPARSEABLE: {trim(call.get('response'), 120)}"
    sub = (call.get("metadata") or {}).get("subtask") or {}
    return {
        "subtask": sub.get("type"),
        "action": m.group(1).strip() if m else None,
        "observation": trim(m.group(2).strip()) if m else None,
        "patch_ops": ops,
        "_state": state,
    }

def collapse(steps):
    """Collapse consecutive steps with identical (subtask, action, observation) — the loop signature."""
    out = []
    for st in steps:
        key = (st["subtask"], st["action"], st["observation"])
        if out and out[-1]["_key"] == key:
            out[-1]["repeats"] += 1
            out[-1]["patch_ops"] = st["patch_ops"]
        else:
            e = {k: v for k, v in st.items() if k != "_state"}
            e["_key"] = key; e["repeats"] = 1
            out.append(e)
    for e in out:
        e.pop("_key")
        if e["repeats"] == 1:
            e.pop("repeats")
    return out

def slim_state(state):
    """Final subtask state, with the long frontier list summarized."""
    if not isinstance(state, dict):
        return None
    out = json.loads(json.dumps(state))
    mem = out.get("memory") or {}
    for k, v in list(mem.items()):
        if isinstance(v, list) and len(v) > 6:
            mem[k] = v[:6] + [f"... +{len(v) - 6} more"]
    out.pop("context", None)  # executor/updater never see context; keep the case aligned with visibility
    return out

def distill(ep):
    r = ep.get("result") or {}
    updaters = [c for c in ep.get("agent_calls") or [] if c.get("agent") == "StateUpdater"]
    steps = [parse_updater(c) for c in updaters]
    steps = [s for s in steps if s["action"]]
    final_state = next((s["_state"] for s in reversed(steps) if s["_state"]), None)
    collapsed = collapse(steps)
    statuses = [{"type": s.get("type"), "status": s.get("status")} for s in r.get("subtasks") or []]
    stuck = next((s["type"] for s in reversed(statuses) if s["status"] != "done"), None)
    loop = next(({"action": e["action"], "repeats": e["repeats"]}
                 for e in collapsed if e.get("repeats", 1) >= 5), None)
    return {
        "game_path": ep.get("game_path"),
        "family": (ep.get("game_path") or "").split("-")[0],
        "goal": ep.get("task_description"),
        "success": bool(r.get("success")),
        "total_steps": r.get("total_steps"),
        "subtask_statuses": statuses,
        "stuck_subtask": stuck,
        "loop": loop,
        "final_subtask_state": slim_state(final_state),
        "trajectory_tail": collapsed[-TAIL_STEPS:],
    }

def main():
    ap = argparse.ArgumentParser(description="Distill an ESSA ALFWorld run into failure cases.")
    ap.add_argument("--run", required=True, action="append",
                    help="essa_smoke run dir (or its .json); repeatable")
    ap.add_argument("--output", required=True, help="workspace folder; writes <output>/cases.json")
    ap.add_argument("--all", action="store_true", help="include successes too (default: failures only)")
    args = ap.parse_args()

    episodes, runs = [], []
    for run in args.run:
        run = _abs(run)
        if run.endswith(".json"):
            res = run
        else:
            cands = [f for f in os.listdir(run) if f.endswith(".json")
                     and not f.endswith("_slim.json") and f != "checkpoint.json"]
            if not cands:
                sys.exit(f"no run json in {run}")
            res = os.path.join(run, sorted(cands)[0])
        d = json.load(open(res))
        episodes += d.get("episodes") or []
        runs.append(os.path.basename(res))

    cases = [distill(e) for e in episodes]
    total = len(cases)
    if not args.all:
        cases = [c for c in cases if not c["success"]]

    by_family = {}
    for c in cases:
        by_family[c["family"]] = by_family.get(c["family"], 0) + 1
    meta = {"runs": runs, "total_episodes": total, "failures": len(cases), "failures_by_family": by_family}

    out = os.path.join(_abs(args.output), "cases.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump({"meta": meta, "cases": cases}, open(out, "w"), indent=1, ensure_ascii=False)
    print(f"{meta['failures']}/{total} failures -> {os.path.relpath(out, HERE)}")
    for c in cases:
        print(f"  [{c['family'][:36]:36s}] stuck={c['stuck_subtask'] or '-':22s} "
              f"steps={c['total_steps']} loop={c['loop']}")

if __name__ == "__main__":
    main()

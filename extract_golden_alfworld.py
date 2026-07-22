#!/usr/bin/env python3
"""ALFWorld golden extractor — dataset expert plans -> an attachable golden file.

Reads ALFWorld `traj_data.json` files (the dataset's expert demonstrations: human goal
annotation + high-level PDDL plan) and renders K examples per task family into ONE
markdown file suitable for `gen_ir.py --golden`.

GOLDEN DISCIPLINE: this output is the opt-in golden attachment. It must never live inside
a `<domain>_data/` folder (gen_ir would not pick it up implicitly, but keep the boundary
visible). The provenance stamp gen_ir writes records that it was attached. Trials used
are listed in the file header so eval overlap can be checked/excluded.

Run:  python3 extract_golden_alfworld.py \
          --data ../LightWM-teamwork/data/alfworld/valid_seen \
          --per-type 2 --output alfworld_golden/golden_traces.md
"""

from __future__ import annotations

import argparse
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))

TASK_TYPES = [
    "pick_and_place_simple",
    "look_at_obj_in_light",
    "pick_clean_then_place_in_recep",
    "pick_cool_then_place_in_recep",
    "pick_heat_then_place_in_recep",
    "pick_two_obj_and_place",
]

# high_pddl discrete_action -> readable env-command template (category-level: the plan
# names object CATEGORIES; the live agent must ground them to concrete '<name> <N>' ids).
ACTION_RENDER = {
    "GotoLocation":  lambda a: f"go to {a[0]}",
    "PickupObject":  lambda a: f"take {a[0]} (from the receptacle found at the current location)",
    "PutObject":     lambda a: f"move {a[0]} to {a[1]}" if len(a) > 1 else f"move {a[0]}",
    "HeatObject":    lambda a: f"heat the carried object with {a[0]}" if a else "heat the carried object with the microwave",
    "CoolObject":    lambda a: f"cool the carried object with {a[0]}" if a else "cool the carried object with the fridge",
    "CleanObject":   lambda a: f"clean the carried object with {a[0]}" if a else "clean the carried object with the sinkbasin",
    "ToggleObject":  lambda a: f"use {a[0]}" if a else "use the lamp",
    "SliceObject":   lambda a: f"slice {a[0]}" if a else "slice the object",
    "NoOp":          lambda a: None,
}


def render_plan(traj: dict) -> list[str]:
    steps = []
    for hp in traj.get("plan", {}).get("high_pddl", []):
        da = hp.get("discrete_action") or {}
        fn = ACTION_RENDER.get(da.get("action"))
        if fn is None:
            continue
        line = fn([str(x) for x in (da.get("args") or [])])
        if line:
            steps.append(line)
    return steps


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True, help="split dir containing <task>-.../trial_.../traj_data.json")
    ap.add_argument("--per-type", type=int, default=2, help="examples per task family")
    ap.add_argument("--output", default="alfworld_golden/golden_traces.md")
    args = ap.parse_args()

    data = args.data if os.path.isabs(args.data) else os.path.join(HERE, args.data)
    out_path = args.output if os.path.isabs(args.output) else os.path.join(HERE, args.output)

    by_type: dict[str, list[tuple[str, dict]]] = {t: [] for t in TASK_TYPES}
    for game_dir in sorted(os.listdir(data)):
        ttype = next((t for t in TASK_TYPES if game_dir.startswith(t + "-")), None)
        if ttype is None or len(by_type[ttype]) >= args.per_type:
            continue
        gd = os.path.join(data, game_dir)
        for trial in sorted(os.listdir(gd)):
            tj = os.path.join(gd, trial, "traj_data.json")
            if not os.path.exists(tj):
                continue
            try:
                traj = json.load(open(tj, encoding="utf-8"))
            except Exception:
                continue
            anns = traj.get("turk_annotations", {}).get("anns", [])
            desc = (anns[0].get("task_desc") if anns else "") or ""
            steps = render_plan(traj)
            if desc and steps:
                by_type[ttype].append((os.path.join(game_dir, trial), {"desc": desc, "steps": steps}))
                break

    lines = [
        "# ALFWorld golden reference traces (dataset expert plans)",
        "",
        "OPT-IN attachment for schema generation. Each example: a human goal annotation +",
        "the dataset's expert high-level plan, rendered category-level (the live agent must",
        "still ground categories to concrete '<name> <N>' ids and search for locations —",
        "the expert knew the object positions; the agent does not).",
        "",
        "Trials used (check eval overlap before reporting):",
    ]
    for t in TASK_TYPES:
        for trial, _ in by_type[t]:
            lines.append(f"- {trial}")
    for t in TASK_TYPES:
        if not by_type[t]:
            print(f"[warn] no golden example found for {t}")
            continue
        lines += ["", f"## {t}"]
        for i, (_, ex) in enumerate(by_type[t], 1):
            lines += ["", f"### example {i}: {ex['desc']}"]
            lines += [f"{j}. {s}" for j, s in enumerate(ex["steps"], 1)]

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    n = sum(len(v) for v in by_type.values())
    print(f"OK -> {os.path.relpath(out_path, HERE)}  ({n} examples across {sum(1 for t in TASK_TYPES if by_type[t])} families)")


if __name__ == "__main__":
    main()

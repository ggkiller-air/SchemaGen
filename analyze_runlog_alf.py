#!/usr/bin/env python3
"""External run-log analyzer, ALFWorld edition: failure CASES -> text-only schema REPAIRS.

Reads <WS>/cases.json (from distill_alfworld.py) + the compiled spec being repaired
(<WS>/compile_alf/subtask_specs.json) + the environment manual, and asks a big model to diagnose
each failure and propose repairs scoped to TWO text surfaces of an existing subtask type:
  - executor_rules : REPLACE the subtask's executor_sys_rules with a new list (runtime reads MAX 3)
  - operation_note : APPEND one caveat line to the StateUpdater's operation_space text
NO structural edits (sequences, done_when_all, patch allow-lists, base_actions are off-limits and
enforced again at injection time in compile_alfworld.py). This is the K repair layer, driven by
real 8B run logs, never by golden traces.

Run:
    python3 analyze_runlog_alf.py --input GPT_ALF_G
    # creds from SchemaGen/.env (MICU_KEY / MICU_URL / GEN_MODEL)
Output: <WS>/repairs.json   (auto-consumed by `compile_alfworld.py --input <WS>`)
"""
import argparse, json, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))

def load_dotenv(path):
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

load_dotenv(os.path.join(HERE, ".env"))
def _abs(p): return p if os.path.isabs(p) else os.path.join(HERE, p)

ap = argparse.ArgumentParser(description="Diagnose ESSA ALFWorld failure cases -> text-only schema repairs.")
ap.add_argument("--input", required=True, help="workspace (reads <WS>/cases.json + <WS>/compile_alf/subtask_specs.json)")
ap.add_argument("--cases", help="override cases.json path")
ap.add_argument("--spec", help="override subtask_specs.json path")
ap.add_argument("--manual", default=os.path.join("alfworld_data", "workflow_alfworld.md"),
                help="environment manual appended for context")
ap.add_argument("--model", default=os.environ.get("GEN_MODEL", "gpt-5.5"))
args = ap.parse_args()

WS = _abs(args.input)
CASES = _abs(args.cases) if args.cases else os.path.join(WS, "cases.json")
SPEC = _abs(args.spec) if args.spec else os.path.join(WS, "compile_alf", "subtask_specs.json")
OUT = os.path.join(WS, "repairs.json")
for p in (CASES, SPEC):
    if not os.path.exists(p):
        sys.exit(f"missing {p}")

KEY = os.environ.get("MICU_KEY")
if not KEY:
    sys.exit("missing MICU_KEY — put it in SchemaGen/.env")
URL = os.environ.get("MICU_URL", "https://www.micuapi.ai/v1/chat/completions")

cases = json.load(open(CASES))
spec = json.load(open(SPEC))
# only ship the subtask defs the failing episodes actually entered (keeps the prompt lean)
used = {s["type"] for c in cases["cases"] for s in c.get("subtask_statuses", [])} | \
       {c.get("stuck_subtask") for c in cases["cases"]}
spec_subset = {t: d for t, d in spec.items() if t in used}
manual = open(_abs(args.manual), encoding="utf-8").read() if os.path.exists(_abs(args.manual)) else "(manual not found)"

INSTR = """You are repairing a SMALL (8B) text-game agent's SCHEMA using its real failure logs on
ALFWorld (household tasks). The runtime walks a fixed subtask sequence; inside each subtask the 8B
alternates between an Executor (reads goal + executor_sys_rules + base_actions + core/memory/return
state, outputs ONE text command) and a StateUpdater (reads operation_space + the last
action/observation, outputs patch_ops). Each CASE gives the failed episode's goal, where the
sequence was stuck, the final subtask state, and the collapsed trajectory tail (action, observation,
patch_ops).

RUNTIME FACTS you must respect:
- The Executor sees ONLY core.* / memory.* / return.* fields — rules referencing anything else never match.
- Only the FIRST 3 executor_sys_rules are shown to the model. Rules must be literal
  "IF <state/observation evidence> THEN output <exact command template>" lines, checked in order.
- The environment SILENTLY REWRITES an inadmissible command to a similar admissible one — e.g.
  "move X to drawer 1" issued while standing at countertop 3 becomes "move X to countertop 3".
  The agent MUST "go to <receptacle>" FIRST and only then put/move; a "move" to the wrong place
  must never be recorded as success.
- The agent carries at most ONE object. "put" and "move X to Y" only work at the CURRENT location.
- The StateUpdater may emit MULTIPLE patch_ops per response; ops fire only when their precondition
  text matches the observation literally.

Diagnose WHY each failure happened and propose REPAIRS. HARD CONSTRAINTS:
- You may ONLY edit TEXT of an existing subtask_type, via exactly two repair fields:
  * field="executor_rules": proposed_rules = the COMPLETE REPLACEMENT list (MAX 3 strings) for that
    subtask's executor_sys_rules. Order by priority; the first rule must handle the common case.
    Rules may reference core.agent_position, core.inventory, memory.<field>, return.<field>.
  * field="operation_note": proposed_text = ONE caveat line appended to the StateUpdater's
    operation_space (use it for update-side mistakes: wrong value written, op never fired, op
    fired on wrong evidence).
- You may NOT change structure: no new/removed subtasks, no sequence/done_when_all/allowed-ops/
  base_actions edits. If the true fix is structural, report kind="STRUCTURAL" with
  proposed_text describing it — it will be flagged for a human, not applied.
- Ground every repair in concrete log evidence (quote the action/observation). The 8B reads rules
  LITERALLY — spell out the exact command template with <placeholders> bound to visible fields.
- Cover the DOMINANT failure mode first (look at failures_by_family / stuck_subtask counts), then
  the long tail. Output at most ONE executor_rules repair per subtask_type (it is a replacement).
- Classify kind: "K" = experience caveat the docs don't state, "P" = generalizable wording the
  compiler should always emit, "STRUCTURAL" = needs human.

Output ONLY a JSON array, each element:
{"addresses_families":[...], "subtask_type":"<TYPE>", "field":"executor_rules|operation_note|STRUCTURAL",
 "evidence":"<log quote>", "diagnosis":"<one line>",
 "proposed_rules":["...", "..."] (executor_rules only) | "proposed_text":"..." (otherwise),
 "kind":"K|P|STRUCTURAL"}
"""

prompt = (INSTR
          + "\n\n============ FAILURE CASES ============\n" + json.dumps(cases, ensure_ascii=False)
          + "\n\n============ CURRENT SUBTASK SPECS (relevant subset) ============\n" + json.dumps(spec_subset, ensure_ascii=False)
          + "\n\n============ ENVIRONMENT MANUAL ============\n" + manual
          + "\n\nNow output ONLY the JSON array of repairs.")

payload = {"model": args.model, "store": False,
           "reasoning_effort": os.environ.get("GEN_EFFORT", "high"),
           "messages": [{"role": "user", "content": prompt}]}

def call():
    p = subprocess.run(
        ["curl", "-sS", "-L", "--retry", "4", "--retry-all-errors", "-m", "600", URL,
         "-H", f"Authorization: Bearer {KEY}", "-H", "Content-Type: application/json", "-d", "@-"],
        input=json.dumps(payload), capture_output=True, text=True)
    if p.returncode != 0:
        sys.exit(f"curl failed rc={p.returncode}: {p.stderr[:500]}")
    return p.stdout

print(f"cases: {len(cases['cases'])}  spec subtasks shipped: {len(spec_subset)}  "
      f"prompt chars: {len(prompt)}  (sending to {args.model})...", flush=True)
content = None
for attempt in range(1, 5):
    raw = call()
    try:
        resp = json.loads(raw)
        content = resp["choices"][0]["message"]["content"]
        if not content:
            raise ValueError(f"empty content; head={raw.strip()[:120]!r}")
        print("usage:", resp.get("usage"))
        break
    except Exception as e:
        print(f"  attempt {attempt}/4 bad response ({e}); head={raw.strip()[:120]!r}", flush=True)
        if attempt < 4:
            time.sleep(20)
if content is None:
    sys.exit("all 4 attempts failed — re-run.")

m = re.search(r"\[.*\]", content, re.S)
repairs = json.loads(m.group(0) if m else content)
json.dump(repairs, open(OUT, "w"), indent=2, ensure_ascii=False)
kinds = {}
for r in repairs:
    kinds[r.get("kind", "?")] = kinds.get(r.get("kind", "?"), 0) + 1
print(f"OK -> {os.path.relpath(OUT, HERE)}  ({len(repairs)} repairs; kinds={kinds})")
applic = [r for r in repairs if r.get("field") in ("executor_rules", "operation_note")]
print(f"  applicable at compile time: {len(applic)}; flagged-for-human (structural): {len(repairs) - len(applic)}")

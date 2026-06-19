#!/usr/bin/env python3
"""External run-log analyzer: failure CASES -> text-only schema REPAIRS (gpt/opus via micu).

Reads a workspace's cases.json (from distill_runlog.py) + the spec being repaired
(<WS>/compile/subtask_spec.json) + the workflow doc, and asks a big model to diagnose each
failure and propose repairs scoped to parse_rules / executor_sys_rules TEXT only — NO structural
edits (triggers, allow-lists, done_when_all, sequences are off-limits and enforced again at
injection time in compile.py). This is the R/K repair layer, driven by real 8B run logs, never by
golden traces.

Run (you run it; the assistant is blocked from external sends):
    python3 analyze_runlog.py --input GPT
    # creds from SchemaGen/.env (MICU_KEY / MICU_URL / GEN_MODEL)
Output: <WS>/repairs.json   (consumed by `compile.py --input <WS>`)
"""
import argparse, json, os, subprocess, sys, re, time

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

ap = argparse.ArgumentParser(description="Diagnose tau2 failure cases -> text-only schema repairs.")
ap.add_argument("--input", required=True, help="workspace folder (reads <WS>/cases.json + <WS>/compile/subtask_spec.json)")
ap.add_argument("--cases", help="override cases.json path")
ap.add_argument("--spec", help="override subtask_spec.json path")
ap.add_argument("--workflow", default=os.path.join("telecom_data", "workflow_solo.md"),
                help="workflow doc (the ground-truth procedure) appended for context")
ap.add_argument("--model", default=os.environ.get("GEN_MODEL", "gpt-5.5"))
args = ap.parse_args()

WS = _abs(args.input)
CASES = _abs(args.cases) if args.cases else os.path.join(WS, "cases.json")
SPEC = _abs(args.spec) if args.spec else os.path.join(WS, "compile", "subtask_spec.json")
WF = _abs(args.workflow)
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
# only ship the subtask defs whose tools appear in the failing trajectories (keeps the prompt lean)
used_tools = {st["tool"] for c in cases["cases"] for st in c["trajectory"]}
def touches(d): return any(a.get("tool") in used_tools for a in d.get("base_actions", [])) if isinstance(d, dict) else False
spec_subset = {t: d for t, d in spec.items() if touches(d)}
workflow = open(WF, encoding="utf-8").read() if os.path.exists(WF) else "(workflow doc not found)"

INSTR = """You are repairing a SMALL (8B) tool-using agent's SCHEMA using its real failure logs on a
telecom diagnostic benchmark. Each CASE is a failed task: what the environment required
(success_criteria), how the run ended (termination_reason / loop), and the agent's tool trajectory
with truncated tool OUTPUTS. The schema drives the 8B: each subtask has parse_rules (how to map a
tool's output text into task_state fields) and executor_sys_rules (how to call its tool).

Diagnose WHY each failure happened and propose REPAIRS. HARD CONSTRAINTS:
- You may ONLY edit TEXT in parse_rules or executor_sys_rules of an existing subtask_type.
- You may NOT change structure: no new/removed subtasks, no trigger/guard edits, no allowed-list,
  no done_when_all, no sequence. If the true fix is structural, still report it as kind="STRUCTURAL"
  with field="trigger" and proposed_text describing it — it will be flagged for a human, not applied.
- Ground every repair in concrete log evidence (quote the tool output or the loop). The 8B reads
  rules LITERALLY: prefer explicit two-branch value mappings and literal sentinel handling
  (e.g. "Current APN Name: broken" means apn is broken -> set apn_broken=true).
- Classify kind: "R" = domain-perception caveat (8B misreads a value/sentinel/collision),
  "P" = generalizable wording the compiler should always emit, "STRUCTURAL" = needs human.

Output ONLY a JSON array, each element:
{"addresses_task_ids":[...], "subtask_type":"<TYPE>", "field":"parse_rules|executor_sys_rules|trigger",
 "evidence":"<log quote>", "diagnosis":"<one line>", "proposed_text":"<exact line to add>", "kind":"R|P|STRUCTURAL"}
"""

prompt = (INSTR
          + "\n\n============ FAILURE CASES ============\n" + json.dumps(cases, ensure_ascii=False)
          + "\n\n============ CURRENT SUBTASK SPEC (relevant subset) ============\n" + json.dumps(spec_subset, ensure_ascii=False)
          + "\n\n============ WORKFLOW DOCUMENT (ground truth) ============\n" + workflow
          + "\n\nNow output ONLY the JSON array of repairs.")

payload = {"model": args.model, "store": False,
           "reasoning_effort": os.environ.get("GEN_EFFORT", "high"),  # lower to dodge micu 524 on slow high-effort calls
           "messages": [{"role": "user", "content": prompt}]}

def call():
    p = subprocess.run(
        ["curl", "-sS", "-L", "--retry", "4", "--retry-all-errors", "-m", "600", URL,
         "-H", f"Authorization: Bearer {KEY}", "-H", "Content-Type: application/json", "-d", "@-"],
        input=json.dumps(payload), capture_output=True, text=True)
    if p.returncode != 0:
        sys.exit(f"curl failed rc={p.returncode}: {p.stderr[:500]}")
    return p.stdout

print(f"cases: {len(cases['cases'])}  spec subtasks shipped: {len(spec_subset)}  prompt chars: {len(prompt)}  "
      f"(sending to {args.model})...", flush=True)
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
applic = [r for r in repairs if r.get("field") in ("parse_rules", "executor_sys_rules")]
print(f"  applicable at compile time (parse_rules/executor_sys_rules): {len(applic)}; "
      f"flagged-for-human (structural): {len(repairs) - len(applic)}")

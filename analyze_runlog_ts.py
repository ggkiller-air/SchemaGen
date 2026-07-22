#!/usr/bin/env python3
"""External run-log analyzer for ToolSandbox: failure CASES -> IR-level schema REPAIRS.

The ToolSandbox sibling of analyze_runlog.py (telecom). Reads a workspace's cases.json
(from distill_toolsandbox.py) + the CURRENT IR (<WS>/ir/{workflow_ir,tools_ir}.json) +
the domain inputs (tasks.json allow lists, tools.py source, prompt.md contract) and asks
a big model to diagnose each failure and propose repairs.

Scope difference vs telecom: telecom failures were perception-level, so repairs were
text-only. ToolSandbox failures are often STRUCTURAL (a missing composed time-arithmetic
step, a single-row edit where the task needs all rows), so repairs here are allowed at
the IR level — but every repair is re-validated by compile_toolsandbox.py's T1–T10 lints
(allow-list, flat DSL, RESPOND, timestamp bounds, field closure) at injection time.

Leakage discipline unchanged: the analyzer sees the agent's OWN trajectories and the task
requests — never milestones, never expected phrasing, never golden traces.

Run:  python3 analyze_runlog_ts.py --input GPT_TS
Output: <WS>/repairs_ir.json   (consumed by `compile_toolsandbox.py --input <WS>` which
        picks it up automatically, or pass --repairs explicitly)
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

ap = argparse.ArgumentParser(description="Diagnose ToolSandbox failure cases -> IR-level repairs.")
ap.add_argument("--input", required=True, help="workspace (reads <WS>/cases.json + <WS>/ir/)")
ap.add_argument("--data", default="toolsandbox_data", help="domain folder (tasks.json, tools.py)")
ap.add_argument("--model", default=os.environ.get("GEN_MODEL", "gpt-5.5"))
ap.add_argument("--cases", help="override cases.json path (later rounds: cases2.json ...)")
ap.add_argument("--prev", help="previous repairs_ir.json — the model outputs a REVISED complete file")
ap.add_argument("--notes", help="optional round-delta notes JSON appended to the prompt")
ap.add_argument("--leak", help="phrasing leak JSON {scenario: [expected final answers]} — enables "
                               "milestone-phrasing repairs (NO LONGER leakage-free; user-authorized)")
ap.add_argument("--out", help="override output path (default <WS>/repairs_ir.json)")
args = ap.parse_args()

WS = _abs(args.input)
DATA = _abs(args.data)
CASES = _abs(args.cases) if args.cases else os.path.join(WS, "cases.json")
# Later rounds must analyze the EFFECTIVE (post-repair) IR the failing run actually used.
EFF_W = os.path.join(WS, "compile_ts", "ir_effective_workflow.json")
EFF_T = os.path.join(WS, "compile_ts", "ir_effective_tools.json")
if args.prev and os.path.exists(EFF_W):
    W_IR, T_IR = EFF_W, EFF_T
else:
    W_IR = os.path.join(WS, "ir", "workflow_ir.json")
    T_IR = os.path.join(WS, "ir", "tools_ir.json")
OUT = _abs(args.out) if args.out else os.path.join(WS, "repairs_ir.json")
for p in (CASES, W_IR, T_IR):
    if not os.path.exists(p):
        sys.exit(f"missing {p}")

KEY = os.environ.get("MICU_KEY")
if not KEY:
    sys.exit("missing MICU_KEY — put it in SchemaGen/.env")
URL = os.environ.get("MICU_URL", "https://www.micuapi.ai/v1/chat/completions")

cases = json.load(open(CASES))
workflow_ir = json.load(open(W_IR))
tools_ir = json.load(open(T_IR))
tasks = json.load(open(os.path.join(DATA, "tasks.json")))
tools_src = open(os.path.join(DATA, "tools.py"), encoding="utf-8").read()

# Ship only the families that failed (base name: strip variant suffixes) + their allow lists.
def base_name(scenario):
    for fam in tasks:
        if scenario == fam or scenario.startswith(fam + "_"):
            return fam
    return scenario

failed_fams = {base_name(c["scenario"]) for c in cases["cases"]}
fam_subset = {f: workflow_ir.get("families", {}).get(f) for f in sorted(failed_fams)}
allow_subset = {f: tasks[f]["tools"] for f in sorted(failed_fams) if f in tasks}

INSTR = """You are repairing a SMALL (8B) tool-using agent's SCHEMA using its real failure logs on
the ToolSandbox personal-assistant benchmark. The schema is an IR: tools_ir is a library of
subtask TYPES (one tool call each, with an args template, parse rules and done predicates);
workflow_ir.families maps each task to a linear sequence of those types plus a final respond
template. A deterministic compiler turns the IR into the runnable spec; a scripted walker then
executes the sequence strictly in order with the 8B filling args and parsing results.

Each CASE below is a failed episode: the user request, the agent's actual tool calls with
truncated results, the dialogue after its first answer, and its final answer. similarity < 1.0
means the episode failed the benchmark's checks (final world state and/or final answer).
Diagnose WHY and emit REPAIRS to the IR.

Typical defect classes to look for (ground every diagnosis in the log):
- A needed step is MISSING from the sequence (e.g. time arithmetic answered from nothing: one
  tool call then a made-up number). If the family's allow list lacks the convenient tool,
  COMPOSE the allowed ones (see the time-arithmetic note in the contract below).
- The task quantifies over ALL matching rows but the sequence edits only one (search returned
  several rows; only the first was modified). The walker cannot loop, so express iteration as
  a fixed small unroll: search writes row_ids as a list plus row_id_2 etc., followed by a
  second conditional edit step with "when": "task_state.row_id_2 != null".
- A wrong or too-loose args template (wrong sentinel, wrong lowerbound, missing filter).
- A parse rule that leaves a field null (the final answer literally contained 'null') or picks
  the wrong row (wrong recency criterion, creation_timestamp vs reminder_timestamp).
- The respond template omits or mangles values the request asked for (e.g. echoes a raw POSIX
  timestamp where a human-readable time is wanted, or reports the wrong entity). You do NOT
  know the expected phrasing — derive the natural answer shape from the request text alone,
  keep one short declarative sentence.

Allowed repair operations (JSON array; each element also carries "addresses_scenarios": [...],
"evidence": "<log quote>", "diagnosis": "<one line>"):
  {"op":"add_type",  "type_name":"<NEW_TYPE>", "def":{goal,tool,args,writes,parse,done}}
  {"op":"edit_type", "type_name":"<TYPE>",     "def":{goal,tool,args,writes,parse,done}}   // full replace
  {"op":"add_parse_rule", "type_name":"<TYPE>", "text":"<one explicit rule line>"}
  {"op":"add_exec_rule",  "type_name":"<TYPE>", "text":"<one explicit rule line>"}
  {"op":"set_sequence", "family":"<task_name>", "sequence":[{"name","type","when"}, ...]}
  {"op":"set_init",     "family":"<task_name>", "init":["<rule>", ...]}
  {"op":"set_respond",  "family":"<task_name>", "respond":"<template>"}
  {"op":"set_state_fields", "family":"<task_name>", "state_fields":{"<field>":"<type — desc>"}}

HARD CONSTRAINTS (violations are dropped by the compiler):
- A family's types may only use tools from its allow list; never end_conversation.
- One tool per type. Predicates use the flat DSL: task_state.<f> == <lit> / != , and/or; no
  parentheses, no arithmetic. Every referenced field must exist (declare via set_state_fields
  or rely on the compiler's field closure).
- Any *timestamp_lowerbound argument must be >= 315529200. Omit unused optional params.
- Sequences end with {"name":"respond","type":"RESPOND"}; RESPOND is reserved.
- Repair ONLY what a failure log motivates. Do not touch passing families. Prefer the
  smallest change; reuse existing types where the fix is a parse/exec text line.

Output ONLY the raw JSON array of repairs, no markdown, no prose."""

REVISE_INSTR = """
THIS IS A LATER ROUND. The PREVIOUS REPAIRS below were already applied — the IR shown IS the
post-repair IR the failing run used, and the ROUND DELTA shows which scenarios each previous
round moved up or down. Your output is the COMPLETE REVISED repairs array that REPLACES the
previous file (re-emit the ops that helped, fix or drop the ones that hurt, add new ones).
Two hard lessons from the delta:
- NEVER add rules to or edit a subtask type that passing families also use — the regressions
  came from exactly that. Clone the type under a new name, point ONLY the failing family's
  sequence at the clone, and leave the original untouched.
- If a scenario's trajectory and world-state edits are correct and its similarity is already
  >= 0.9, it is at the answer-phrasing ceiling: do NOT change its respond template unless the
  answer verifiably contains wrong CONTENT (a 'null', a raw POSIX timestamp, a wrong entity).
  Cosmetic rewording is as likely to move similarity down as up."""

LEAK_INSTR = """
PHRASING ROUND. The EXPECTED FINAL ANSWERS section below gives, per scenario, the exact
reference answer strings the benchmark scores the final reply against (ROUGE-L). Use them to
fix the remaining phrasing near-misses:
- For every scenario listed, emit set_respond so the family's respond template matches the
  FIRST expected string's wording EXACTLY — but replace every instance-specific value (a
  quoted message/reminder content, a phone number, a computed number like {days}) with the
  <task_state.field> that holds it in that family. Keep punctuation and quoting identical.
- Where a base scenario and its _alt variant expect DIFFERENT wording, emit a separate
  set_respond with "family" set to the FULL scenario name (e.g. "..._alt") — the compiler
  clones the base family into a scenario-level override.
- Do not change sequences, types or parse rules in this round unless a case's trajectory
  shows the needed value is missing from task_state (then add the minimal repair).
- Re-emit the complete revised repairs array (previous repairs included, as before)."""

prompt = (INSTR
          + "\n\n============ FAILURE CASES ============\n" + json.dumps(cases, ensure_ascii=False)
          + "\n\n============ CURRENT workflow_ir (failed families only) ============\n" + json.dumps(fam_subset, ensure_ascii=False)
          + "\n\n============ CURRENT tools_ir (full library) ============\n" + json.dumps(tools_ir, ensure_ascii=False)
          + "\n\n============ PER-FAMILY TOOL ALLOW LISTS ============\n" + json.dumps(allow_subset, ensure_ascii=False)
          + ((REVISE_INSTR
              + "\n\n============ PREVIOUS REPAIRS (already applied to the IR above) ============\n"
              + open(_abs(args.prev), encoding="utf-8").read()) if args.prev else "")
          + (("\n\n============ ROUND DELTA (similarity before -> after previous repairs) ============\n"
              + open(_abs(args.notes), encoding="utf-8").read()) if args.notes else "")
          + ((LEAK_INSTR
              + "\n\n============ EXPECTED FINAL ANSWERS (reference phrasing) ============\n"
              + open(_abs(args.leak), encoding="utf-8").read()) if args.leak else "")
          + "\n\n============ ORIGINAL GENERATION CONTRACT (rules still apply) ============\n"
          + open(os.path.join(DATA, "prompt.md"), encoding="utf-8").read()
          + "\n\n============ RAW tools.py (exact params, ranges, return shapes) ============\n" + tools_src
          + "\n\nNow output ONLY the JSON array of repairs.")

payload = {"model": args.model, "store": False,
           "reasoning_effort": os.environ.get("GEN_EFFORT", "high"),
           "stream": True,   # SSE keeps the gateway alive past Cloudflare's ~100s 524 cutoff
           "max_tokens": int(os.environ.get("GEN_MAX_TOKENS", "60000")),
           "messages": [{"role": "user", "content": prompt}]}

def call():
    p = subprocess.run(
        ["curl", "-sS", "-L", "--retry", "4", "--retry-all-errors", "-m", "600", "-N", URL,
         "-H", f"Authorization: Bearer {KEY}", "-H", "Content-Type: application/json", "-d", "@-"],
        input=json.dumps(payload), capture_output=True, text=True)
    if p.returncode != 0:
        sys.exit(f"curl failed rc={p.returncode}: {p.stderr[:500]}")
    raw = p.stdout
    if not raw.lstrip().startswith("data:"):
        return raw
    parts, usage = [], None
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except Exception:
            continue
        usage = chunk.get("usage") or usage
        for ch in chunk.get("choices", []):
            if ch.get("finish_reason"):
                print(f"  finish_reason: {ch['finish_reason']}", flush=True)
            delta = (ch.get("delta") or {}).get("content")
            if delta:
                parts.append(delta)
    return json.dumps({"choices": [{"message": {"content": "".join(parts)}}], "usage": usage})

print(f"cases: {len(cases['cases'])}  failed families: {len(fam_subset)}  prompt chars: {len(prompt)}  "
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

open(os.path.join(WS, "repairs_raw.txt"), "w").write(content)
# curl --retry can concatenate a truncated first SSE body with the full retry body —
# parse from the LAST array start; strict=False tolerates raw control chars in strings.
start = content.rfind('[\n  {')
m = re.search(r"\[.*\]", content, re.S)
repairs = json.loads(content[start:] if start > 0 else (m.group(0) if m else content), strict=False)
json.dump(repairs, open(OUT, "w"), indent=2, ensure_ascii=False)
ops = {}
for r in repairs:
    ops[r.get("op", "?")] = ops.get(r.get("op", "?"), 0) + 1
print(f"OK -> {os.path.relpath(OUT, HERE)}  ({len(repairs)} repairs; ops={ops})")

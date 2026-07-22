#!/usr/bin/env python3
"""External schema-IR generator (gpt-5.5 via the micu OpenAI-compatible endpoint).

Reads ONE domain folder (GEN_DOMAIN, default telecom_data/) and asks the model to emit
workflow_ir.json + tools_ir.json against the folder's contract. Nothing is hardcoded to a
specific domain — point GEN_DOMAIN at another folder with the same file layout to port.

Domain folder layout (only `prompt.md` is required; the rest are appended if present):
    prompt.md          the generation prompt (instructions + per-domain canonical vocab)
    workflow.md        the support workflow document
    main_policy.md     the main policy (suspension/payment/refuel rules), optional
    user_tools.py      device-side tool source
    tools.py           backend tool source

Run:  python3 gen_ir.py --data telecom_data --output GPT
      (key + url come from SchemaGen/.env — MICU_KEY, MICU_URL, optional GEN_MODEL)
Output: <output>/ir/{workflow_ir,tools_ir}.json   (a per-run workspace folder)
"""
import argparse, json, os, subprocess, sys, re, time

HERE = os.path.dirname(os.path.abspath(__file__))
SG = HERE if os.path.exists(os.path.join(HERE, "compile.py")) else os.path.dirname(HERE)

def load_dotenv(path):  # tiny KEY=value loader; existing env vars win (setdefault)
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

load_dotenv(os.path.join(SG, ".env"))

def _abs(p):  # resolve a path relative to the SchemaGen root
    return p if os.path.isabs(p) else os.path.join(SG, p)

ap = argparse.ArgumentParser(description="Generate workflow_ir + tools_ir from a domain folder.")
ap.add_argument("--data", default=os.environ.get("GEN_DOMAIN", "telecom_data"),
                help="domain source folder (prompt.md + workflow/policy/tools sources)")
ap.add_argument("--output", default=os.environ.get("GEN_OUT", "out"),
                help="workspace folder; IR is written to <output>/ir/")
ap.add_argument("--model", default=os.environ.get("GEN_MODEL", "gpt-5.5"))
ap.add_argument("--golden", default=os.environ.get("GEN_GOLDEN", ""),
                help="OPT-IN: file or dir of golden reference traces to attach to the generation "
                     "prompt. Default off — attaching golden breaks the docs-only discipline, so "
                     "the workspace is stamped (ir/provenance.json) and results must be reported "
                     "as golden-assisted.")
args = ap.parse_args()

KEY = os.environ.get("MICU_KEY")
if not KEY:
    sys.exit("missing MICU_KEY — put it in SchemaGen/.env or export it.")
MODEL = args.model
URL = os.environ.get("MICU_URL", "https://www.micuapi.ai/v1/chat/completions")

DOMAIN = _abs(args.data)
OUT = os.path.join(_abs(args.output), "ir")

# Source files appended to the prompt after the contract, in this order. Missing files are
# skipped, so a new domain only needs the ones it has.
SOURCES = [   # (label, filename must CONTAIN, must NOT contain) — matched against the folder's files,
              # so naming variants (workflow_solo.md, tech_support_workflow.md, ...) all resolve.
    ("RAW WORKFLOW DOCUMENT", "workflow", None),
    ("RAW MAIN POLICY DOCUMENT", "policy", None),
    ("RAW user_tools.py (device tools)", "user_tools", None),
    ("RAW tools.py (backend tools)", "tools", "user"),
]

def _pick(include, exclude):
    for f in sorted(os.listdir(DOMAIN)):
        low = f.lower()
        if f == "prompt.md":
            continue
        if include in low and (exclude is None or exclude not in low):
            return f
    return None

def _read(name):
    return open(os.path.join(DOMAIN, name), encoding="utf-8").read()

prompt_path = os.path.join(DOMAIN, "prompt.md")
if not os.path.exists(prompt_path):
    sys.exit(f"missing {prompt_path} — every domain folder needs a prompt.md.")

prompt = _read("prompt.md")
for label, inc, exc in SOURCES:
    fn = _pick(inc, exc)
    if fn:
        prompt += f"\n\n============ {label} ============\n" + _read(fn)

# OPT-IN golden attachment. Kept out of SOURCES on purpose: golden must never be picked up
# implicitly from the domain folder — it only enters the prompt via the explicit switch.
golden_files = []
if args.golden:
    gp = _abs(args.golden)
    if os.path.isdir(gp):
        golden_files = [os.path.join(gp, f) for f in sorted(os.listdir(gp))
                        if os.path.isfile(os.path.join(gp, f))]
    elif os.path.isfile(gp):
        golden_files = [gp]
    else:
        sys.exit(f"--golden path not found: {gp}")
    for f in golden_files:
        prompt += (f"\n\n============ GOLDEN REFERENCE TRACES ({os.path.basename(f)}) ============\n"
                   + open(f, encoding="utf-8").read())
prompt += "\n\nNow output the single JSON object {\"workflow_ir\":..., \"tools_ir\":...}."

payload = {"model": MODEL, "store": False,
           "reasoning_effort": os.environ.get("GEN_EFFORT", "high"),
           "stream": True,   # SSE keeps the gateway alive past Cloudflare's ~100s 524 cutoff
           "max_tokens": int(os.environ.get("GEN_MAX_TOKENS", "60000")),  # the gateway's
           # default completion cap truncates large IRs mid-JSON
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
        return raw                      # non-stream response (error body etc.) — old path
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
    # Re-shape to the non-streaming schema the caller expects.
    return json.dumps({"choices": [{"message": {"content": "".join(parts)}}], "usage": usage})

print(f"domain: {DOMAIN}\nprompt chars: {len(prompt)}  (sending to {MODEL}, high effort)...", flush=True)
content = None
for attempt in range(1, 5):                       # gateway 524 / origin timeouts are transient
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
    sys.exit("all 4 attempts failed (likely 524 origin timeout) — re-run the command.")

os.makedirs(OUT, exist_ok=True)
# Provenance stamp: downstream eval/reporting must distinguish docs-only IR from
# golden-assisted IR. Written on every run so a stale stamp can't survive a re-run.
json.dump({"domain": os.path.relpath(DOMAIN, SG), "model": MODEL,
           "golden_attached": bool(golden_files),
           "golden_files": [os.path.relpath(f, SG) for f in golden_files]},
          open(os.path.join(OUT, "provenance.json"), "w"), indent=2)
open(os.path.join(OUT, "raw_content.txt"), "w").write(content)  # keep the raw reply: a
# malformed JSON must be repairable offline instead of costing a full regeneration.
m = re.search(r"\{.*\}", content, re.S)          # strip any accidental ``` fences
obj = json.loads(m.group(0) if m else content)
json.dump(obj["workflow_ir"], open(os.path.join(OUT, "workflow_ir.json"), "w"), indent=2)
json.dump(obj["tools_ir"], open(os.path.join(OUT, "tools_ir.json"), "w"), indent=2)
nodes = obj["workflow_ir"].get("nodes", {})
rel = os.path.relpath(OUT, SG)
print(f"OK -> {rel}/  nodes={len(nodes)}  tools={len(obj['tools_ir'])}  "
      f"families={list(obj['workflow_ir'].get('families', {}))}")

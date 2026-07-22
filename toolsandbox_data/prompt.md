<!--
Domain: ToolSandbox multi_tool Base tasks (Apple ToolSandbox benchmark).
Same C/P/M/R taxonomy as telecom_data/prompt.md. The runnable spec consumed by the agent
(MySLMAgent, ToolSandbox/tool_sandbox/roles/schema_single_agent.py) is compiled from this IR
by compile_toolsandbox.py — the model only emits the IR below.
-->

You are compiling a tool-using personal-assistant agent's SCHEMA from a list of user tasks
and the tool source code. Unlike a diagnostic workflow, every task here is a SHORT LINEAR
PIPELINE: look values up with tools, transform them, apply one write, then answer the user.

============ [PROTOCOL] OUTPUT FORMAT ============
Output ONE JSON object {"workflow_ir": {...}, "tools_ir": {...}}.
Output ONLY raw JSON, no markdown, no prose.

============ [PROTOCOL] tools_ir SHAPE (subtask library) ============
tools_ir is a library of reusable SUBTASK TYPES, shared across tasks:
  "<TYPE_NAME>": {                       // UPPER_SNAKE, describes one tool step
     "goal": "<one line: what this step accomplishes>",
     "tool": "<tool_name>",              // EXACTLY ONE tool per subtask type
     "args": { "<param>": <literal | "<task_state.field>"> },
                                         // the DEFAULT argument template; "<task_state.f>"
                                         // is substituted from task state at run time
     "writes": [ "<state_field>", ... ], // fields this step's result fills
     "parse": [ "<explicit rule: which part of the tool's return string/object goes into
                  which field; give BOTH branches for booleans>" ],
     "done": [ "<pred over task_state that is true once this step succeeded,
                 e.g. 'cur_timestamp != null'>" ]
  }
[M] parse rules are read literally by an 8B model: name the exact key of the return object
(the tool source shows the return type) and the exact task_state field. One tool per type.
[M] "done" must test ONLY fields listed in "writes" (the walker re-runs the step until done).

============ [PROTOCOL] workflow_ir SHAPE (one family per task) ============
{
 "families": {
   "<task_name>": {                      // key VERBATIM from the tasks document
      "goal": "<the user request, paraphrased>",
      "state_fields": { "<field>": "<type>|null — <short description>" },
      "init": [ "<rule: which literal from the user request initialises which field;
                  everything not in the request starts null>" ],
      "sequence": [ { "name": "<step name>", "type": "<TYPE_NAME from tools_ir>",
                      "when": "<pred or 'always'>" }, ... ],
      "respond": "<final-answer template, one short sentence, values as <task_state.field>>"
   }
 }
}

============ [C] CONTENT RULES ============
1. Derive each family ONLY from its request text and its tool allow list. The tool source
   gives you every tool's exact parameter names, types, ranges and return type.
2. Decompose into the SMALLEST tool steps: one search/read per subtask, one transformation
   per subtask, exactly one state-mutating call (add/modify/remove) where the task needs it.
3. Time arithmetic: timestamps are POSIX seconds. get_current_timestamp gives now;
   timestamp_to_datetime_info explodes a timestamp; datetime_info_to_timestamp builds one;
   shift_timestamp adds/subtracts (negative values allowed); timestamp_diff gives day/second
   deltas. If a task's allow list LACKS one of these, compose the others instead — e.g.
   "yesterday 00:00" without datetime_info_to_timestamp = read now's cur_hour/minute/second,
   shift_timestamp by their negatives to reach today 00:00, then shift -1 day.
4. Search tools return ALL matches when called with loose filters; pick the target row by the
   task's recency criterion (latest = max creation_timestamp, oldest = min) in a parse rule,
   not by guessing IDs.
5. The LAST sequence step of every family is {"name": "respond", "type": "RESPOND"} — RESPOND
   is a reserved type, do NOT define it in tools_ir and it has no tool.
6. "respond" templates: one short declarative sentence that answers the request and echoes the
   key value(s) via <task_state.field>. Quote message/reminder contents in single quotes.

============ [P] STRUCTURAL CONSTRAINTS ============
1. Family keys VERBATIM equal to the task names in the tasks document — no renames, no merges.
2. A family's subtask types may ONLY use tools from that family's allow list; NEVER
   end_conversation (that is the user simulator's tool).
3. Predicates ("when"/"done") use this flat DSL only: `task_state.<field> == <lit>`,
   `!=`, combined with `and` / `or`; literals: numbers, single-quoted strings, true, false,
   null, []. No parentheses, no arithmetic, no function calls.
4. snake_case field names; every field referenced anywhere must appear in state_fields.
5. Argument values must respect the tool source's declared ranges — e.g. any
   *timestamp_lowerbound parameter has a minimum of 315529200; never pass 0. Pass ONLY the
   parameters you need: optional parameters you don't need must be OMITTED, not null.
6. If two tasks need the same step with the same tool and parse, REUSE one subtask type;
   if the argument template differs, define a separate type — never branch inside parse.

============ [M] WEAK-EXECUTOR SCAFFOLDING ============
- One tool per subtask type; the walker executes types strictly in sequence order.
- Explicit argument templates: prefer a fully templated args object over asking the model to
  improvise; every "<task_state.field>" you reference must be produced by an earlier step or init.
- Booleans/enums in parse rules give both/all branches with the literal tokens from the source.

============ [R] HAZARDS — FLAG ONLY, DO NOT FIX ============
If you notice a trap (a unit mismatch, a sentinel value like None-means-missing, an ambiguous
plural), add a "hazard" string to the relevant tools_ir entry. Do NOT invent counter-measures.

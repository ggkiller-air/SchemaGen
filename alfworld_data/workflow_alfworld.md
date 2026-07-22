# ALFWorld Household Task Workflow (environment manual)

This document describes the ALFWorld text environment and the six task families the agent
must complete. It is an ENVIRONMENT MANUAL: it states the facts of the world (entities,
commands, observation grammar, task definitions and success conditions). It intentionally
contains NO step-by-step solution procedures.

## 1. World model

- The agent is in a single household room (kitchen / bedroom / bathroom / living room).
- The room contains RECEPTACLES (fixed locations the agent can go to: e.g. `cabinet 4`,
  `drawer 2`, `countertop 1`, `fridge 1`, `microwave 1`, `sinkbasin 1`, `garbagecan 1`,
  `desk 1`, `shelf 3`, `safe 1`, `sidetable 2`, `bed 1`, `armchair 1`) and OBJECTS
  (portable items: e.g. `apple 2`, `mug 1`, `book 3`, `cd 1`, `desklamp 1`).
- Every entity has a concrete id of the form `<name> <N>` (lowercase name + integer).
  Commands only work with concrete ids; a bare category name (`apple`) is not a valid
  argument.
- The initial observation lists every receptacle in the room, e.g.:
  `You are in the middle of a room. Looking quickly around you, you see a cabinet 4, a
  cabinet 3, a cabinet 2, a cabinet 1, a countertop 1, a fridge 1, ...`
- The agent can be at ONE receptacle at a time and can carry at most ONE object at a time
  (`pick_two_obj_and_place` therefore requires two separate carry-and-place trips).
- Objects are distributed among receptacles at episode start; their locations are unknown
  until the agent goes to a receptacle (and opens it, if closed) and reads the observation.
- Some receptacles are OPENABLE containers (cabinets, drawers, fridge, microwave, safe).
  A closed container hides its contents; the agent must `open` it to see or take items.
  Non-openable surfaces (countertop, desk, shelf, sidetable, bed, garbagecan) show their
  contents on arrival.
- Appliance receptacles have special functions:
  - `microwave <N>` heats a carried object.
  - `fridge <N>` cools a carried object.
  - `sinkbasin <N>` cleans a carried object.
  - `desklamp <N>` / `floorlamp <N>` is an OBJECT that can be turned on (`use`) to look at
    another object under its light.

## 2. Command grammar

Exactly these commands exist. `<object>` / `<receptacle>` are always concrete ids.

| command | effect |
|---|---|
| `go to <receptacle>` | move to that receptacle; observation reports arrival and visible contents |
| `open <receptacle>` | open a closed container at the current location |
| `close <receptacle>` | close an open container |
| `take <object> from <receptacle>` | pick up a visible object at the current location (only if hands are free) |
| `move <object> to <receptacle>` | put the carried object in/on the current receptacle |
| `heat <object> with <receptacle>` | heat the carried object using a microwave at the current location |
| `cool <object> with <receptacle>` | cool the carried object using a fridge at the current location |
| `clean <object> with <receptacle>` | clean the carried object using a sinkbasin at the current location |
| `use <object>` | turn on a lamp at the current location |
| `examine <object>` | look at an object at the current location |
| `inventory` | report what the agent is carrying |
| `look` | re-describe the current location (safe no-op) |

Command preconditions that matter:
- All interactions (`open/take/move/heat/cool/clean/use/examine`) require the agent to BE
  AT the relevant receptacle first (`go to` it and see the arrival confirmation).
- `take` fails while already carrying something; `move` fails while carrying nothing.
- `heat/cool/clean` operate on the CARRIED object and name the appliance at the current
  location; the container does not need to be opened first.
- An invalid or inapplicable command returns the observation `Nothing happens.` — the
  state did not change.

## 3. Observation grammar

The environment answers each command with one short English sentence. The load-bearing
patterns (verbatim formats):

- Arrival: `You arrive at <receptacle>. On the <receptacle>, you see a <object>, ...`
  (or `... you see nothing.`)
- Closed container on arrival: `The <receptacle> is closed.`
- Opening: `You open the <receptacle>. The <receptacle> is open. In it, you see a <object>, ...`
- Pickup: `You pick up the <object> from the <receptacle>.`
- Placement: `You move the <object> to the <receptacle>.`
- Heating: `You heat the <object> using the <receptacle>.`
- Cooling: `You cool the <object> using the <receptacle>.`
- Cleaning: `You clean the <object> using the <receptacle>.`
- Lamp: `You turn on the <object>.`
- Inventory: `You are carrying: a <object>.` or `You aren't carrying anything.`
- Failure / no-op: `Nothing happens.`

Only these sentences are trustworthy evidence of a state change. The absence of an error
is NOT evidence of success; `Nothing happens.` means the command failed.

## 4. Task families (goal grammar + success condition)

Goals are given as one English sentence. `<obj>` is an object CATEGORY word (`apple`),
never a concrete id; the agent must find a concrete instance (`apple 2`) itself.

1. `pick_and_place_simple` — goal text like `put a <obj> in/on <recep>.` or
   `move a <obj> to <recep>.`
   Success: some instance of `<obj>` is in/on some instance of `<recep>`.

2. `look_at_obj_in_light` — goal text like `look at <obj> under the <lamp>.` or
   `examine the <obj> with the <lamp>.`
   Success: the agent is carrying an instance of `<obj>` (or has it at the lamp's
   location) and has turned on the lamp (`use <lamp id>`).

3. `pick_clean_then_place_in_recep` — goal text like `put a clean <obj> in/on <recep>.`
   or `clean some <obj> and put it in <recep>.`
   Success: an instance of `<obj>` has been cleaned (sinkbasin) and is in/on `<recep>`.

4. `pick_heat_then_place_in_recep` — goal text like `put a hot <obj> in/on <recep>.` or
   `heat some <obj> and put it in <recep>.`
   Success: an instance of `<obj>` has been heated (microwave) and is in/on `<recep>`.

5. `pick_cool_then_place_in_recep` — goal text like `put a cool <obj> in/on <recep>.` or
   `cool some <obj> and put it in <recep>.`
   Success: an instance of `<obj>` has been cooled (fridge) and is in/on `<recep>`.

6. `pick_two_obj_and_place` — goal text like `put two <obj> in/on <recep>.` or
   `find two <obj> and put them in <recep>.`
   Success: TWO DISTINCT instances of `<obj>` are in/on `<recep>`. The agent carries one
   object at a time, so the two instances must be delivered in two separate trips.

Common facts across all families:
- The target object's location is initially unknown; the room's receptacle list (from the
  initial observation) is the complete search space.
- If a goal names a receptacle category with several instances (`cabinet`), placing into
  any instance counts; the conventional deterministic choice is the lowest-numbered id.
- Episodes have a step budget; wasted actions (revisiting receptacles, invalid commands)
  consume it.

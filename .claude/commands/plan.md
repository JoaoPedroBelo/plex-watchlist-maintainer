---
description: Plan a change to this project: read the accepted ADRs, work out whether a new or revised ADR is needed, and only then write code. WAIT for the user to confirm.
---

# Plan

Produce a plan before writing any code. In this project the **accepted ADRs and the code are the
source of truth**, and every design decision is recorded — code that contradicts an accepted ADR
without superseding it is a defect even if it works.

> The functional spec under `docs/specs/` and the plan under `docs/plans/` describe **version 1**,
> whose design was replaced. They are historical records, deliberately left unchanged. **Do not plan
> from them.** Start from [ADR-010](../../docs/decisions/adr-010-watchlist-as-output.md), which
> describes the current design, and from `CLAUDE.md`.

## Process

1. **Read the current design** — `CLAUDE.md` for the invariants, ADR-010 for why the watchlist is the
   output, and the accepted ADRs (004, 006, 007, 009, 010). Check the status header of any ADR you rely
   on: five of the ten are superseded.
2. **Restate the requirement** in your own words, and name the invariant or behaviour it touches.
3. **Check the ADR boundary** — walk `docs/decisions/` and classify the change:
   - **covered by an accepted ADR** → cite it and proceed
   - **contradicts an accepted ADR** → the ADR must be superseded **before** the code. Draft the new
     ADR, and mark the old one rather than editing it
   - **a new architectural decision** → a new `adr-NNN-slug.md` with the next free number, never
     reusing one
   - **an implementation detail with no decision in it** → no ADR, proceed

   Changes that **always** need an ADR: changing or unpinning a dependency, adding one, changing where
   state lives or its format, changing the matching strategy, changing how the verdict is reached,
   changing the error policy, and anything that adds a new write to the user's watchlist.
4. **Verify claims about the API** — any step that depends on `plexapi` behaviour goes through the
   `plexapi-verifier` agent and cites `file:line`. Never plan from memory about this API: the original
   spec was wrong about it more than once.
5. **Check the change against the data-loss invariants** and say explicitly that none is violated, or
   which one is and why:
   - no verdict, no write
   - a partial failure abandons the whole plan
   - the removal brake, including the "would remove everything" guard
   - a corrupt state file raises rather than starting empty
   - a hand-removed show is never resurrected
   - the token never reaches a log
6. **Say what the failure mode is.** This script deletes entries from a list the user curated by hand,
   with no undo and no backup. For any change that touches a write path, state plainly what happens if
   it is wrong, and how a dry run would reveal it.
7. **Write the plan as ordered steps** — each with the concrete file and the test that proves it. TDD
   is mandatory: the failing test comes first.
8. **Wait for confirmation.** Explicit approval is REQUIRED before touching code.

## Output format

```
# Plan: [name of the change]

## What changes, and why
[the requirement restated, and the invariant or behaviour it touches]

## ADR boundary
[covered by / contradicts / new decision / no decision — with the ADR cited]

## API claims to verify
[each claim, and the file:line that confirms it]

## Invariants
[each data-loss invariant, and why this change does not violate it]

## Failure mode
[what happens if this is wrong, and how a dry run would show it]

## Steps
1. [failing test] → [file]
2. [implementation] → [file]
...

## Out of scope
[what this deliberately does not do]
```

Then stop and wait.

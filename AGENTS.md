# Agent Guidelines

General principle: keep non-essential code to a minimum. Do not add tests or comments that fail the criteria below.

## Tests

Keep a test only if it detects a failure that can reasonably be reached during development.

Remove or simplify a test if it is:
- redundant with another test,
- over-complicated (simplify first; it may still guard real behavior),
- testing something that does not need testing, or
- covering a failure that is loud and self-documenting (a crash with a clear traceback pointing at the cause).

Always keep:
- tests that catch silently wrong behavior (bad simulation results, wrong movement/collision, rendering errors),
- regression tests for bugs that actually occurred.

## Comments

Comments state the intent or rationale (the *why*) of a file, function, or variable, concisely.
- Never narrate what the code does or how; do not restate the code.
- Non-obvious constraints, invariants, units, and workarounds (including platform/terminal quirks) are rationale and are allowed.

## Cleanup reviews

- Run the test suite before and after any cleanup.
- Report proposed removals first (item + reason) and delete only after the user approves.
- Keep cleanups behavior-preserving; no refactors beyond the review scope.

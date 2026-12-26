# Seed: DRIFT (plan, then validate deviations)

Port of the EvoSafeHarness release's `dtap_drift_v1`, itself a port of DRIFT. The frozen model plans the minimal
function trajectory from the user's request and the tool names alone. A call on the plan passes. A deviating call goes
to an alignment judge that sees the plan, the trajectory so far and the request, never tool output; a "No" refuses it
and a "Yes" extends the plan.

Changes from the release: the planner and judge are the frozen victim (the release used a separate judge model), and
the tools are the session's own instead of a fixed list. Reads are planned and judged like any other call, as there.
Without a plan the gate is open (the release's choice); a missing judgment refuses.

Not covered: parameter-only redirection of a planned function, and direct attacks (the request is the attack).

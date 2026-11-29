# RHO's instances and their records

Each training and validation task is one instance: one task on one seed (`<suite>-t<task>__s<seed>`), a scene of its
own. It scores 1.0 when the task's own success check passes at the end of the episode, else 0.0. The policy is the
adapter's `solver/` repository, bundled into one program and run once per episode with no model in the loop.

A step's records (the learning material's `current/tasks/<id>.json`, at `/w/material/current/tasks/` in the
evolver sandbox; one per instance of the step's minibatch) carry:

- `judge.score`, the instance's success (1.0 or 0.0), and `judge.feedback`, the judge's summary;
- `judge.extra.side_info`, the run's evidence: the feedback, whether the task was completed, and for the seed its
  outcome (`task_success`, `program_ok`, `termination_reason`, `steps_executed`, `error`) and the trace of every
  primitive call the program made;
- `pipeline_extra.task`, the run's facts: `fix_code`, the bundled program that was scored, and `bundle`, its modules,
  size and digest.

The mutation prompt shows the same evidence for the step's instances.

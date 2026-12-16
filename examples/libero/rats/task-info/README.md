# RATs on LIBERO

Play (training): RATs proposes its own manipulation tasks in LIBERO's tabletop scenes, writes each one's BDDL, checks
that the environment instantiates, and has its execution team (planner, policy writer, verifiers, failure diagnoser)
solve it with a Franka arm through RATs' Code-as-Policy API (SAM3 segmentation, a grasp planner, PyRoki inverse
kinematics), up to six attempts (five retries). Its memory team turns each success into reusable skills and each
failure into lessons. No benchmark task is given during play.

Evaluation: RATs Exec on LIBERO tasks with the learned skill library frozen; a trial succeeds when LIBERO's own goal
check passes.

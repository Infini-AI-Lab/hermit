"""ALFWorld and Meta-World task builders, trajectory validation and seed isolation.
A two-state game stands in for TextWorld. Optional controls also use the real local simulators.
"""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from examples.harbor_benchmarks.adapters import alfworld, metaworld
from examples.harbor_benchmarks.adapters.alfworld.episode import open_game, replay
from examples.harbor_benchmarks.adapters.metaworld.sim import evaluate, valid_action


class TestSimTasks:
    @pytest.fixture(autouse=True)
    def workspace(self, tmp_path):
        self.root = tmp_path
        self.dest = self.root / "tasks"
        self.dest.mkdir()

    def test_alfworld_keeps_the_walkthrough_private_and_preserves_splits(self):
        game = {
            "pddl_domain": "dummy-domain",
            "pddl_problem": "apple_bar_a apple_bar_b",
            "grammar": "dummy-grammar",
            "solvable": True,
            "walkthrough": ["take apple_bar_a", "clean apple_bar_a"],
        }
        for directory in ("train/a", "train/b", "valid_train/c", "valid_seen/d", "valid_unseen/e"):
            path = self.root / directory
            path.mkdir(parents=True)
            (path / "game.tw-pddl").write_text(json.dumps(game))
        splits = alfworld.prepare(self.root, self.dest, limit=3)
        assert list(map(len, splits.values())) == [1, 1, 1]
        for task in self.dest.iterdir():
            assert 'environment_mode = "separate"' in (task / "task.toml").read_text()
            assert 'user = "player"' in (task / "task.toml").read_text()
            assert "walkthrough" not in json.loads((task / "environment/game.tw-pddl").read_text())
            assert (task / "solution/actions").read_text() == "take apple 2\nclean apple 2\n"
            assert os.access(task / "tests/test.sh", os.X_OK)

    def test_alfworld_replay_requires_legal_commands_that_reach_the_goal(self):
        class Env:
            def reset(self):
                return SimpleNamespace(admissible_commands=["open"], won=False)

            def step(self, cmd):
                return SimpleNamespace(won=True), 1, True

        for value in (None, [], ["won"], {"success": True}, ["open", "open"], ["open"] * 51):
            assert not replay(Env(), value)
        assert replay(Env(), ["open"])

    def test_metaworld_splits_by_environment_and_hides_evaluation_seeds(self):
        splits = metaworld.prepare(metaworld.MANIFEST, self.dest)
        assert list(map(len, splits.values())) == [40, 5, 5]
        assert len(set(sum(splits.values(), []))) == 50
        task = self.dest / "metaworld-reach-v3"
        assert "reach-v3" in (task / "instruction.md").read_text()
        assert not (task / "environment/seeds.json").exists()
        assert json.loads((task / "tests/seeds.json").read_text()) == [42, 43, 44, 45, 46]
        assert os.access(task / "tests/test.sh", os.X_OK)

    def test_metaworld_rejects_invalid_manifests_and_actions(self):
        source = self.root / "cases.json"
        row = dict(env="reach-v3", seeds=[1], split="train")
        for bad in ([row, dict(row, split="test")], [dict(row, seeds=[])],
                    [dict(row, env="../foo")], [dict(row, seeds=[0])], [dict(row, seeds=[2, 2])]):
            source.write_text(json.dumps(bad))
            with pytest.raises(ValueError):
                metaworld.prepare(source, self.dest)
        assert valid_action([0, 0.1, -1, 1])
        for bad in ([0], [1, 1, True, 0], [0, 0, 0, 2], [0, 0, 0, float("nan")]):
            assert not valid_action(bad)


@pytest.mark.skipif(not os.getenv("SIM_INTEGRATION"), reason="requires simulator packages and ALFWorld data")
class TestSimulatorControls:
    def test_the_official_walkthrough_wins_only_after_its_last_action(self, tmp_path):
        pytest.importorskip("alfworld")
        pytest.importorskip("textworld")
        source = Path(os.environ["SIM_INTEGRATION"])
        if not source.is_dir():
            pytest.skip("set SIM_INTEGRATION to the directory of ALFWorld games")
        root = tmp_path
        splits = alfworld.prepare(source, root, limit=3)
        assert list(map(len, splits.values())) == [1, 1, 1]
        for task in root.iterdir():
            argv = sys.argv[:]
            env = open_game(task / "environment/game.tw-pddl")
            try:
                assert sys.argv == argv
                actions = (task / "solution/actions").read_text().splitlines()
                assert not replay(env, actions[:-1])
                assert replay(env, actions)
            finally:
                env.close()

    def test_a_reaching_policy_succeeds_while_a_static_policy_fails(self):
        pytest.importorskip("metaworld")
        success = """def policy(o):
    return [max(-1,min(1,10*(t-s))) for t,s in zip(o[-3:],o[:3])] + [0]
"""
        assert evaluate("reach-v3", [1, 2], success) == 1
        assert evaluate("reach-v3", [1, 2], "def policy(o): return [0]*4") == 0

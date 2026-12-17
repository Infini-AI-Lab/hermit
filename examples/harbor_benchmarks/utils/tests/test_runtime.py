"""Generated Harbor settings tested through Hermit with tiny splits and a local Compose fixture.

The real OPRO parameter merger and Codex contract run without launching a model or Docker.
"""
import json
from argparse import Namespace
from pathlib import Path

import pytest
import yaml

from examples.harbor_benchmarks import bench
from examples.harbor_benchmarks.check import check_training
from hermit.agent.acting.workspace import installs
from hermit.agent.base.cli import Codex
from hermit.agent.base.endpoint import contract_problems
from hermit.agent.evolver.loader import find, instantiate
from hermit.config import Config


def config(tmp_path, name, **options):
    args = Namespace(harbor=tmp_path / "harbor", model="gpt-5.6-luna", vision_model="openai/gpt-4.1",
                     **{"vision_agent": "answer", "codex_release": None, **options})
    splits = {key: [key] for key in bench.SPLITS}
    data = bench.run_config(name, splits, args, tmp_path)
    path = tmp_path / "run.yaml"
    path.write_text(yaml.safe_dump(data))
    return Config.load(path)


@pytest.mark.parametrize("name", bench.INFO)
def test_codex_can_accept_the_sampling_parameters_of_every_training_bundle(tmp_path, name):
    cfg = config(tmp_path, name)
    evo = cfg.data["evolver"]
    _, params = instantiate(find(evo["name"], cfg.base), evo["params"])
    request = {"messages": [{"role": "user", "content": "Optimize this instruction."}]}
    request.update({k: params[k] for k in ("temperature", "max_tokens") if params.get(k) is not None})
    assert contract_problems(Codex(cfg.data["llm"]), request) == ([], [])


@pytest.mark.parametrize("name", sorted(bench.VISION))
def test_image_agents_receive_the_picture_through_their_own_interface(tmp_path, name):
    direct = config(tmp_path, name).data["agent"]
    assert direct["name"] == "answer"
    assert direct["params"]["attachments"] == ["/app/image.png"]
    cli = config(tmp_path, name, vision_agent="codex").data["agent"]
    assert cli["name"] == "codex"
    assert cli["params"]["args"] == ["--image=/app/image.png"]
    assert cli["params"]["web_search"] is False


def test_install_and_read_only_release_use_the_same_codex_version(tmp_path):
    install = config(tmp_path, "mbpp").data["agent"]["params"]
    assert install["version"] == bench.CODEX_VERSION
    assert not install.get("bin")
    default, = installs(install, None)
    assert default["version"] == bench.CODEX_VERSION and "probe" in default
    release = tmp_path / f"{bench.CODEX_VERSION}-x86_64-unknown-linux-musl"
    (release / "bin").mkdir(parents=True)
    binary = release / "bin/codex"
    binary.touch(mode=0o755)
    manifest = release / "codex-package.json"
    package = {"version": bench.CODEX_VERSION, "entrypoint": "bin/codex", "target": "x86_64-unknown-linux-musl"}
    manifest.write_text(json.dumps(package))
    c = config(tmp_path, "mbpp", codex_release=release).data
    params = c["agent"]["params"]
    mount, = c["environment"]["harbor"]["environment"]["mounts"]
    assert mount["read_only"] and mount["type"] == "bind"
    assert Path(mount["source"]) == release
    assert params["bin"] == mount["target"] + "/bin/codex"
    assert params["version"] == install["version"]
    mounted, = installs(params, None)
    assert mounted["version"] == default["version"] and mounted["bin"] == params["bin"]
    with pytest.raises(ValueError):
        config(tmp_path, "mbpp", codex_release=tmp_path)
    manifest.write_text(json.dumps({**package, "version": "0.164.0"}))
    with pytest.raises(ValueError, match="Linux Codex"):
        config(tmp_path, "mbpp", codex_release=release)
    manifest.write_text(json.dumps(package))
    (release / "auth.json").touch()
    with pytest.raises(ValueError, match="clean standalone"):
        config(tmp_path, "mbpp", codex_release=release)


def test_training_requires_a_scored_proposal_even_if_opro_finalized_the_seed():
    splits = {"train": ["a"], "val": ["b"]}
    seed = {"text": "Original prompt.", "train": {"a": 1}, "val": {"b": 1}}
    state = {"candidates": [seed], "steps": [{"replies": 0}], "final": 0}
    with pytest.raises(ValueError, match="new candidate"):
        check_training(state, splits)
    state["steps"][0]["replies"] = 1
    state["candidates"].append({"text": "New prompt.", "train": {"a": 0}})
    with pytest.raises(ValueError, match="incomplete OPRO val"):
        check_training(state, splits)
    state["candidates"][1]["val"] = {"b": 0}
    check_training(state, splits)  # The seed can legitimately win.


@pytest.mark.parametrize("reply", ["Original prompt.", " Original prompt.\n", " ", None])
def test_training_rejects_an_unchanged_or_empty_proposal_even_with_complete_scores(reply):
    scores = {"train": {"a": 1}, "val": {"b": 1}}
    state = {"candidates": [dict(scores, text="Original prompt."), dict(scores, text=reply)],
             "steps": [{"replies": 1}], "final": 0}
    with pytest.raises(ValueError, match="distinct"):
        check_training(state, {"train": ["a"], "val": ["b"]})


def test_user_network_forwards_the_guest_without_changing_the_vm_address(tmp_path):
    folder = tmp_path / "environment"
    folder.mkdir()
    compose = folder / "docker-compose.yaml"
    main = {"environment": {"VM_NET_IP": "172.30.0.2", "USER_PORTS": "5000,8080,9222"},
            "healthcheck": {"timeout": "5s"}, "volumes": ["cache:/osworld/cache"]}
    compose.write_text(yaml.safe_dump({"services": {"main": main}}))
    session = folder / "desktop/osworld/session.py"
    paths = [session, tmp_path / "tests/osworld/session.py", tmp_path / "tests/verifier.py",
             tmp_path / "tests/test.sh"]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('vm_ip = os.environ.get("VM_NET_IP", "172.30.0.2")\n')
    bench.use_qemu_forwarding(tmp_path)
    service = yaml.safe_load(compose.read_text())["services"]["main"]
    assert service["environment"]["NETWORK"] == "user"
    assert service["environment"]["VM_NET_IP"] == "127.0.0.1"
    assert "VM_NET_IP=172.30.0.2" in service["entrypoint"]
    assert "127.0.0.1:5000/screen_size" in service["healthcheck"]["test"][-1]
    assert service["volumes"] == main["volumes"]
    assert all('"127.0.0.1"' in path.read_text() for path in paths)


@pytest.mark.parametrize("value", [None, False, float("nan"), -1, 2])
def test_training_requires_valid_scores_for_every_candidate(value):
    splits = {"train": ["a"], "val": ["b"]}
    seed = {"text": "", "train": {"a": 0}, "val": {"b": 1}}
    proposal = {"text": "Try again.", "train": {"a": value}, "val": {"b": 0}}
    state = {"candidates": [seed, proposal], "steps": [{"replies": 1}], "final": 0}
    with pytest.raises(ValueError, match="incomplete OPRO train"):
        check_training(state, splits)


def test_training_cannot_select_the_training_winner_over_better_validation():
    seed = {"text": "", "train": {"a": 1}, "val": {"b": 0}}
    proposal = {"text": "Try again.", "train": {"a": 0}, "val": {"b": 1}}
    state = {"candidates": [seed, proposal], "steps": [{"replies": 1}], "final": 0}
    with pytest.raises(ValueError, match="selection"):
        check_training(state, {"train": ["a"], "val": ["b"]})

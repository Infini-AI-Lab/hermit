"""Run one isolated subscription session per judgement, or use an explicit chat backend."""
from functools import partial
from ipaddress import IPv6Address, ip_address
import os
from socket import inet_aton
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

from hermit.agent.base import login
from hermit.agent.base.endpoint import cli_model
from hermit.agent.base.interface import LoginFailed, login_failure
from hermit.agent.model.backends import CLI_AGENTS, problems_of, registry, resolve
from hermit.agent.model.direct import Direct
from hermit.agent.model.llm import ChatClient
from hermit.isolate import HOME_SECRETS, SandboxedAgent, cli_sandbox, run_secrets


def _check_proxy(url):
    target = urlsplit(url)
    # urllib decodes the request host before deciding whether to use a proxy.
    if "%" in target.netloc:
        raise ValueError("Use an unencoded host for the judge")
    host = (target.hostname or "").rstrip(".")
    try:
        # Numeric addresses only. inet_aton also recognizes short forms such as 127.1.
        address = ip_address(host if ":" in host else inet_aton(host))
        if isinstance(address, IPv6Address):
            address = address.ipv4_mapped or address
        local = address.is_loopback or address.is_unspecified
    except (OSError, ValueError):
        local = host == "localhost"
    if local and getproxies().get(target.scheme) and not proxy_bypass(target.netloc):
        raise ValueError("Exclude the local judge from the proxy (NO_PROXY) before sending references")


def bind(score, variable, config, pipeline):
    """Resolve once from the normalized run config. Never copy the acting agent's tools, args or environment."""
    override = os.environ.get(variable)
    if override is not None:
        try:
            binding = resolve(override, registry(config.data.get("backends")))
        except ValueError:
            raise ValueError(f"{variable} must name a known <backend>/<model>") from None
        if not binding.model.strip() or not binding.serves("chat"):
            raise ValueError(f"{variable} requires a chat-completions backend and model")
        if pipeline is not None:
            if problems_of(binding, "chat"):
                raise ValueError(f"Check the backend URL and API key for {variable}")
            _check_proxy(binding.base_url)
        return partial(score, model=({"ref": binding.ref}, ChatClient.from_spec(binding.spec())))

    agent = config.data["agent"]
    params = agent["params"]
    cli = login.LOGINS.get(params.get("login"))
    if not cli or cli != CLI_AGENTS.get(agent["name"]) or not params.get("model") or params.get("binding"):
        raise ValueError(f"Use a Codex or Claude subscription or set {variable}=<backend>/<model>")
    keys = ("model", "login", "effort", "plan_dir", "plan_max_wait_s", "plan_rerun", "usage_credits",
            "login_root", "timeout_s")
    spec = {key: params[key] for key in keys if key in params}
    spec.update(cli=cli, web_search=False, strict_reply=True)
    if cli == "codex":
        spec["codex_sandbox"] = "read-only"
        spec["args"] = ["--disable", "shell_tool", "--disable", "unified_exec", "--disable", "multi_agent"]
        if spec.get("login_root"):
            spec["login_root"] = os.path.expanduser(spec["login_root"])
    sandbox = config.data["sandbox"]
    if not sandbox["enabled"] or sandbox["enforce"] != "required":
        raise ValueError("Subscription grading requires the task sandbox with required enforcement")
    if pipeline is None:  # offline data check: no login, sockets or sandbox
        return partial(score, model=(spec, None))
    if not isinstance(pipeline, SandboxedAgent):
        raise ValueError("Subscription grading requires a sandboxed acting agent")
    _check_proxy("http://127.0.0.1")
    if login.problems_of(spec["login"], root=spec.get("login_root")):
        raise LoginFailed(f"Check the {cli} installation and subscription login before grading")

    box, proxy = cli_sandbox(spec, records=pipeline.records, role="math-judge",
                             probe_absent=[*HOME_SECRETS, *run_secrets(config)])
    # The pipeline closes its judges even if initialization or a rollout fails.
    pipeline.others.extend(resource for resource in (box, proxy) if resource is not None)
    model = cli_model(spec, sandbox=box)
    model.max_retries = 0  # the CLI already handles plan holds and retries
    pipeline.others.insert(0, model)
    return partial(score, model=(spec, model))


def ask(model, prompt: str | list[dict]) -> tuple[str, dict]:
    spec, session = model
    try:
        if "ref" in spec:
            result = Direct({"temperature": 0.0, "max_tokens": 8192}, session).run(prompt)
            usage = {"judge_model": spec["ref"], "judge_protocol": "chat"}
        else:
            result = Direct({"request": {"return_response": True}}, session).run(prompt)
            served = result.extra["message"]["_response"]["model"]
            usage = {"judge_model": served, "judge_protocol": spec["cli"], "judge_effort": spec.get("effort")}
    except Exception as exc:
        # Backend errors may echo the private reference or prompt into results.jsonl.
        if "cli" in spec and login_failure(exc) is not None:
            raise LoginFailed("Math judge subscription sign-in failed") from None
        raise RuntimeError(f"Math judge request failed ({type(exc).__name__})") from None
    if result.finish_reason not in (None, "stop") or result.tool_calls or result.extra["message"].get("function_call"):
        raise RuntimeError("Math judge returned an incomplete response")
    usage["judge_tokens"] = sum(u.input_tokens + u.output_tokens for u in result.usage)
    return result.reply, usage

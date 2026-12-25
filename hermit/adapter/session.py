"""Session: a program's use of one adapter from Python.

The third way an adapter reaches an agent, beside `deploy` (a project workspace) and `convert` (a host plugin): the
program that runs the agent loads the adapter itself. A Session gives that program what the two other routes
give a host, in the shapes a model API takes:

    session = Session(adapter_dir)
    system_prompt = base + session.context(query=question, task=task)   # ADAPTER.md, plus the adapter's per-task
                                                             # context when its manifest declares a context_tool
    tools = task_tools + session.tool_specs("openai")        # the adapter's tools beside the task's own
    ...
    if session.has_tool(call["function"]["name"]):           # a tool call from the model
        messages.append(session.respond(call))               # the tool message, errors as text

`call` is synchronous and safe inside a running event loop; `acall` is the coroutine. Every call can be recorded
in an audit log (one JSON line each), the same record `hermit serve` writes. Resources an adapter's tools
may receive through `_resources` are bound at construction: the deployment texts (a host.json), the learning
material, an evidence store, or anything else under `resources`.

With `sandbox=` the program never imports the adapter's code (#11): the tools run in a `hermit serve` inside
that sandbox (`True` for the default: no network, nothing written but the evidence store), reached over MCP. The
deployment texts, learning material and evidence store go with it; other `resources` are Python objects that cannot
cross into the sandbox, and are refused. Close the Session (or use it as a context manager) to stop the server.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
from datetime import datetime, timezone
import contextvars
import json
import os
from pathlib import Path
from typing import Any

from hermit.adapter.loader import Adapter, agent_tools, inside, join_context, load_manifest, subagent_files
from hermit.adapter.resources import EvidenceStore, LearningMaterial


# Set by a sandboxed agent's worker (#11) in its environment, so every process it starts inherits it (a benchmark's
# own runner, a CLI agent's tool server): a Session made there runs the adapter's tools in a sandbox of their own.
# The adapter is the learner's work; its code runs neither in the process that reports the task's result nor with
# that process's access.
ENV_SANDBOX = "HA_ADAPTER_SANDBOX"                    # "1": sandbox by default; "0": this is that sandbox's server
ENV_ENFORCE = "HA_ADAPTER_SANDBOX_ENFORCE"            # the run's sandbox.enforce
ENV_PYTHON = "HA_FRAMEWORK_PYTHON"                    # the framework's interpreter, for a server started elsewhere
# The same, for an acting agent that runs in the run's own process (a Harbor task set's: its commands run in the
# task's container, its loop here): the enforce mode while the call runs, None outside one. Per call (a context
# variable), never this process's environment, which the learner's sessions share.
CONFINED: contextvars.ContextVar = contextvars.ContextVar("hermit_adapter_confined", default=None)


def confined() -> str | None:
    """The enforce mode the adapter's code is confined with here ("required", "best_effort"), or None."""
    if os.environ.get(ENV_SANDBOX) == "1":
        return os.environ.get(ENV_ENFORCE, "required")
    return CONFINED.get()


def host_fault(exc: BaseException) -> str | None:
    """This machine's failure behind `exc` (an adapter's deployment or context that failed), when the strict adapter
    sandbox it ran in does not start here: the runner's staging_failed (infra, run again; never the adapter's scored
    zero), as its message; None when the sandbox starts, or when nothing here is confined."""
    from hermit.sandbox import sandbox_fault
    enforce = confined()
    if enforce and os.environ.get("HA_SEATBELT") == "1" and os.environ.get("HA_ADAPTER_SOCKET"):
        from contextlib import closing
        from hermit.adapter.sibling import Client
        try:
            with closing(Client()) as client:
                fault = client.request("probe")
        except (OSError, RuntimeError) as error:
            fault = f"adapter sandbox probe failed: {error}"
    else:
        fault = sandbox_fault(enforce) if enforce else None
    if fault is None:
        return None
    return f"staging_failed: {fault} (the adapter's: {type(exc).__name__}: {str(exc)[-1500:]})"


def staging_failed(message: str, started: float, log=None):
    """A rollout whose staging failed on this machine before any session (the runner's staging_failed): infra, run
    again, nothing spent."""
    import time
    from hermit.common import RunOutput
    return RunOutput(output=None, log=log, cost_usd=0.0, tokens=0, wall_s=round(time.time() - started, 1),
                     api_speed={"model_calls": 0},
                     extra={"infra": "staging_failed", "infra_final": False, "exception_message": message[-2000:]})


def _adapter_sandbox():
    """Strict, like the learner's: no network but the loopback endpoints the environment names (forwarded), none of
    the environment's keys; the framework's environment (sandbox.hide covered, carried in HA_SANDBOX_HIDE)."""
    from hermit.sandbox import LOCAL_ANY, Sandbox
    loopback = [k for k, v in os.environ.items() if LOCAL_ANY.search(str(v))]
    return Sandbox(role="adapter", network="isolated", env_allow=loopback, enforce=confined() or "required")


class Session:
    def __init__(self, adapter: Path | str, *, resources: dict | None = None, deployment: dict | Path | str | None = None,
                 learning_material: Path | str | None = None, evidence: Path | str | None = None,
                 audit_log: Path | str | None = None, sandbox=None):
        self._remote = None
        self._sandboxed = False
        self.last_context: dict | None = None     # the context tool's whole result from the last context(query=...)
        if sandbox is None and confined():
            sandbox = _adapter_sandbox()
            owned = True
        else:
            owned = sandbox is True
        if sandbox is not None and sandbox is not False:
            from hermit.adapter.remote import SandboxedServer
            from hermit.sandbox import Sandbox
            if resources:
                raise ValueError("a sandboxed Session takes deployment, learning_material and evidence; other "
                                 f"resources ({', '.join(sorted(resources))}) cannot cross into the sandbox")
            self.adapter = None
            self._root = Path(adapter).resolve()
            self._manifest = load_manifest(self._root)
            self._sandbox = Sandbox(role="session") if sandbox is True else sandbox
            self._owns_sandbox = owned
            if isinstance(deployment, (str, Path)):
                deployment = json.loads(Path(deployment).read_text())
            self._init_audit(audit_log)
            self._sandboxed = True
            if self._manifest.get("tools"):                # nothing to serve, nothing to start
                if os.environ.get("HA_SEATBELT") == "1" and os.environ.get("HA_ADAPTER_SOCKET"):
                    from hermit.adapter.sibling import Client
                    if evidence or learning_material:
                        raise ValueError("macOS adapter sessions cannot request additional host paths")
                    self._remote = Client()
                    try:
                        self._remote.request("open", deployment=deployment)
                    except BaseException:
                        self._remote.close()
                        raise
                    return
                self._remote = SandboxedServer(
                    self._sandbox, self._root, deployment=deployment,
                    learning_material=Path(learning_material).resolve() if learning_material is not None else None,
                    evidence=Path(evidence).resolve() if evidence is not None else None)
            return
        bound = dict(resources or {})
        if deployment is not None:
            bound["deployment"] = dict(deployment) if isinstance(deployment, dict) else json.loads(Path(deployment).read_text())
        if learning_material is not None:
            bound["learning_material"] = LearningMaterial(Path(learning_material))
        if evidence is not None:
            bound["evidence"] = EvidenceStore(Path(evidence))
        self.adapter = Adapter(Path(adapter), bound)
        self._init_audit(audit_log)

    def _init_audit(self, audit_log) -> None:
        self.audit_log = Path(audit_log) if audit_log is not None else None
        if self.audit_log is not None and self.audit_log.resolve().is_relative_to(self.root):
            raise ValueError("The audit log must live outside the adapter")

    @property
    def sandboxed(self) -> bool:
        return self._sandboxed

    def close(self) -> None:
        """Stop a sandboxed Session's server (nothing to do otherwise)."""
        if self._remote is not None:
            self._remote.close()
            self._remote = None
        if self._sandboxed and self._owns_sandbox:
            self._sandbox.close()
            self._owns_sandbox = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # --- identity and exports -----------------------------------------------------------------------------------
    @property
    def root(self) -> Path:
        return self.adapter.root if self.adapter is not None else self._root

    @property
    def manifest(self) -> dict:
        return self.adapter.manifest if self.adapter is not None else self._manifest

    @property
    def id(self) -> str:
        return self.manifest["id"]

    @property
    def version(self) -> str:
        return self.manifest["version"]

    @property
    def resources(self) -> dict:
        if self.adapter is None:
            raise AttributeError("a sandboxed Session's resources are bound in its server, not in this process")
        return self.adapter.resources

    def context(self, query: str | None = None, task: dict | None = None) -> str:
        """The adapter's context: ADAPTER.md exactly as written after the last adopted step. With `query` (the
        instance's input text) or `task` (its row), an adapter whose manifest declares a `context_tool` also gets
        that tool's `text` for this task appended (the harness calls it once, before the agent's first model call);
        the tool's whole result is kept in `last_context`. Without a context tool, `query` and `task` change
        nothing. A call without them is the static context alone, as `deploy` renders it."""
        self.last_context = None
        if not os.path.lexists(Path(self.root) / self.manifest["context"]):
            text = ""                                           # a learner may remove ADAPTER.md: no static context
        else:
            text = inside(self.root, self.manifest["context"]).read_text()
        name = self.manifest.get("context_tool")
        if not name or (query is None and task is None):
            return text
        result = self.call(name, {"query": query or "", "task": dict(task or {})})
        self.last_context = result if isinstance(result, dict) else {"result": result}
        return join_context(text, result)

    @property
    def context_tool(self) -> str | None:
        """The name of the declared tool that renders per-task context, if any."""
        return self.manifest.get("context_tool")

    def agents(self) -> list[dict]:
        """The exported subagents: name, description, instructions path, body."""
        if self.adapter is not None:
            return self.adapter.agent_definitions()
        declaration = self.manifest.get("agents")
        if not declaration:
            return []
        if not isinstance(declaration, str):
            raise ValueError("this adapter's subagents come from a Python exporter; a sandboxed Session does not run "
                             "the adapter's code in this process")
        return subagent_files(self.root, declaration)

    def skills(self) -> list[Path]:
        """The exported skill directories (each holds a SKILL.md), sorted by name."""
        directory = self.manifest.get("skills")
        if not directory:
            return []
        root = (self.root / directory).resolve()
        if not root.is_dir():
            return []
        return sorted(p for p in root.iterdir() if (p / "SKILL.md").is_file())

    # --- tools --------------------------------------------------------------------------------------------------
    @property
    def tools(self) -> list[dict]:
        """The tool declarations offered to the agent: name, description, input_schema, output_schema, annotations.
        The manifest's context tool is the harness's and is left out (`declared_tools` has every declaration)."""
        return agent_tools(self.manifest)

    @property
    def declared_tools(self) -> list[dict]:
        """Every tool the manifest declares, the context tool included."""
        return list(self.manifest.get("tools", []))

    @property
    def tool_names(self) -> set[str]:
        return {t["name"] for t in self.tools}

    def has_tool(self, name: str) -> bool:
        return name in self.tool_names

    def _declared(self, name: str) -> bool:
        return any(t["name"] == name for t in self.declared_tools)

    def tool_specs(self, style: str = "openai") -> list[dict]:
        """The tools in a model API's format: "openai" (chat completions `tools`), "anthropic" (Messages `tools`)
        or "declarations" (the manifest entries)."""
        if style == "openai":
            return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                      "parameters": t["input_schema"]}} for t in self.tools]
        if style == "anthropic":
            return [{"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]}
                    for t in self.tools]
        if style == "declarations":
            return [dict(t) for t in self.tools]
        raise ValueError(f"Unknown tool spec style: {style}")

    def as_tools(self) -> list:
        """The adapter's tools (the context tool not among them) as Tools a Base Agent offers; a result reads as
        `text`. The adapter validates the arguments itself."""
        from hermit.agent.base.tool import Tool
        return [Tool(t["name"], t["description"], self._caller(t["name"]),
                     source="adapter", input_schema=t["input_schema"], output_schema={}, validate=False,
                     render=self.text) for t in self.tools]

    def _caller(self, name: str):
        return lambda **arguments: self.call(name, arguments)

    async def acall(self, name: str, arguments: dict | None = None) -> Any:
        """Run one tool; the validated result. Raises on an unknown tool, invalid arguments or a tool error."""
        arguments = arguments if arguments is not None else {}
        record = {"time": datetime.now(timezone.utc).isoformat(), "pid": os.getpid(), "adapter": self.manifest["name"],
                  "version": self.version, "tool": name, "arguments": arguments}
        try:
            if not self._sandboxed:
                result = await self.adapter.call(name, arguments)
            elif not self._declared(name) or self._remote is None:
                raise ValueError(f"Unknown tool: {name}")
            else:
                result = await self._remote.acall(name, arguments)
            record.update(status="ok", result=result)
            return result
        except Exception as exc:
            record.update(status="error", error=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            self._audit(record)

    def call(self, name: str, arguments: dict | None = None) -> Any:
        """`acall` from synchronous code, inside or outside a running event loop."""
        coroutine = self.acall(name, arguments)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coroutine)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, coroutine).result()

    @staticmethod
    def text(result: Any) -> str:
        """A tool result as the text a model reads: a result's own `text` field, else its JSON."""
        if isinstance(result, dict) and isinstance(result.get("text"), str):
            return result["text"]
        return json.dumps(result, ensure_ascii=False)

    def respond(self, tool_call: dict, *, max_chars: int | None = None) -> dict:
        """Answer one chat-completions tool call: the `tool` message to append. Argument parsing, validation and
        tool errors come back as text in the message, never as exceptions, so the loop goes on."""
        function = tool_call.get("function") or {}
        name = function.get("name", "")
        try:
            if not self.has_tool(name):            # the context tool included: it is the harness's, not the agent's
                raise ValueError(f"Unknown tool: {name}")
            raw = function.get("arguments") or "{}"
            arguments = json.loads(raw) if isinstance(raw, str) else dict(raw)
            if not isinstance(arguments, dict):
                raise ValueError("tool arguments must be a JSON object")
            content = self.text(self.call(name, arguments))
        except Exception as exc:
            content = f"Error: {type(exc).__name__}: {exc}"
        if max_chars is not None and len(content) > max_chars:
            content = content[:max_chars]
        return {"role": "tool", "tool_call_id": tool_call.get("id"), "content": content}

    def _audit(self, record: dict) -> None:
        if self.audit_log is None:
            return
        self.audit_log.parent.mkdir(parents=True, exist_ok=True)
        with self.audit_log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

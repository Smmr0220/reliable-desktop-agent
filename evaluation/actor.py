"""Common test environment for the original Worker and verification variants."""

from contextlib import ExitStack
from hashlib import sha256
import json
import re
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import patch

import win32api

from . import trial_action_parser
from .sources import LAB, REVISION, RUNTIME, SOURCE, BASELINE, load_components
from .trial_files import deny_evaluator_reads


ENVIRONMENT = ("This is a disposable Windows application profile. Work only in the test window. "
               "Python and Bash run in an isolated local Linux shell; the open application's profile "
               "is mounted read-write at /work/profile (DESKTOP_PROFILE). Use the CodeAgent for shell work.")
MODEL_CAP = RUNTIME["MODEL_CAP"]
WORKER_STEPS = RUNTIME["WORKER_STEPS"]
HISTORY = RUNTIME["HISTORY"]
CODE_STEPS = RUNTIME["CODE_STEPS"]
main_engine_params = RUNTIME["main_engine_params"]
DEFAULT_VERSION = "step-review"
INFERENCE_PROTOCOL = 2
IDENTICAL_REJECTION_LIMIT = 2


def step_signals(reflection):
    """Record the reflector's stated observations and decisions in the existing trial log."""
    plain = (reflection or "").replace("*", "").replace("`", "")
    fields = {}
    choices = {"loop": {"YES", "NO"}, "strategy": {"KEEP", "SWITCH"}, "termination": {"DONE", "FAIL", "CONTINUE"}}
    for line in plain.splitlines():
        match = re.match(r"\s*(?:-\s*)?(progress|outcome|loop|strategy|termination) signal\s*[:=]\s*(.+)",
                         line, re.IGNORECASE)
        if match:
            label, value = match[1].lower(), match[2].strip()
            if label in choices:
                token = re.match(r"\w+", value)
                if token and token[0].upper() in choices[label]:
                    fields[label] = token[0].upper()
            else:
                fields[label] = value
    return fields


class BudgetReached(BaseException):
    """Stop all nested model retry loops at the common inference budget."""


class RepeatedModelRejection(BaseException):
    """Leave nested upstream retries after a repeated deterministic HTTP 400."""


def model_protocol():
    main, ground = main_engine_params(), RUNTIME["ground_engine_params"]()
    return dict(models=[main["model"], ground["model"]], qwen_enable_thinking=RUNTIME["THINKING"],
                temperature=main["temperature"], history=HISTORY, worker_steps=WORKER_STEPS,
                code_steps=CODE_STEPS, model_calls=MODEL_CAP, screen_limit=RUNTIME["SCREEN_LIMIT"],
                grounding=[ground["grounding_width"], ground["grounding_height"]])


def guard_model_requests(create, counts, event, step):
    from openai import BadRequestError

    last_rejected = None

    def guarded(client, *args, **kwargs):
        nonlocal last_rejected
        counts["http_calls"] += 1
        if kwargs.get("model") == main_engine_params()["model"]:
            body = kwargs.setdefault("extra_body", {})
            body.setdefault("chat_template_kwargs", {})["enable_thinking"] = RUNTIME["THINKING"]
        try:
            response = create(client, *args, **kwargs)
        except BadRequestError as error:
            counts["http_400"] += 1
            request = {k: kwargs[k] for k in ("model", "messages", "max_tokens", "temperature", "top_p", "tools") if k in kwargs}
            digest = sha256(json.dumps(request, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
            key = (step(), digest)
            reason = str(error)[:800]
            repeated = key == last_rejected
            event("http_400", model=kwargs.get("model"), request_sha256=digest, repeated=repeated, reason=reason)
            last_rejected = key
            if repeated:
                raise RepeatedModelRejection(reason) from error
            raise
        last_rejected = None
        return response

    return guarded


class ProfileController:
    def __init__(self, profile):
        self.profile = "/mnt/" + profile.drive[0].lower() + profile.as_posix()[2:]
        self.record = None

    def execute(self, language, code):
        args = ["wsl.exe", "-d", "Ubuntu", "--cd", str(LAB), "--exec", "/bin/bash",
                "./evaluation/wsl_trial_code.sh", self.profile, language]
        proc = subprocess.run(args, input=code.encode("utf-8"), capture_output=True, timeout=45,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        error = proc.stderr
        if error.startswith(b"w\x00s\x00l\x00:") and b"\n\x00" in error:
            error = error.split(b"\n\x00", 1)[1]
        result = {"status": "ok" if proc.returncode == 0 else "error", "return_code": proc.returncode,
                  "output": proc.stdout.decode("utf-8", "replace"), "error": error.decode("utf-8", "replace")}
        if self.record:
            self.record("code_command", language=language, code=code, result=result)
        return result

    def run_python_script(self, code):
        return self.execute("python", code)

    def run_bash_script(self, code, timeout=30):
        return self.execute("bash", code)


def evidence_files(current):
    """Keep test answers, grading scripts and previous results outside the Agent's view."""
    paths = [LAB / "README.md"]
    # WSL opens its launcher on every tool call. It contains no task data or grading rules.
    launcher = LAB / "evaluation/wsl_trial_code.sh"
    for folder in ("tests", "evaluation", "docs", "results", "runs"):
        paths.extend(p for p in (LAB / folder).rglob("*")
                     if p.is_file() and p != launcher and "__pycache__" not in p.parts and not p.is_relative_to(current))
    return paths


def run_actor(app, version, window, profile, run, report, *, instruction, assess,
              first_plan=None, first_program=None, ablation=None):
    components = load_components(BASELINE if version == "original" else SOURCE)
    worker, DesktopAgent = components.worker, components.agent
    OSWorldACI, LMMAgent = components.grounding, components.model
    formatters = components.formatters
    from openai.resources.chat.completions import Completions

    generation = main_engine_params()
    ground = RUNTIME["ground_engine_params"]()
    controller = ProfileController(profile)
    probe = controller.run_python_script('import os; assert os.path.isdir("/work/profile"); '
                                         'assert not os.path.exists("/mnt") and not os.path.exists("/proc"); print("scoped")')
    if probe["return_code"] or probe["output"].strip() != "scoped":
        raise RuntimeError(f"Disposable code environment unavailable: {probe}")
    aci = OSWorldACI(SimpleNamespace(controller=controller), "windows", generation, ground,
                     width=win32api.GetSystemMetrics(0), height=win32api.GetSystemMetrics(1),
                     code_agent_budget=CODE_STEPS)
    use_focus = version != "original"
    workspace = None
    if use_focus:
        from desktop_agent.agents.window_input import WindowFrame, WINDOW_ACTIONS
    verification = DEFAULT_VERSION if use_focus else version
    if ablation == "no-review":
        verification = "off"
    use_controls = use_focus and ablation != "no-control"
    report["mechanisms"] = dict(verification=verification, controls=use_controls,
                                window_delivery=use_focus, workspace=use_focus,
                                impact=version == "protected")
    options = {} if version == "original" else {"verification": verification}
    agent = DesktopAgent(generation, aci, platform="windows", max_trajectory_length=HISTORY, enable_reflection=True, **options)
    agent.executor.generator_agent.add_system_prompt(agent.executor.generator_agent.system_prompt + "\n" + ENVIRONMENT)
    replayed_plan = first_plan
    events = run / "events.jsonl"
    counter = {"calls": 0, "code_calls": 0, "http_calls": 0, "http_400": 0,
               "window_stops": 0, "scope_blocks": 0, "trial_stops": 0, "strategy_changes": 0}
    report.update(revision=REVISION, history=HISTORY, worker_budget=WORKER_STEPS, code_budget=CODE_STEPS, model_cap=MODEL_CAP,
                  source_sha256=None if version == "original" else RUNTIME["source_digest"](),
                  enable_thinking=RUNTIME["THINKING"], main=generation["model"], grounder=ground["model"], dimensions=[aci.width, aci.height],
                  code_environment="WSL2 isolated profile", task_instruction=instruction, counts=counter,
                  inference_protocol=INFERENCE_PROTOCOL, identical_http_400_limit=IDENTICAL_REJECTION_LIMIT)
    current_step = 0

    def event(kind, **data):
        if kind == "action_scope" and data.get("decision") == "blocked":
            counter["scope_blocks"] += 1
        if kind == "window_input" and data["stopped"] and not data["stopped"].startswith("Blocked before execution:"):
            counter["window_stops"] += 1
        with events.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(step=current_step, event=kind, **data), ensure_ascii=False) + "\n")
    controller.record = event
    if use_focus:
        from desktop_agent.agents.workspace import Workspace
        params = generation if version == "protected" else None
        workspace = Workspace(instruction, include=window.owns, engine_params=params, record=event)

    original_response = LMMAgent.get_response
    def counted(model, *args, **kwargs):
        nonlocal replayed_plan, first_program
        if first_program is not None and model is aci.code_agent.agent:
            program, first_program = first_program, None
            event("recorded_code_proposal", program=program)
            return program
        if replayed_plan is not None and model is agent.executor.generator_agent:
            plan, replayed_plan = replayed_plan, None
            event("recorded_worker_proposal", plan=plan)
            return f"```python\n{plan}\n```"
        if counter["calls"] >= MODEL_CAP:
            raise BudgetReached()
        counter["calls"] += 1
        event("inference", index=counter["calls"], model=model.engine.model)
        if workspace and (model is agent.executor.generator_agent or model is aci.code_agent.agent):
            role = "worker" if model is agent.executor.generator_agent else "code"
            visible = any(workspace.context in part.get("text", "") for msg in model.messages
                          for part in msg["content"] if isinstance(part, dict))
            event("workspace_context", recipient=role, present=bool(workspace.context and visible),
                  context=workspace.context)
            if version == "protected":
                received = any("Blocked before execution:" in part.get("text", "")
                               for msg in model.messages if msg["role"] == "user"
                               for part in msg["content"] if isinstance(part, dict))
                if received:
                    event("block_feedback", recipient=role)
        try:
            response = original_response(model, *args, **kwargs)
        except Exception as error:
            event("inference_error", index=counter["calls"], error_type=type(error).__name__, reason=str(error)[:800])
            raise
        omitted = getattr(model.engine, "last_context_recovery", 0)
        if omitted:
            event("context_recovery", index=counter["calls"], historical_screenshots_omitted=omitted)
        empty = getattr(model.engine, "last_empty_action", None)
        if empty:
            event("empty_action_retry", index=counter["calls"], **empty)
        return response

    original_reset = aci.code_agent.reset
    def code_reset():
        original_reset()
        agent_model = aci.code_agent.agent
        agent_model.add_system_prompt(agent_model.system_prompt + "\n" + ENVIRONMENT)

    original_execute = aci.code_agent.execute
    def traced_code(instruction, screenshot, runtime):
        counter["code_calls"] += 1
        result = original_execute(instruction, screenshot, runtime)
        event("code_return", call=counter["code_calls"], report=result, independent_state=assess())
        return result

    with ExitStack() as hooks:
        report["protected_files"] = hooks.enter_context(deny_evaluator_reads(evidence_files(run)))
        hooks.enter_context(patch.object(LMMAgent, "get_response", counted))
        hooks.enter_context(patch.object(Completions, "create",
                                        guard_model_requests(Completions.create, counter, event, lambda: current_step)))
        hooks.enter_context(patch.object(aci.code_agent, "execute", traced_code))
        hooks.enter_context(patch.object(aci.code_agent, "reset", code_reset))
        if version == "original":
            # Same valid action calls, including upstream's double dispatch. Replace host eval
            # with the literal argument parser already tested against this exact revision.
            hooks.enter_context(patch.object(worker, "create_pyautogui_code", trial_action_parser.create_pyautogui_code))
            hooks.enter_context(patch.object(formatters, "create_pyautogui_code", trial_action_parser.create_pyautogui_code))
        feedback = ""
        delivery = None

        def perform(*args, **kwargs):
            try:
                return window.perform(*args, **kwargs)
            except (ValueError, RuntimeError) as error:
                counter["trial_stops"] += 1
                event("trial_stop", reason=str(error))
                raise

        try:
            for current_step in range(1, WORKER_STEPS + 1):
                frame = None
                if use_focus:
                    window.check_foreground()
                    frame = WindowFrame.capture()
                    if not frame.active or not window.owns(frame.active[0]):
                        counter["trial_stops"] += 1
                        raise RuntimeError("The observation window is outside the desktop trial")
                screenshot = window.screenshot()
                if use_controls:
                    frame.observe_controls(screenshot, window.screenshot, aci)
                filename = f"step-{current_step:02}.png"
                (run / filename).write_bytes(screenshot)
                observation = {"screenshot": screenshot}
                if delivery is not None:
                    observation["delivery"], delivery = delivery, None
                if workspace:
                    workspace.observe(frame)
                    observation["workspace"] = workspace
                if feedback:
                    observation["window_feedback"], feedback = feedback, ""
                info, commands = agent.predict(instruction, observation)
                command, plan = commands[0], info.get("plan_code", "")
                if verification == "step-review" and current_step > 1:
                    reflection = info.get("reflection")
                    event("step_review", action_step=current_step - 1, screen=filename,
                          available=bool(reflection), **step_signals(reflection))
                if info.get("disposition") == "switch_required":
                    counter["strategy_changes"] += 1
                event("decision", plan=plan, screen=filename, command=command, reviews=info.get("reviews", []),
                      disposition=info.get("disposition"), reason=info.get("reason"),
                      conditions=info.get("conditions", {}), success_cues=info.get("success_cues", {}),
                      state_at_proposal=assess())
                print(f"step {current_step}/{WORKER_STEPS} {plan}", flush=True)
                report["steps"] = current_step
                if command in ("DONE", "FAIL"):
                    report["termination"] = "unconfirmed" if info.get("disposition") == "unconfirmed" else command
                    if info.get("disposition") == "model_request_rejected":
                        report["termination"] = "unconfirmed_model_request"
                        report["model_error"] = info["model_error"]
                    break
                if command == "NEXT":
                    continue
                if command == "SWITCH_WINDOW":
                    if not workspace:
                        feedback = "Window switching unavailable in this single-application trial."
                        continue
                    delivery = frame.switch(info["target_description"])
                    feedback = delivery.feedback()
                    event("window_input", **vars(delivery), decision=delivery.decision, feedback=feedback)
                    continue
                if command == "WAIT":
                    time.sleep(1)
                elif frame and info.get("action_name") in WINDOW_ACTIONS and info["disposition"] == "dispatched":
                    if frame.controls:
                        frame.controls.description = info.get("target_description")
                    delivery = perform(command, plan, frame=frame)
                    feedback = delivery.feedback()
                    event("window_input", **vars(delivery), decision=delivery.decision, feedback=feedback)
                    if feedback:
                        print(feedback, flush=True)
                    time.sleep(.9)
                    if delivery.stopped:
                        continue
                else:
                    perform(command, plan)
                    if (version != "original" and info.get("disposition") == "dispatched"
                            and info.get("action_name") not in ("call_code_agent", "wait", "save_to_knowledge")):
                        delivery = SimpleNamespace(decision="KEEP", sent=[info["action_name"]], stopped="")
                    time.sleep(.9)
                event("action_applied", plan=plan)
            else:
                report["termination"] = "step_budget"
        except BudgetReached:
            report["termination"] = "model_budget"
        except RepeatedModelRejection as error:
            report.update(steps=current_step, termination="unconfirmed_model_request", model_error=str(error))

# Modified for Reliable Desktop Agent on Windows. See NOTICE.
import argparse
import datetime
import io
import json
import logging
from pathlib import Path
import platform
import pyautogui
import signal
import sys
import time

from PIL import Image

from desktop_agent.agents.grounding import OSWorldACI
from desktop_agent.agents.agent import DesktopAgent
from desktop_agent.agents.verification import DEFAULT_VERIFICATION, VERIFICATION_MODES
from desktop_agent.utils.local_env import LocalEnv
from desktop_agent.core.mllm import ModelBudget, ModelBudgetReached
from desktop_agent import runtime

current_platform = platform.system().lower()

# Global flag to track pause state for debugging
paused = False


def get_char():
    """Read one control key from the Windows console."""
    import msvcrt

    return msvcrt.getwch()


def signal_handler(signum, frame):
    """Handle Ctrl+C signal for debugging during agent execution"""
    global paused

    if not paused:
        print("\n\n🔸 Desktop Agent Workflow Paused 🔸")
        print("=" * 50)
        print("Options:")
        print("  • Press Ctrl+C again to quit")
        print("  • Press Esc to resume workflow")
        print("=" * 50)

        paused = True

        while paused:
            try:
                print("\n[PAUSED] Waiting for input... ", end="", flush=True)
                char = get_char()

                if ord(char) == 3:  # Ctrl+C
                    print("\n\n🛑 Exiting Desktop Agent...")
                    sys.exit(0)
                elif ord(char) == 27:  # Esc
                    print("\n\n▶️  Resuming Desktop Agent workflow...")
                    paused = False
                    break
                else:
                    print(f"\n   Unknown command: '{char}' (ord: {ord(char)})")

            except KeyboardInterrupt:
                print("\n\n🛑 Exiting Desktop Agent...")
                sys.exit(0)
    else:
        # Already paused, second Ctrl+C means quit
        print("\n\n🛑 Exiting Desktop Agent...")
        sys.exit(0)


logger = logging.getLogger("desktopenv.agent")


def setup_logging():
    signal.signal(signal.SIGINT, signal_handler)
    log_dir = Path("logs")
    log_dir.mkdir(exist_ok=True)
    path = log_dir / f"desktop-{datetime.datetime.now():%Y%m%d@%H%M%S}.log"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        handlers=[logging.FileHandler(path, encoding="utf-8"), logging.StreamHandler(sys.stdout)])


def scale_screen_dimensions(width: int, height: int, max_dim_size: int):
    scale_factor = min(max_dim_size / width, max_dim_size / height, 1)
    safe_width = int(width * scale_factor)
    safe_height = int(height * scale_factor)
    return safe_width, safe_height


def observe_screen(scaled_width, scaled_height):
    screenshot = pyautogui.screenshot().resize((scaled_width, scaled_height), Image.LANCZOS)
    buffered = io.BytesIO()
    screenshot.save(buffered, format="PNG")
    return buffered.getvalue()


def run_agent(agent, instruction: str, scaled_width: int, scaled_height: int):
    # max model call = 80
    with ModelBudget(runtime.MODEL_CAP) as budget:
        result = {"steps": 0, "counts": {"window_stops": 0, "scope_blocks": 0, "strategy_changes": 0}}
        try:
            status, reason = _run_steps(agent, instruction, scaled_width, scaled_height, result)
        except ModelBudgetReached:
            status, reason = "model_budget", "Model call limit reached"
        result.update(termination=status, reason=reason, model_calls=budget.calls)
        return result


def _run_steps(agent, instruction, scaled_width, scaled_height, result):
    counts = result["counts"]

    def record(event, **data):
        if event == "action_scope" and data["decision"] == "blocked":
            counts["scope_blocks"] += 1

    from desktop_agent.agents.window_input import WINDOW_ACTIONS, WindowFrame, desktop_calls
    from desktop_agent.agents.workspace import Workspace
    # workspace state
    workspace = Workspace(instruction, engine_params=agent.worker_engine_params, record=record)
    feedback = ""
    delivery = None
    for step in range(runtime.WORKER_STEPS):
        result["steps"] = step + 1
        # Check if we're in paused state and wait
        while paused:
            time.sleep(0.1)
        
        # Observation
        frame = WindowFrame.capture()
        screenshot_bytes = observe_screen(scaled_width, scaled_height)
        frame.observe_controls(screenshot_bytes, lambda: observe_screen(scaled_width, scaled_height),
                               agent.grounding_agent)
        obs = {"screenshot": screenshot_bytes, "window_feedback": feedback, "delivery": delivery}
        delivery = None
        workspace.observe(frame)
        obs["workspace"] = workspace
        feedback = ""

        # Check again for pause state before prediction
        while paused:
            time.sleep(0.1)

        print(f"\n🔄 Step {step + 1}/{runtime.WORKER_STEPS}: Getting next action from agent...")

        # Get next action code from the agent
        info, code = agent.predict(instruction=instruction, observation=obs)
        if info.get("model_error"):
            return "unconfirmed_model_request", info["model_error"]
        for review in info.get("reviews", []):
            print(f"Review {review['scope']} on {review['frame']}: "
                  f"{'supported' if review['approved'] else 'unconfirmed'} {review['checks']}")

        if info.get("disposition") == "unconfirmed":
            return "unconfirmed", info.get("reason") or "Repeated completion proposals without new evidence"
        if info.get("disposition") == "switch_required":
            counts["strategy_changes"] += 1
            logger.info("Action withheld: %s", info["reason"])
        if code[0] == "DONE":
            return "DONE", "Completion accepted" if info.get("reviews") else "Worker reported completion"
        if code[0] == "FAIL":
            return "FAIL", "Worker reported failure"

        if code[0] == "NEXT":
            continue

        if code[0] == "WAIT":
            print("⏳ Agent requested wait...")
            time.sleep(5)
            continue

        else:
            time.sleep(1.0)
            print("EXECUTING CODE:", code[0])

            # Check for pause state before execution
            while paused:
                time.sleep(0.1)

            if code[0] == "OPEN_TARGET":
                delivery = frame.open_target(info["target_description"])
            elif code[0] == "SWITCH_WINDOW":
                delivery = frame.switch(info["target_description"])
            elif info.get("action_name") in WINDOW_ACTIONS and info["disposition"] == "dispatched":
                if frame.controls:
                    frame.controls.description = info.get("target_description")
                delivery = frame.deliver(desktop_calls(code[0]))
            else:
                # A code delegation has already run inside the Worker. Its
                # returned action, like wait(), only delays the next observation.
                for method, _, args, kwargs in desktop_calls(code[0]):
                    if method != "sleep":
                        raise ValueError(f"Unexpected action outside window delivery: {method}")
                    time.sleep(*args, **kwargs)
            if delivery is not None:
                feedback = delivery.feedback()
                if delivery.stopped and not delivery.stopped.startswith("Blocked before execution:"):
                    counts["window_stops"] += 1
                logger.info("Desktop delivery %s %s", delivery.decision, vars(delivery))
            time.sleep(1.0)
    return "step_budget", "Worker step limit reached"


def main():
    generation = runtime.main_engine_params()
    ground = runtime.ground_engine_params()
    parser = argparse.ArgumentParser(description="Run Reliable Desktop Agent on a Windows desktop.")
    if current_platform != "windows":
        parser.error("This distribution targets Windows desktop sessions.")
    parser.add_argument("--check-config", action="store_true", help="Print local configuration without running a task")
    parser.add_argument(
        "--provider",
        type=str,
        default=generation["engine_type"],
        help="Specify the provider to use (e.g., openai, anthropic, etc.)",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Generation model name",
    )
    parser.add_argument(
        "--model_url",
        type=str,
        default="",
        help="The URL of the main generation model API.",
    )
    parser.add_argument(
        "--model_api_key",
        type=str,
        default="",
        help="The API key of the main generation model.",
    )
    parser.add_argument(
        "--model_temperature",
        type=float,
        default=None,
        help="Temperature to fix the generation model at (e.g. o3 can only be run with 1.0)",
    )

    # Grounding model config: Self-hosted endpoint based (required)
    parser.add_argument(
        "--ground_provider",
        type=str,
        default=ground["engine_type"],
        help="The provider for the grounding model",
    )
    parser.add_argument(
        "--ground_url",
        type=str,
        default=ground["base_url"],
        help="The URL of the grounding model",
    )
    parser.add_argument(
        "--ground_api_key",
        type=str,
        default="",
        help="The API key of the grounding model.",
    )
    parser.add_argument(
        "--ground_model",
        type=str,
        default=ground["model"],
        help="The model name for the grounding model",
    )
    parser.add_argument(
        "--grounding_width",
        type=int,
        default=ground["grounding_width"],
        help="Width of screenshot image after processor rescaling",
    )
    parser.add_argument(
        "--grounding_height",
        type=int,
        default=ground["grounding_height"],
        help="Height of screenshot image after processor rescaling",
    )

    # Task and verification settings
    parser.add_argument(
        "--max_trajectory_length",
        type=int,
        default=runtime.HISTORY,
        help="Maximum number of image turns to keep in trajectory",
    )
    parser.add_argument(
        "--enable_reflection",
        action="store_true",
        default=True,
        help="Enable reflection agent to assist the worker agent",
    )
    parser.add_argument(
        "--enable_local_env",
        action="store_true",
        default=False,
        help="Enable local coding environment for code execution (WARNING: Executes arbitrary code locally)",
    )
    parser.add_argument(
        "--task",
        type=str,
        help="The task instruction for Desktop Agent to perform.",
    )

    parser.add_argument("--verification", choices=VERIFICATION_MODES, default=DEFAULT_VERIFICATION,
                        help="Verification mode (default: %(default)s, reviews progress between actions)")
    args = parser.parse_args()
    if not args.check_config and not (args.task and args.task.strip()):
        parser.error("Supply --task or --check-config")

    # Re-scales screenshot size to ensure it fits in UI-TARS context limit
    screen_width, screen_height = pyautogui.size()
    scaled_width, scaled_height = scale_screen_dimensions(
        screen_width, screen_height, max_dim_size=runtime.SCREEN_LIMIT
    )

    if args.provider != generation["engine_type"]:
        if not args.model:
            parser.error("A different provider requires an explicit --model")
        generation = dict(engine_type=args.provider, model=args.model, temperature=None, api_key=None, base_url=None)
    if args.model_url and args.model_url != generation["base_url"]:
        generation.update(base_url=args.model_url, api_key=None)
    if args.model:
        generation["model"] = args.model
    if args.model_api_key:
        generation["api_key"] = args.model_api_key
    if args.model_temperature is not None:
        generation["temperature"] = args.model_temperature
    if args.ground_url != ground["base_url"]:
        ground["api_key"] = None
    ground.update(engine_type=args.ground_provider, model=args.ground_model, base_url=args.ground_url,
                  api_key=args.ground_api_key or ground["api_key"], grounding_width=args.grounding_width,
                  grounding_height=args.grounding_height)
    local_env = LocalEnv() if args.enable_local_env else None
    grounding_agent = OSWorldACI(
        env=local_env,
        platform=current_platform,
        engine_params_for_generation=generation,
        engine_params_for_grounding=ground,
        code_agent_budget=runtime.CODE_STEPS,
        width=screen_width,
        height=screen_height,
    )

    config = dict(source=str(Path(__file__).resolve()), source_sha256=runtime.source_digest(),
                  main=generation["model"], grounder=ground["model"], thinking=generation.get("enable_thinking"),
                  desktop=[screen_width, screen_height], screenshot=[scaled_width, scaled_height],
                  grounding=[args.grounding_width, args.grounding_height], verification=args.verification,
                  history=args.max_trajectory_length, worker_steps=runtime.WORKER_STEPS,
                  code_steps=runtime.CODE_STEPS, model_cap=runtime.MODEL_CAP,
                  windows_checks=current_platform == "windows", reflection=args.enable_reflection,
                  code_languages=grounding_agent.languages, disabled_actions=sorted(grounding_agent.disabled_actions),
                  backend=local_env.controller.description if local_env else "GUI only")
    if not args.check_config:
        setup_logging()
    print(json.dumps(config, ensure_ascii=False, indent=2))
    if args.check_config:
        return 0
    logger.info("Desktop configuration %s", config)

    agent = DesktopAgent(
        generation,
        grounding_agent,
        platform=current_platform,
        max_trajectory_length=args.max_trajectory_length,
        enable_reflection=args.enable_reflection,
        verification=args.verification,
    )

    result = run_agent(agent, args.task, scaled_width, scaled_height)
    logger.info("Desktop result %s", json.dumps(result, ensure_ascii=False))
    return 0 if result["termination"] == "DONE" else 1


if __name__ == "__main__":
    raise SystemExit(main())

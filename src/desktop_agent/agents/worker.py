# Modified for Reliable Desktop Agent on Windows. See NOTICE.
from functools import partial
import logging
import re
from hashlib import sha256
import textwrap
from typing import Dict, List, Tuple

from desktop_agent.agents.code_agent import extract_code_block, format_result
from desktop_agent.agents.verification import DEFAULT_VERIFICATION, VERIFICATION_MODES, Verification
from desktop_agent.agents.grounding import ACI
from desktop_agent.core.engine import ModelRequestRejected
from desktop_agent.core.module import BaseModule
from desktop_agent.memory.procedural_memory import PROCEDURAL_MEMORY
from desktop_agent.utils.common_utils import (
    call_llm_safe,
    call_llm_formatted,
    parse_code_from_string,
    split_thinking_response,
    parse_agent_action,
)
from desktop_agent.utils.formatters import CODE_VALID_FORMATTER

logger = logging.getLogger("desktopenv.agent")


class Worker(BaseModule):
    def __init__(
        self,
        worker_engine_params: Dict,
        grounding_agent: ACI,
        platform: str = "ubuntu",
        max_trajectory_length: int = 8,
        enable_reflection: bool = True,
        verification: str = DEFAULT_VERIFICATION,
    ):
        """
        Worker receives the main task and generates actions, without the need of hierarchical planning
        Args:
            worker_engine_params: Dict
                Parameters for the worker agent
            grounding_agent: Agent
                The grounding agent to use
            platform: str
                OS platform the agent runs on (darwin, linux, windows)
            max_trajectory_length: int
                The amount of images turns to keep
            enable_reflection: bool
                Whether to enable reflection
        """
        super().__init__(worker_engine_params, platform)

        self.temperature = worker_engine_params.get("temperature", 0.0)
        self.use_thinking = worker_engine_params.get("model", "") in [
            "claude-opus-4-20250514",
            "claude-sonnet-4-20250514",
            "claude-3-7-sonnet-20250219",
            "claude-sonnet-4-5-20250929",
            "claude-opus-4-5-20251101",
        ]
        self.grounding_agent = grounding_agent
        self.max_trajectory_length = max_trajectory_length
        self.enable_reflection = enable_reflection
        if verification not in VERIFICATION_MODES:
            raise ValueError(f"Unknown verification mode {verification}")
        self.verification_mode = verification

        self.reset()

    def reset(self):
        self.verifier = (None if self.verification_mode == "off"
                         else Verification(self.engine_params, self.platform))
        self.grounding_agent.last_code_agent_result = None
        skipped_actions = self.grounding_agent.disabled_actions
        languages = self.grounding_agent.languages

        middle_review = self.verification_mode == DEFAULT_VERIFICATION
        sys_prompt = PROCEDURAL_MEMORY.construct_simple_worker_procedural_memory(
            type(self.grounding_agent), skipped_actions=skipped_actions, languages=languages,
            verification=self.verifier is not None, middle_review=middle_review,
        ).replace("CURRENT_OS", self.platform)

        reflection_prompt = (PROCEDURAL_MEMORY.STEP_REFLECTION if middle_review
                             else PROCEDURAL_MEMORY.REFLECTION_ON_TRAJECTORY)
        self.generator_agent = self._create_agent(sys_prompt)
        self.reflection_agent = self._create_agent(reflection_prompt)

        self.turn_count = 0
        self.worker_history = []
        self.last_gui_attempt = None
        self.switch_rejections = 0
        self.switch_feedback = ""

    def flush_messages(self):
        """Flush messages based on the model's context limits.

        This method ensures that the agent's message history does not exceed the maximum trajectory length.

        Side Effects:
            - Modifies the messages of generator, reflection, and bon_judge agents to fit within the context limits.
        """
        engine_type = self.engine_params.get("engine_type", "")

        # Flush strategy for long-context models: keep all text, only keep latest images
        if engine_type in ["anthropic", "openai", "gemini"]:
            max_images = self.max_trajectory_length
            for agent in [self.generator_agent, self.reflection_agent]:
                if agent is None:
                    continue
                # keep latest k images
                img_count = 0
                for i in range(len(agent.messages) - 1, -1, -1):
                    for j in range(len(agent.messages[i]["content"])):
                        if "image" in agent.messages[i]["content"][j].get("type", ""):
                            img_count += 1
                            if img_count > max_images:
                                del agent.messages[i]["content"][j]

        # Flush strategy for non-long-context models: drop full turns
        else:
            # generator msgs are alternating [user, assistant], so 2 per round
            if len(self.generator_agent.messages) > 2 * self.max_trajectory_length + 1:
                self.generator_agent.messages.pop(1)
                self.generator_agent.messages.pop(1)
            # reflector msgs are all [(user text, user image)], so 1 per round
            if len(self.reflection_agent.messages) > self.max_trajectory_length + 1:
                self.reflection_agent.messages.pop(1)

    def _generate_reflection(self, instruction: str, obs: Dict) -> Tuple[str, str]:
        """
        Generate a reflection based on the current observation and instruction.

        Args:
            instruction (str): The task instruction.
            obs (Dict): The current observation containing the screenshot.

        Returns:
            Optional[str, str]: The generated reflection text and thoughts, if any (turn_count > 0).

        Side Effects:
            - Updates reflection agent's history
            - Generates reflection response with API call
        """
        reflection = None
        reflection_thoughts = None
        if self.enable_reflection:
            # Load the initial message
            if self.turn_count == 0:
                text_content = textwrap.dedent(f"""
                    Task Description: {instruction}
                    Current Trajectory below:
                    """)
                updated_sys_prompt = (
                    self.reflection_agent.system_prompt + "\n" + text_content
                )
                self.reflection_agent.add_system_prompt(updated_sys_prompt)
                self.reflection_agent.add_message(
                    text_content="The initial screen is provided. No action has been taken yet.",
                    image_content=obs["screenshot"],
                    role="user",
                )
            # Load the latest action
            else:
                reflection_input = self.worker_history[-1]
                if self.verifier and self.verifier.pending_feedback:
                    reflection_input += ("\nTask conditions: " + str(self.verifier.conditions)
                                         + "\nCompletion review: " + self.verifier.pending_feedback
                                         + "\nThis was a rejected proposal. Use CONTINUE and explain the gap.")
                report = self.grounding_agent.last_code_agent_result
                if self.verification_mode == DEFAULT_VERIFICATION and report is not None:
                    reflection_input += (
                        f"\nCodeAgent self-report: {report.get('completion_reason', 'UNKNOWN')}, "
                        f"steps {report.get('steps_executed', 0)}/{report.get('budget', 0)}."
                        f"\nSummary: {(report.get('summary') or '')[:700]}"
                    )
                    # Use the same controller evidence the Worker receives, with bounded text.
                    for step in reversed(report.get("execution_history", [])):
                        if "result" in step:
                            reflection_input += "\nLast executed command and result:\n" + step["action"][:600] + "\n"
                            reflection_input += format_result(step["result"], step["step"] - 1, for_handoff=True)
                            break
                    if report.get("error"):
                        reflection_input += f"\nExecution error: {str(report['error'])[:600]}"
                self.reflection_agent.add_message(
                    text_content=reflection_input,
                    image_content=obs["screenshot"],
                    role="user",
                )
                try:
                    full_reflection = call_llm_safe(
                        self.reflection_agent, temperature=self.temperature, use_thinking=self.use_thinking
                    )
                except ModelRequestRejected as error:
                    logger.warning("Optional reflection unavailable: %s", error)
                    return None, None
                reflection, reflection_thoughts = split_thinking_response(
                    full_reflection
                )
                logger.info("REFLECTION THOUGHTS: %s", reflection_thoughts)
                logger.info("REFLECTION: %s", reflection)
        return reflection, reflection_thoughts

    def repeated_action(self, name, arguments, obs, reflection):
        """Only interrupt an unchanged GUI plan after an explicit strategy change."""
        if self.verification_mode != DEFAULT_VERIFICATION:
            return False
        if name not in ("click", "hotkey", "hold_and_press", "switch_applications", "scroll"):
            self.last_gui_attempt = None
            self.switch_rejections = 0
            return False
        arguments.apply_defaults()
        workspace = obs.get("workspace")
        signature = (name, arguments.arguments, sha256(obs["screenshot"]).digest(),
                     getattr(workspace, "active", None), getattr(workspace, "context", ""))
        signals = (reflection or "").replace("*", "").replace("`", "")
        switch = re.search(r"(?im)^\s*-?\s*strategy signal\s*[:=]\s*SWITCH\b", signals)
        delivery = obs.get("delivery")
        cancelled = delivery and delivery.stopped and not delivery.sent
        if (signature == self.last_gui_attempt and (switch or self.switch_rejections)
                and (not obs.get("window_feedback") or cancelled)):
            self.switch_rejections += 1
            return True
        self.switch_rejections = 0
        self.last_gui_attempt = signature
        return False

    def generate_next_action(self, instruction: str, obs: Dict) -> Tuple[Dict, List]:
        """
        Predict the next action(s) based on the current observation.
        """

        self.grounding_agent.assign_screenshot(obs)
        self.grounding_agent.set_task_instruction(instruction)
        reviews = []
        frame_id = None

        generator_message = (
            ""
            if self.turn_count > 0
            else "The initial screen is provided. No action has been taken yet."
        )
        window_feedback = obs.get("window_feedback") or self.switch_feedback
        self.switch_feedback = ""
        if window_feedback and self.turn_count:
            outcome = "\nActual desktop execution: " + window_feedback
            generator_message += outcome
            self.worker_history[-1] += outcome
            if self.verifier and self.verifier.trajectory:
                self.verifier.trajectory[-1] += outcome

        # Load the task into the system prompt
        if self.turn_count == 0:
            prompt_with_instructions = self.generator_agent.system_prompt.replace(
                "TASK_DESCRIPTION", instruction
            )
            self.generator_agent.add_system_prompt(prompt_with_instructions)

        if self.verifier:
            result = self.grounding_agent.last_code_agent_result
            frame_id = self.verifier.observe(self.turn_count + 1, obs["screenshot"], result,
                                             obs.get("workspace"), obs.get("delivery"))
            if self.turn_count == 0:
                self.verifier.propose_criteria(instruction, obs["screenshot"])
            generator_message += "\nTask completion conditions (any equivalent evidence is valid):"
            for cid, condition in self.verifier.conditions.items():
                generator_message += f"\n{cid}. {condition}"

        # Get the per-step reflection
        reflection, reflection_thoughts = self._generate_reflection(instruction, obs)
        if reflection:
            if self.verification_mode == DEFAULT_VERIFICATION:
                generator_message += f"\nStep reflection (apply the strategy and termination signals):\n{reflection}\n"
            else:
                generator_message += f"\nREFLECTION: You may use this reflection on the previous action and overall trajectory:\n{reflection}\n"

        # Get the grounding agent's knowledge base buffer
        generator_message += (
            f"\nCurrent Text Buffer = [{','.join(self.grounding_agent.notes)}]\n"
        )

        # Add code agent result from previous step if available (from full task or subtask execution)
        if (
            hasattr(self.grounding_agent, "last_code_agent_result")
            and self.grounding_agent.last_code_agent_result is not None
        ):
            code_result = self.grounding_agent.last_code_agent_result
            section_start = len(generator_message)
            generator_message += "\nCODE AGENT RESULT:\n"
            generator_message += (
                f"Task/Subtask Instruction: {code_result['task_instruction']}\n"
            )
            generator_message += f"Steps Completed: {code_result['steps_executed']}\n"
            generator_message += f"Max Steps: {code_result['budget']}\n"
            generator_message += (
                f"Completion Reason (CodeAgent report): {code_result['completion_reason']}\n"
            )
            generator_message += f"Summary: {code_result['summary']}\n"
            if code_result["execution_history"]:
                generator_message += "Execution History:\n"
                for i, step in enumerate(code_result["execution_history"]):
                    action = step["action"]
                    lang, source = extract_code_block(action)
                    snippet = f"```{lang}\n{source}\n```" if source else action
                    generator_message += f"Step {i+1}: \n{snippet}\n"
                    if "result" in step:
                        generator_message += format_result(step["result"], i, for_handoff=True)
            generator_message += "\n"

            logger.info("Worker step %d tool results: %s", self.turn_count + 1,
                        generator_message[section_start:section_start + 4000])

            # Reset the code agent result after adding it to context
            self.grounding_agent.last_code_agent_result = None

        # Finalize the generator message
        if obs.get("workspace") is not None:
            generator_message += obs["workspace"].context
        if self.verifier and self.verifier.pending_feedback:
            generator_message += "\nCompletion review (takes priority over reflection): " + self.verifier.pending_feedback
            self.verifier.pending_feedback = ""
        elif self.verifier:
            generator_message += (
                "\nBefore choosing another action, compare the observed results with the user's requested state. "
                "If the available evidence establishes each condition on the correct target, propose agent.done() "
                "now for independent review. One conclusive observation per condition suffices. "
                "Inspect another view only for an outstanding fact. Change the target only for an actual discrepancy."
            )
        self.generator_agent.add_message(
            generator_message, image_content=obs["screenshot"], role="user"
        )

        # Generate the plan and next action
        format_checkers = [
            partial(CODE_VALID_FORMATTER, self.grounding_agent, obs),
        ]
        action_options = ({"retry_empty_action": True}
                          if self.verifier and self.engine_params.get("engine_type") == "qwen" else {})
        plan = call_llm_formatted(
            self.generator_agent,
            format_checkers,
            temperature=self.temperature,
            use_thinking=self.use_thinking,
            **action_options,
        )
        self.generator_agent.add_message(plan, role="assistant")
        logger.info("PLAN:\n %s", plan)

        # The format check has no side effects. Dispatch the selected action here.
        plan_code = parse_code_from_string(plan)
        disposition = "dispatched"
        reason = ""
        name = None
        target_description = None
        try:
            action, args = parse_agent_action(self.grounding_agent, plan_code)
            name = action.__name__
            target_description = args.arguments.get("element_description")
            if name in ("open", "switch_applications"):
                target_description = args.arguments.get("app_code", args.arguments.get("app_or_filename"))
            if self.repeated_action(name, args, obs, reflection):
                reason = ("Not sent: identical action on the same unchanged screen after SWITCH. "
                          "Use a different method, or propose completion if already established.")
                self.switch_feedback = reason
                disposition = "unconfirmed" if self.switch_rejections >= 3 else "switch_required"
            elif name == "done" and self.verifier:
                review = self.verifier.review_completion(instruction, frame_id)
                reviews.append(review)
                if not review["approved"]:
                    disposition = "unconfirmed" if self.verifier.reject(review) else "rejected"
            if disposition != "dispatched":
                exec_code = "FAIL" if disposition == "unconfirmed" else "NEXT"
            else:
                exec_code = action(*args.args, **args.kwargs)
                if self.verifier:
                    self.verifier.dispatched(name, plan_code)
        except Exception as e:
            self.last_gui_attempt = None
            disposition = "dispatch_error"
            if name == "call_code_agent":
                self.grounding_agent.last_code_agent_result = {
                    "task_instruction": args.arguments.get("task") or instruction,
                    "completion_reason": "EXECUTION_ERROR", "budget": self.grounding_agent.code_agent.budget,
                    "steps_executed": 0, "summary": "The call raised an exception. Its effects are unconfirmed.",
                    "execution_history": [{"step": 1, "action": plan_code, "result": {
                        "status": "error", "return_code": None, "error": f"{type(e).__name__}: {e}"}}],
                }
            logger.error(
                f"Could not evaluate the following plan code:\n{plan_code}\nError: {e}"
            )
            exec_code = self.grounding_agent.wait(
                1.333
            )  # Skip a turn if the code cannot be evaluated
        self.worker_history.append(plan if disposition == "dispatched" else f"{disposition}: {plan}")

        executor_info = {
            "plan": plan,
            "plan_code": plan_code,
            "action_name": name,
            "target_description": target_description,
            "disposition": disposition,
            "reason": reason,
            "reviews": reviews,
            "conditions": self.verifier.conditions.copy() if self.verifier else {},
            "success_cues": self.verifier.signals.copy() if self.verifier else {},
            "exec_code": exec_code,
            "reflection": reflection,
            "reflection_thoughts": reflection_thoughts,
            "code_agent_output": (
                self.grounding_agent.last_code_agent_result
                if hasattr(self.grounding_agent, "last_code_agent_result")
                and self.grounding_agent.last_code_agent_result is not None
                else None
            ),
        }
        self.turn_count += 1
        self.flush_messages()
        return executor_info, [exec_code]

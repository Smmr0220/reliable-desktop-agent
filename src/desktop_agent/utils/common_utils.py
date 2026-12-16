# Modified for Reliable Desktop Agent on Windows. See NOTICE.
import ast
import inspect
import re
import time

from typing import Any, Tuple, Union, get_args, get_origin

from desktop_agent.memory.procedural_memory import PROCEDURAL_MEMORY
from desktop_agent.core.engine import ModelRequestRejected

import logging

logger = logging.getLogger("desktopenv.agent")


def _matches_action_argument(value, annotation):
    if annotation in (Any, inspect.Parameter.empty):
        return True
    origin = get_origin(annotation)
    types = get_args(annotation)
    if origin is Union:
        return any(_matches_action_argument(value, option) for option in types)
    if annotation is float:
        return type(value) in (int, float)
    if type(value) is not (origin or annotation):
        return False
    if origin is list and types:
        return all(_matches_action_argument(item, types[0]) for item in value)
    if origin is dict and types:
        key_type, value_type = types
        return all(
            _matches_action_argument(key, key_type)
            and _matches_action_argument(item, value_type)
            for key, item in value.items()
        )
    return True


def parse_agent_action(agent, code: str):
    """Bind one declared agent action with literal arguments, without running it."""
    call = ast.parse(code.strip(), mode="eval").body
    if not (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and isinstance(call.func.value, ast.Name)
        and call.func.value.id == "agent"
    ):
        raise ValueError("Expected a single call to agent.<action>(...).")

    name = call.func.attr
    if name in getattr(agent, "disabled_actions", ()):
        raise ValueError(f"Unavailable agent action: {name}")
    member = inspect.getattr_static(agent, name, None)
    if not callable(member) or getattr(member, "is_agent_action", False) is not True:
        raise ValueError(f"Unknown agent action: {name}")
    action = getattr(agent, name)

    args = [ast.literal_eval(argument) for argument in call.args]
    kwargs = {}
    for keyword in call.keywords:
        if keyword.arg is None or keyword.arg in kwargs:
            raise ValueError("Expected explicit, unique keyword arguments.")
        kwargs[keyword.arg] = ast.literal_eval(keyword.value)

    bound = inspect.signature(action).bind(*args, **kwargs)
    for parameter_name, value in bound.arguments.items():
        parameter = bound.signature.parameters[parameter_name]
        if value is None and parameter.default is None:
            continue
        if not _matches_action_argument(value, parameter.annotation):
            raise TypeError(f"Invalid value type for action argument: {parameter_name}")
    return action, bound


def call_llm_safe(
    agent, temperature: float = 0.0, use_thinking: bool = False, **kwargs
) -> str:
    # Retry if fails
    max_retries = 3  # Set the maximum number of retries
    attempt = 0
    response = ""
    while attempt < max_retries:
        try:
            response = agent.get_response(
                temperature=temperature, use_thinking=use_thinking, **kwargs
            )
            assert response is not None, "Response from agent should not be None"
            print("Response success!")
            break  # If successful, break out of the loop
        except ModelRequestRejected:
            raise
        except Exception as e:
            attempt += 1
            print(f"Attempt {attempt} failed: {e}")
            if attempt == max_retries:
                print("Max retries reached. Handling failure.")
        time.sleep(1.0)
    return response if response is not None else ""


def call_llm_formatted(generator, format_checkers, **kwargs):
    """
    Calls the generator agent's LLM and ensures correct formatting.

    Args:
        generator (ACI): The generator agent to call.
        obs (Dict): The current observation containing the screenshot.
        format_checkers (Callable): Functions that take the response and return a tuple of (success, feedback).
        **kwargs: Additional keyword arguments for the LLM call.

    Returns:
        response (str): The formatted response from the generator agent.
    """
    max_retries = 3  # Set the maximum number of retries
    attempt = 0
    response = ""
    if kwargs.get("messages") is None:
        messages = (
            generator.messages.copy()
        )  # Copy messages to avoid modifying the original
    else:
        messages = kwargs["messages"]
        del kwargs["messages"]  # Remove messages from kwargs to avoid passing it twice
    while attempt < max_retries:
        response = call_llm_safe(generator, messages=messages, **kwargs)

        # Prepare feedback messages for incorrect formatting
        feedback_msgs = []
        for format_checker in format_checkers:
            success, feedback = format_checker(response)
            if not success:
                feedback_msgs.append(feedback)
        if not feedback_msgs:
            # logger.info(f"Response formatted correctly on attempt {attempt} for {generator.engine.model}")
            break
        logger.error(
            f"Response formatting error on attempt {attempt} for {generator.engine.model}. Response: {response} {', '.join(feedback_msgs)}"
        )
        messages.append(
            {
                "role": "assistant",
                "content": [{"type": "text", "text": response}],
            }
        )
        logger.info(f"Bad response: {response}")
        delimiter = "\n- "
        formatting_feedback = f"- {delimiter.join(feedback_msgs)}"
        messages.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": PROCEDURAL_MEMORY.FORMATTING_FEEDBACK_PROMPT.replace(
                            "FORMATTING_FEEDBACK", formatting_feedback
                        ),
                    }
                ],
            }
        )
        logger.info("Feedback:\n%s", formatting_feedback)

        attempt += 1
        if attempt == max_retries:
            logger.error(
                "Max retries reached when formatting response. Handling failure."
            )
        time.sleep(1.0)
    return response


def split_thinking_response(full_response: str) -> Tuple[str, str]:
    try:
        # Extract thoughts section
        thoughts = full_response.split("<thoughts>")[-1].split("</thoughts>")[0].strip()

        # Extract answer section
        answer = full_response.split("<answer>")[-1].split("</answer>")[0].strip()

        return answer, thoughts
    except Exception:
        return full_response, ""


def parse_code_from_string(input_string):
    """Parses a string to extract each line of code enclosed in triple backticks (```)

    Args:
        input_string (str): The input string containing code snippets.

    Returns:
        str: The last code snippet found in the input string, or an empty string if no code is found.
    """
    input_string = input_string.strip()

    # This regular expression will match both ```code``` and ```python code```
    # and capture the `code` part. It uses a non-greedy match for the content inside.
    pattern = r"```(?:\w+\s+)?(.*?)```"

    # Find all non-overlapping matches in the string
    matches = re.findall(pattern, input_string, re.DOTALL)
    if len(matches) == 0:
        return ""
    relevant_code = matches[
        -1
    ]  # We only care about the last match given it is the grounded action
    return relevant_code


def extract_agent_functions(code):
    """Extracts all agent function calls from the given code.

    Args:
        code (str): The code string to search for agent function calls.

    Returns:
        list: A list of all agent function calls found in the code.
    """
    pattern = r"(agent\.\w+\(\s*.*\))"  # Matches
    return re.findall(pattern, code)

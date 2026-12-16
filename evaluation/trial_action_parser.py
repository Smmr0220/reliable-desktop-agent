"""Literal action adapter for the pinned upstream Worker. Dispatch order stays upstream's."""
import ast
import inspect
from typing import Any, Dict, Union, get_args, get_origin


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


def create_pyautogui_code(agent, code: str, obs: Dict) -> str:
    """Dispatch the selected action once using the current screenshot."""
    action, arguments = parse_agent_action(agent, code)
    agent.assign_screenshot(obs)
    return action(*arguments.args, **arguments.kwargs)

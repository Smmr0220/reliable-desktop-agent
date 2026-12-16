# Modified for Reliable Desktop Agent on Windows. See NOTICE.
"""This file contains various formatting checks used to reprompt an agent for correctly formatted responses."""

from desktop_agent.utils.common_utils import (
    extract_agent_functions,
    parse_agent_action,
    parse_code_from_string,
    split_thinking_response,
)

single_action_check = (
    lambda response: len(extract_agent_functions(parse_code_from_string(response))) == 1
)
single_action_error_msg = (
    "Incorrect code: There must be a single agent action in the code response."
)
SINGLE_ACTION_FORMATTER = lambda response: (
    single_action_check(response),
    single_action_error_msg,
)


def code_valid_check(agent, obs, response):
    """Check the proposed call without grounding or dispatching it."""
    try:
        parse_agent_action(agent, parse_code_from_string(response))
    except (SyntaxError, ValueError, TypeError):
        return False
    return True


code_valid_error_msg = (
    "Incorrect code: Provide one agent action from the docstring list "
    "with valid literal arguments."
)
CODE_VALID_FORMATTER = lambda agent, obs, response: (
    code_valid_check(agent, obs, response),
    code_valid_error_msg,
)

thoughts_answer_tag_check = lambda response: split_thinking_response(response)[1] != ""
thoughts_answer_tag_error_msg = "Incorrect response: The response must contain both <thoughts>...</thoughts> and <answer>...</answer> tags."
THOUGHTS_ANSWER_TAG_FORMATTER = lambda response: (
    thoughts_answer_tag_check(response),
    thoughts_answer_tag_error_msg,
)

integer_answer_check = (
    lambda response: split_thinking_response(response)[0].strip().isdigit()
)
integer_answer_error_msg = (
    "Incorrect response: The <answer>...</answer> tag must contain a single integer."
)
INTEGER_ANSWER_FORMATTER = lambda response: (
    integer_answer_check(response),
    integer_answer_error_msg,
)

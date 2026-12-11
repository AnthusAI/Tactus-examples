import base64
import re
from pathlib import Path
from typing import Dict, Optional

OPERATOR_POLICY_ENVIRONMENT_VARIABLE = "TACTUS_OPERATOR_POLICY_PATH"
OPERATOR_POLICY_IMAGE_PATH = "/var/task/operator_policy.dw"


def operator_policy_build_argument(construct) -> Dict[str, str]:
    policy_file = construct.node.try_get_context("operator_policy_file")
    if not policy_file:
        return {}
    encoded_policy = base64.b64encode(Path(policy_file).expanduser().read_bytes()).decode("ascii")
    return {"OPERATOR_POLICY_BASE64": encoded_policy}


def operator_policy_environment(construct) -> Dict[str, str]:
    if not construct.node.try_get_context("operator_policy_file"):
        return {}
    return {OPERATOR_POLICY_ENVIRONMENT_VARIABLE: OPERATOR_POLICY_IMAGE_PATH}


MAXIMUM_STACK_NAME_LENGTH = 128
STACK_NAME_PREFIX_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9-]*$")


def validated_stack_name_prefix(app, longest_base_name_length: int, suffix: str = "") -> str:
    prefix = app.node.try_get_context("stack_name_prefix")
    if prefix is None or prefix == "":
        return ""
    prefix = str(prefix)
    if not STACK_NAME_PREFIX_PATTERN.match(prefix):
        raise ValueError(
            f"stack_name_prefix {prefix!r} is not valid: CloudFormation stack names start with a letter "
            "and contain only letters, digits and hyphens"
        )
    longest_full_name_length = len(prefix) + longest_base_name_length + len(suffix)
    if longest_full_name_length > MAXIMUM_STACK_NAME_LENGTH:
        raise ValueError(
            f"stack_name_prefix {prefix!r} makes a stack name of {longest_full_name_length} characters; "
            f"CloudFormation allows at most {MAXIMUM_STACK_NAME_LENGTH}"
        )
    return prefix


def selected_stack_names(app) -> Optional[set]:
    configured = app.node.try_get_context("stacks")
    if not configured or configured == "all":
        return None
    return {name.strip() for name in str(configured).split(",")}

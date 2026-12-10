import base64
from pathlib import Path
from typing import Dict, Optional

OPERATOR_POLICY_ENVIRONMENT_VARIABLE = "TACTUS_OPERATOR_POLICY_PATH"
OPERATOR_POLICY_IMAGE_PATH = "/var/task/operator_policy.json"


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


def selected_stack_names(app) -> Optional[set]:
    configured = app.node.try_get_context("stacks")
    if not configured or configured == "all":
        return None
    return {name.strip() for name in str(configured).split(",")}

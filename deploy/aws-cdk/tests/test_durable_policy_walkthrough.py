import re
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
README_PATH = REPOSITORY_ROOT / "deploy" / "aws-cdk" / "README.md"
WALKTHROUGH_POLICY_PATH = REPOSITORY_ROOT / "07-policy" / "policies" / "whole-order-refund-cap.dw"
WALKTHROUGH_PROCEDURE_PATH = REPOSITORY_ROOT / "07-policy" / "07-refunds-across-an-approval.tac"


def walkthrough_section_text():
    readme_text = README_PATH.read_text()
    start = readme_text.index("## Walkthrough: a durable stack under an operator policy")
    end = readme_text.index("## Options for every stack")
    return readme_text[start:end]


def test_walkthrough_shows_the_operator_policy_file_verbatim():
    policy_text = WALKTHROUGH_POLICY_PATH.read_text().strip()
    assert policy_text in walkthrough_section_text()


def test_walkthrough_names_files_that_exist():
    for relative_path in re.findall(r"\]\((\.\./\.\./[^)#]+)", walkthrough_section_text()):
        assert (README_PATH.parent / relative_path).resolve().exists(), relative_path


def test_walkthrough_procedure_calls_no_model():
    assert "Agent {" not in WALKTHROUGH_PROCEDURE_PATH.read_text()


def test_walkthrough_has_no_unverified_aws_output_left():
    assert "AWS-VERIFY-PENDING" not in walkthrough_section_text()

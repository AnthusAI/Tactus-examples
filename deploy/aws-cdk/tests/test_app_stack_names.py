import json
import os
import subprocess
import sys
from pathlib import Path

APP_DIRECTORY = Path(__file__).resolve().parent.parent


def synthesize_stack_names(tmp_path, *context_arguments):
    subprocess.run(
        [sys.executable, "app.py"],
        cwd=APP_DIRECTORY,
        check=True,
        env={
            **os.environ,
            "CDK_OUTDIR": str(tmp_path),
            "CDK_CONTEXT_JSON": json.dumps(dict(argument.split("=", 1) for argument in context_arguments)),
        },
        capture_output=True,
    )
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    return sorted(
        name for name, artifact in manifest["artifacts"].items() if artifact["type"] == "aws:cloudformation:stack"
    )


def test_default_stack_names_are_unchanged(tmp_path):
    assert synthesize_stack_names(tmp_path) == [
        "TactusDurableLongRunning",
        "TactusEventDrivenDesk",
        "TactusShortRunDesk",
    ]


def test_stack_name_suffix_context_renames_every_stack(tmp_path):
    assert synthesize_stack_names(tmp_path, "stack_name_suffix=AccDogfood") == [
        "TactusDurableLongRunningAccDogfood",
        "TactusEventDrivenDeskAccDogfood",
        "TactusShortRunDeskAccDogfood",
    ]


def test_bootstrap_qualifier_context_changes_the_synthesizer_qualifier(tmp_path):
    synthesize_stack_names(tmp_path, "bootstrap_qualifier=accdog1")
    assert "accdog1" in (tmp_path / "TactusShortRunDesk.template.json").read_text()


def test_stacks_context_synthesizes_only_the_named_stack(tmp_path):
    assert synthesize_stack_names(tmp_path, "stacks=TactusShortRunDesk") == ["TactusShortRunDesk"]


def test_operator_policy_file_is_passed_to_the_image_and_the_function_environment(tmp_path):
    policy_file = tmp_path / "operator_policy.json"
    policy_file.write_text('{"rules": []}')
    output_directory = tmp_path / "out"
    output_directory.mkdir()
    synthesize_stack_names(
        output_directory, f"operator_policy_file={policy_file}", "stacks=TactusShortRunDesk"
    )
    template_text = (output_directory / "TactusShortRunDesk.template.json").read_text()
    assert "TACTUS_OPERATOR_POLICY_PATH" in template_text
    assets_text = (output_directory / "TactusShortRunDesk.assets.json").read_text()
    assert "OPERATOR_POLICY_BASE64" in assets_text

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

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
    policy_file = tmp_path / "operator_policy.dw"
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


def test_stack_name_prefix_context_renames_every_stack(tmp_path):
    assert synthesize_stack_names(tmp_path, "stack_name_prefix=acc-dogfood-") == [
        "acc-dogfood-TactusDurableLongRunning",
        "acc-dogfood-TactusEventDrivenDesk",
        "acc-dogfood-TactusShortRunDesk",
    ]


def test_stack_name_prefix_and_suffix_combine(tmp_path):
    assert synthesize_stack_names(tmp_path, "stack_name_prefix=acc-", "stack_name_suffix=Two") == [
        "acc-TactusDurableLongRunningTwo",
        "acc-TactusEventDrivenDeskTwo",
        "acc-TactusShortRunDeskTwo",
    ]


def test_stacks_context_selects_by_base_name_when_a_prefix_is_set(tmp_path):
    assert synthesize_stack_names(tmp_path, "stack_name_prefix=acc-", "stacks=TactusShortRunDesk") == [
        "acc-TactusShortRunDesk"
    ]


def sorted_resource_types(template):
    return sorted(resource["Type"] for resource in template["Resources"].values())


def test_stack_name_prefix_leaves_the_set_of_resource_types_unchanged(tmp_path):
    synthesize_stack_names(tmp_path, "stack_name_prefix=acc-", "stacks=TactusShortRunDesk")
    prefixed_template = json.loads((tmp_path / "acc-TactusShortRunDesk.template.json").read_text())
    plain_directory = tmp_path / "plain"
    plain_directory.mkdir()
    synthesize_stack_names(plain_directory, "stacks=TactusShortRunDesk")
    plain_template = json.loads((plain_directory / "TactusShortRunDesk.template.json").read_text())
    assert sorted_resource_types(prefixed_template) == sorted_resource_types(plain_template)


def synthesis_error_text(tmp_path, *context_arguments):
    with pytest.raises(subprocess.CalledProcessError) as error_information:
        synthesize_stack_names(tmp_path, *context_arguments)
    return error_information.value.stderr.decode()


@pytest.mark.parametrize("invalid_prefix", ["1acc-", "-acc", "acc_dogfood-", "acc dogfood-", "acc.dogfood-"])
def test_stack_name_prefix_with_characters_cloudformation_rejects_fails_synthesis(tmp_path, invalid_prefix):
    assert "stack_name_prefix" in synthesis_error_text(tmp_path, f"stack_name_prefix={invalid_prefix}")


def test_stack_name_prefix_that_makes_a_name_longer_than_128_characters_fails_synthesis(tmp_path):
    assert "at most 128" in synthesis_error_text(tmp_path, f"stack_name_prefix={'a' * 120}")


def test_stack_name_prefix_of_the_longest_allowed_length_synthesizes(tmp_path):
    longest_base_name = len("TactusDurableLongRunning")
    prefix = "a" * (128 - longest_base_name)
    assert len(synthesize_stack_names(tmp_path, f"stack_name_prefix={prefix}")) == 3

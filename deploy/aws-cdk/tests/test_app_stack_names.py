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

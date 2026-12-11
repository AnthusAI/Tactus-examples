import hashlib
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CHAPTER_PROCEDURE_PATH = REPOSITORY_ROOT / "09-reactive-procedures" / "01-reactive-refund-desk.tac"
TACTUS_REPOSITORY_SOURCE_NAME = "examples/86-reactive-refund-desk.tac"
SHA256_OF_TACTUS_EXAMPLE_86 = "2d44bdf7b44b6aa7d0356d768670c1688405ce91b0c0780405cbb5fe65914f63"


def test_chapter_copy_is_byte_identical_to_the_pinned_tactus_example():
    actual_digest = hashlib.sha256(CHAPTER_PROCEDURE_PATH.read_bytes()).hexdigest()
    assert actual_digest == SHA256_OF_TACTUS_EXAMPLE_86, (
        f"The copy of {TACTUS_REPOSITORY_SOURCE_NAME} changed. Copy the file again from the "
        "Tactus repository and update the pinned digest in this test."
    )


def test_procedure_declares_the_sources_and_dedupe_field_the_stack_forwarder_is_given():
    procedure_source = CHAPTER_PROCEDURE_PATH.read_text()
    assert 'sources = {"email", "heartbeat"}' in procedure_source
    assert 'dedupe_by = "id"' in procedure_source
    assert "AWS" not in procedure_source

"""What: tests for the README and docs showcase-slot check.
Use when: pytest runs in CI. Inputs: README.md, docs/*.md and scripts/check_readme_showcase.py.
Output: pass or fail. Side effects: none. Role: proves every showcase id has a slot and the check can fail."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("check_readme_showcase", ROOT / "scripts" / "check_readme_showcase.py")
chk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(chk)


def test_every_showcase_id_has_a_slot():
    """What: README plus docs/ have a slot for all 31 ids. Use when: always. Inputs: none. Output: assert. Side effects: reads
    the slot files. Role: the Done-when check."""
    assert len(chk.SHOWCASE_IDS) == 31
    assert chk.missing_slots(chk.slot_text(), chk.SHOWCASE_IDS) == []


def test_slot_files_include_the_showcase_index_and_the_rag_doc():
    """What: the check reads docs/showcase.md and docs/rag-and-guardrails.md, and each holds its slots on its own.
    Use when: always. Inputs: none. Output: assert. Side effects: reads two files. Role: a renamed or deleted docs file
    cannot leave the check reading only the README."""
    names = {p.name for p in chk.slot_files()}
    assert {"README.md", "showcase.md", "rag-and-guardrails.md"} <= names
    index = (ROOT / "docs" / "showcase.md").read_text()
    assert chk.missing_slots(index, chk.SHOWCASE_IDS) == ["3.2"]
    assert chk.missing_slots((ROOT / "docs" / "rag-and-guardrails.md").read_text(), ["3.2"]) == []


def test_check_can_fail():
    """What: README plus docs without slot 2.3 is reported. Use when: always. Inputs: none. Output: assert. Side effects:
    reads the slot files. Role: proves the zero is possible to be non-zero."""
    text = chk.slot_text().replace("#### 2.3 ", "#### x ")
    assert chk.missing_slots(text, chk.SHOWCASE_IDS) == ["2.3"]


@pytest.mark.planning_docs
def test_builtin_ids_match_doc_04_when_present():
    """What: built-in ids equal the ids in planning-docs/04 when that file is reachable. Use when: run inside the project checkout.
    Inputs: none. Output: assert or fail (a missing doc is a failure: this test runs only when selected). Side effects: none. Role: keeps the built-in list honest. CI deselects it (planning-docs is outside the repo); run it in the checkout with `pytest -m planning_docs`."""
    doc = next((p / "planning-docs" / "04_showcase_list_2026-11-26.md" for p in ROOT.parents
                if (p / "planning-docs" / "04_showcase_list_2026-11-26.md").exists()), None)
    if doc is None:
        pytest.fail("planning-docs not reachable: run this test only in the project checkout (-m planning_docs)")
    assert chk.ids_in_list(doc.read_text()) == chk.SHOWCASE_IDS


def test_heading_inside_a_code_fence_is_not_a_slot():
    """What: a slot heading inside a fenced block does not count. Use when: always. Inputs: none.
    Output: assert. Side effects: none. Role: closes the review gap (PR 21 M1)."""
    text = "```\n#### 1.1 fake\n```\n"
    assert chk.missing_slots(text, ["1.1"]) == ["1.1"]

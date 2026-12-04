"""The listed-capability readers of the dmf-infra checkout (row D11, part 2b1)."""

from pathlib import Path

from install_capabilities import write_install_capabilities

from dmf_init.repos import (
    INSTALL_CAPABILITIES_FILE,
    install_capability_listed,
    listed_install_capabilities,
    missing_install_capabilities,
)


def put(repos_root: Path, relative: Path, text: str) -> None:
    path = repos_root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")



def test_a_missing_file_lists_nothing_and_still_misses_every_required_name(tmp_path):
    assert listed_install_capabilities(tmp_path) == set()
    assert missing_install_capabilities(tmp_path) == ["openbao-seed-in-install"]


def test_an_unreadable_file_lists_nothing(tmp_path):
    (tmp_path / INSTALL_CAPABILITIES_FILE).mkdir(parents=True)  # reading a folder fails
    assert listed_install_capabilities(tmp_path) == set()


def test_comments_blank_lines_and_tokens_outside_the_pattern_are_skipped(tmp_path):
    put(tmp_path, INSTALL_CAPABILITIES_FILE,
        "# approval-page\n\n   \n  one-name  \n#two\nUpper\nwith space\nunder_score\nlast-1\n")
    assert listed_install_capabilities(tmp_path) == {"one-name", "last-1"}


def test_a_listed_approval_page_is_true_and_an_absent_one_is_false(tmp_path):
    write_install_capabilities(tmp_path)
    assert install_capability_listed(tmp_path / "repos", "approval-page") is False
    put(tmp_path / "repos", INSTALL_CAPABILITIES_FILE, "openbao-seed-in-install\napproval-page\n")
    assert install_capability_listed(tmp_path / "repos", "approval-page") is True
    assert missing_install_capabilities(tmp_path / "repos") == []

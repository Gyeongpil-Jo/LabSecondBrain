"""The BibTeX reader of the batch import (docs 03 2.3 step 2)."""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest

from backend.core.bibtex import (
    BibtexError,
    Reference,
    parse_bibtex,
    reference_from_entry,
    strip_braces,
)

TWO_ENTRIES = """
Exported by a reference manager; text outside entries is ignored.

@Article{Kim2026Twist,
  author  = {Kim, Minsu and Lee, {Ji-Ho} and Jos{\\'e} Garc{\\'i}a},
  title   = {{Twisted} bilayer graphene near the {Magic} angle},
  journal = "Journal of {Invented} Physics",
  year    = 2026,
  doi     = {10.5555/jip.2026.001},
  url     = {https://example.org/jip/2026/001},
}

@inproceedings(lee2025,
  author = "Lee, Ji-Ho",
  title = "A {"}quoted{"} title",
  booktitle = {Proceedings of Invented Things},
  date = {2025-03-01}
)
"""


def test_parse_bibtex_two_entries_reads_keys_types_and_fields() -> None:
    entries = parse_bibtex(TWO_ENTRIES)

    assert [(e.entry_type, e.key) for e in entries] == [
        ("article", "Kim2026Twist"),
        ("inproceedings", "lee2025"),
    ]
    first = entries[0].fields
    assert first["title"] == "Twisted bilayer graphene near the Magic angle"
    assert first["journal"] == "Journal of Invented Physics"
    assert first["year"] == "2026"
    assert entries[1].fields["booktitle"] == "Proceedings of Invented Things"


def test_parse_bibtex_quoted_value_keeps_braced_quote() -> None:
    entries = parse_bibtex(TWO_ENTRIES)

    assert entries[1].fields["title"] == 'A "quoted" title'


def test_parse_bibtex_string_comment_and_preamble_are_skipped() -> None:
    text = """
    @string{jip = {Journal of Invented Physics}}
    @comment{ @article{hidden, title = {never}} }
    @preamble{"\\newcommand{\\noop}[1]{}"}
    @article{only, title = {Kept}, journal = jip}
    """

    entries = parse_bibtex(text)

    assert [entry.key for entry in entries] == ["only"]
    assert entries[0].fields["journal"] == "jip"


def test_parse_bibtex_concatenation_joins_parts() -> None:
    entries = parse_bibtex('@misc{x, note = "Part one, " # {part two} # 3}')

    assert entries[0].fields["note"] == "Part one, part two3"


def test_parse_bibtex_nested_braces_are_balanced() -> None:
    entries = parse_bibtex("@misc{x, title = {a {b {c} d} e}, year = {2020}}")

    assert entries[0].fields["title"] == "a b c d e"
    assert entries[0].fields["year"] == "2020"


def test_strip_braces_keeps_latex_command_arguments() -> None:
    assert strip_braces("{\\emph{Graphene}} on {hBN}") == "\\emph{Graphene} on hBN"
    assert strip_braces('Garc{\\"i}a') == 'Garc\\"ia'


def test_parse_bibtex_unbalanced_entry_raises_with_line() -> None:
    with pytest.raises(BibtexError) as caught:
        parse_bibtex("@article{x,\n  title = {open\n")

    assert caught.value.line == 1


def test_parse_bibtex_entry_without_key_raises() -> None:
    with pytest.raises(BibtexError):
        parse_bibtex("@article{title = {No key}}")


def test_reference_from_entry_maps_authors_year_venue_and_doi() -> None:
    entry = parse_bibtex(TWO_ENTRIES)[0]

    reference = reference_from_entry(entry)

    assert reference == Reference(
        key="Kim2026Twist",
        title="Twisted bilayer graphene near the Magic angle",
        authors=("Minsu Kim", "Ji-Ho Lee", "Jos\\'e Garc\\'ia"),
        first_family="Kim",
        year=2026,
        venue="Journal of Invented Physics",
        doi="10.5555/jip.2026.001",
        url="https://example.org/jip/2026/001",
    )


def test_reference_from_entry_takes_year_from_date_and_booktitle_as_venue() -> None:
    entry = parse_bibtex(TWO_ENTRIES)[1]

    reference = reference_from_entry(entry)

    assert reference.year == 2025
    assert reference.venue == "Proceedings of Invented Things"
    assert reference.authors == ("Ji-Ho Lee",)
    assert reference.doi is None


def test_reference_from_entry_doi_url_prefix_is_removed() -> None:
    entry = parse_bibtex("@misc{x, doi = {https://doi.org/10.1000/ABC.1}}")[0]

    assert reference_from_entry(entry).doi == "10.1000/ABC.1"


def test_reference_from_entry_others_and_given_family_forms() -> None:
    entry = parse_bibtex(
        "@misc{x, author = {Ada Lovelace and de la Cruz, Juan and others}}"
    )[0]

    reference = reference_from_entry(entry)

    assert reference.authors == ("Ada Lovelace", "Juan de la Cruz")
    assert reference.first_family == "Lovelace"


# --- hostile input (review api-jobs-data-4) -------------------------------------------

LINEAR_TIME_BUDGET_S = 1.0
HOSTILE_SIZE = 200_000
MANY_ENTRIES = 20_000


def _elapsed(action: Callable[[], object]) -> float:
    started = time.perf_counter()
    action()
    return time.perf_counter() - started


def test_parse_bibtex_many_at_signs_runs_in_linear_time() -> None:
    text = "\n" + "@" * HOSTILE_SIZE
    found: list[object] = []

    elapsed = _elapsed(lambda: found.extend(parse_bibtex(text)))

    assert found == []
    assert elapsed < LINEAR_TIME_BUDGET_S


def test_names_with_long_whitespace_run_runs_in_linear_time() -> None:
    text = "@misc{x, author = {A" + " " * HOSTILE_SIZE + "B}}"
    entry = parse_bibtex(text)[0]
    found: list[Reference] = []

    elapsed = _elapsed(lambda: found.append(reference_from_entry(entry)))

    assert found[0].authors == ("A B",)
    assert elapsed < LINEAR_TIME_BUDGET_S


def test_names_with_long_whitespace_runs_still_split_on_and() -> None:
    entry = parse_bibtex(
        "@misc{x, author = {Ada  Lovelace" + " " * 50 + "and   Juan Cruz}}"
    )[0]

    assert reference_from_entry(entry).authors == ("Ada Lovelace", "Juan Cruz")


def _many_entries() -> str:
    return "\n".join(
        f"@article{{k{index}, title = {{T{index}}}, year = 2020}}"
        for index in range(MANY_ENTRIES)
    )


HOSTILE_TEXTS = {
    "deeply_nested_braces": (
        "@misc{x, title = {" + "{" * HOSTILE_SIZE + "}" * HOSTILE_SIZE + "}}"
    ),
    "unbalanced_braces": "@misc{x, title = " + "{" * HOSTILE_SIZE,
    "long_field": "@misc{x, title = {" + "word " * HOSTILE_SIZE + "}}",
    "many_lines_before_error": "\n" * HOSTILE_SIZE + "@misc{x, title = {open",
    "many_entries": _many_entries(),
}


@pytest.mark.parametrize("name", sorted(HOSTILE_TEXTS))
def test_parse_bibtex_hostile_input_runs_in_linear_time(name: str) -> None:
    text = HOSTILE_TEXTS[name]

    def parse_and_map() -> None:
        try:
            entries = parse_bibtex(text)
        except BibtexError:
            return
        for entry in entries:
            reference_from_entry(entry)

    assert _elapsed(parse_and_map) < LINEAR_TIME_BUDGET_S


def test_parse_bibtex_error_after_many_lines_names_its_line() -> None:
    with pytest.raises(BibtexError) as caught:
        parse_bibtex("@misc{a, title = {ok}}\n" * 3 + "\n@misc{b, title = {open")

    assert caught.value.line == 5

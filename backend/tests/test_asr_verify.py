from __future__ import annotations

import pytest
from app.services import asr_verify
from app.services.number_words import SCALES


def _div(expected: str, transcript: str) -> float:
    return asr_verify.analyze(expected, transcript)[0]


def _run(expected: str, transcript: str) -> int:
    return asr_verify.analyze(expected, transcript)[1]


def test_divergence_identical_is_zero() -> None:
    text = "The quarterly report covered inflation and the labor market."
    assert _div(text, text) == 0.0


def test_divergence_ignores_case_and_punctuation() -> None:
    expected = "The Economy grew, slowly, last year!"
    transcript = "the economy grew slowly last year"
    assert _div(expected, transcript) == 0.0


def test_divergence_high_on_dropped_tail() -> None:
    expected = " ".join(f"word{i}" for i in range(40))
    transcript = " ".join(f"word{i}" for i in range(10))  # 75% dropped
    assert _div(expected, transcript) > 0.4


def test_divergence_high_on_leaked_preamble() -> None:
    expected = "Markets fell sharply on the news."
    transcript = (
        "Sure, here is the cleaned narration you asked for. Markets fell sharply on the news."
    )
    assert _div(expected, transcript) > 0.2


def test_divergence_total_dropout_is_one() -> None:
    assert _div("some expected words here", "") == 1.0


def test_divergence_both_empty_is_zero() -> None:
    assert _div("", "") == 0.0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Don't stop, it's fine.", ["don't", "stop", "it's", "fine"]),
        # Spaced acronyms from TTS normalization join: ASR hears the word.
        ("F O R T R A N", ["fortran"]),
        ("the B N F report", ["the", "bnf", "report"]),
        ("the U S economy", ["the", "us", "economy"]),
        # Isolated "a"/"I" are runs of 1 and stay.
        ("I saw a bird", ["i", "saw", "a", "bird"]),
        # Digit lists are real content and must not fuse.
        ("scores 7 8 9", ["scores", "7", "8", "9"]),
        ("45,155", ["4", "5", "1", "5", "5"]),
        ("forty five thousand one hundred fifty five", ["4", "5", "1", "5", "5"]),
        ("twenty twenty five", ["2", "0", "2", "5"]),
        ("zero zero", ["0", "0"]),
        ("four eight seven nine", ["4", "8", "7", "9"]),
        ("58s of v4 glm5", ["5", "8", "s", "of", "v", "4", "glm5"]),
        ("word12", ["word12"]),
        ("$3.50 and 5% at 2 cents", ["3", "5", "0", "and", "5", "at", "2"]),
        ("the point is made", ["the", "point", "is", "made"]),
        ("buy 5 point rugs", ["buy", "5", "point", "rugs"]),
        ("zero point four eight", ["0", "4", "8"]),
        ("five dollars", ["5"]),
        ("dollars 5", ["dollars", "5"]),
        ("one trillion", ["1", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0"]),
    ],
)
def test_normalize_words(text: str, expected: list[str]) -> None:
    assert asr_verify.normalize_words(text) == expected


def test_two_letter_acronyms_do_not_diverge() -> None:
    assert _div("A I will change the U S economy", "AI will change the US economy") == 0.0


def test_worst_run_catches_localized_garbage_that_passes_global() -> None:
    # A 15-word babble span inside a 100-word chunk: global divergence stays
    # under the 0.35 threshold (the historical blind spot) but the run is long.
    expected = " ".join(f"word{i}" for i in range(100))
    garbled = [f"word{i}" for i in range(100)]
    garbled[50:65] = [f"garble{i}" for i in range(15)]
    transcript = " ".join(garbled)
    assert _div(expected, transcript) < 0.35
    assert _run(expected, transcript) >= 8


def test_worst_run_catches_contiguous_dropout() -> None:
    expected = " ".join(f"word{i}" for i in range(60))
    transcript = " ".join(f"word{i}" for i in range(60) if not 40 <= i < 53)
    assert _run(expected, transcript) == 13


def test_worst_run_merges_garbage_bridged_by_accidental_matches() -> None:
    # Garbage runs often contain a stray real word ("the", "and") that matches
    # by accident; a 1-2 word equal block must not split the run.
    expected = " ".join(f"word{i}" for i in range(40))
    garbled = (
        [f"word{i}" for i in range(20)]
        + ["junk0", "junk1", "junk2", "junk3", "word24", "junk4", "junk5", "junk6", "junk7"]
        + [f"word{i}" for i in range(29, 40)]
    )
    assert _run(expected, " ".join(garbled)) >= 8


def test_worst_run_small_for_scattered_mishears() -> None:
    # Proper-noun mishears (2-3 words) separated by clean stretches must stay
    # well under the run threshold.
    expected = " ".join(f"word{i}" for i in range(40))
    garbled = [f"word{i}" for i in range(40)]
    garbled[5:7] = ["von", "winggarden"]
    garbled[25:27] = ["fore", "clothes"]
    assert _run(expected, " ".join(garbled)) == 2


def test_worst_run_excludes_edge_equal_blocks() -> None:
    # A short equal block ADJACENT to a mismatch is not part of the divergent
    # stretch; only diverging words count toward the run length.
    expected = " ".join(f"word{i}" for i in range(30))
    garbled = [f"word{i}" for i in range(30)]
    garbled[2:8] = [f"garble{i}" for i in range(6)]  # equal(2), replace(6), equal(22)
    assert _run(expected, " ".join(garbled)) == 6


def test_worst_run_does_not_chain_scattered_single_mishears() -> None:
    # ASR mishearing isolated words rhythmically (every 3rd word: jargon-dense
    # or name-dense text on perfectly fine audio) must not fuse into one long
    # run via the bridge rule.
    expected = " ".join(f"word{i}" for i in range(30))
    garbled = [f"word{i}" for i in range(30)]
    for i in range(2, 30, 3):
        garbled[i] = f"mishear{i}"
    assert _run(expected, " ".join(garbled)) == 1


def test_worst_run_total_dropout_is_full_length() -> None:
    assert _run("expected words here now", "") == 4


def test_worst_run_identical_is_zero() -> None:
    text = "the quarterly report covered inflation and the labor market"
    assert _run(text, text) == 0
    assert _run("", "") == 0
    assert _run("two words", "two words") == 0


def test_analysis_names_the_worst_runs_words_for_a_replace() -> None:
    expected = " ".join(f"word{i}" for i in range(30))
    garbled = [f"word{i}" for i in range(30)]
    garbled[10:16] = [f"garble{i}" for i in range(6)]
    result = asr_verify.analyze(expected, " ".join(garbled))
    assert result.worst_run == 6
    assert result.run_expected == [f"word{i}" for i in range(10, 16)]
    assert result.run_heard == [f"garble{i}" for i in range(6)]


def test_analysis_dropout_has_expected_words_and_nothing_heard() -> None:
    expected = " ".join(f"word{i}" for i in range(60))
    transcript = " ".join(f"word{i}" for i in range(60) if not 40 <= i < 53)
    result = asr_verify.analyze(expected, transcript)
    assert result.run_expected == [f"word{i}" for i in range(40, 53)]
    assert result.run_heard == []


def test_analysis_inserted_babble_has_heard_words_and_nothing_expected() -> None:
    expected = " ".join(f"word{i}" for i in range(20))
    garbled = [f"word{i}" for i in range(10)] + [f"babble{i}" for i in range(9)]
    garbled += [f"word{i}" for i in range(10, 20)]
    result = asr_verify.analyze(expected, " ".join(garbled))
    assert result.worst_run == 9
    assert result.run_expected == []
    assert result.run_heard == [f"babble{i}" for i in range(9)]


def test_analysis_bridged_run_joins_both_sides_without_the_bridge_word() -> None:
    expected = " ".join(f"word{i}" for i in range(40))
    garbled = (
        [f"word{i}" for i in range(20)]
        + ["junk0", "junk1", "junk2", "junk3", "word24", "junk4", "junk5", "junk6", "junk7"]
        + [f"word{i}" for i in range(29, 40)]
    )
    result = asr_verify.analyze(expected, " ".join(garbled))
    assert result.run_expected == [f"word{i}" for i in (20, 21, 22, 23, 25, 26, 27, 28)]
    assert result.run_heard == [f"junk{i}" for i in range(8)]
    assert max(len(result.run_expected), len(result.run_heard)) == result.worst_run


def test_analysis_reports_the_longest_of_several_runs() -> None:
    expected = " ".join(f"word{i}" for i in range(60))
    garbled = [f"word{i}" for i in range(60)]
    garbled[5:7] = ["a", "b"]
    garbled[30:38] = [f"bad{i}" for i in range(8)]
    result = asr_verify.analyze(expected, " ".join(garbled))
    assert result.worst_run == 8
    assert result.run_heard == [f"bad{i}" for i in range(8)]


def test_analysis_identical_text_has_no_run_words() -> None:
    result = asr_verify.analyze("two words", "two words")
    assert (result.run_expected, result.run_heard) == ([], [])


@pytest.mark.parametrize(
    ("expected", "heard"),
    [
        (
            "zero point four eight seven nine dollars zero point four six seven eight dollars "
            "zero point zero two zero one dollars",
            "0 4879 0 4678 0 0201",
        ),
        (
            "one point one forty five thousand one hundred fifty five zero point zero zero two nine",
            "1 1 45 155 0 0029",
        ),
        ("eight hundred forty one thousand four hundred thirty six", "841 436"),
        ("one hundred twenty seven thousand eight hundred", "127,800"),
        ("twenty twenty five", "20 25"),
    ],
)
def test_spelled_numbers_match_digit_transcripts(expected: str, heard: str) -> None:
    assert _div(expected, heard) < 0.15


def test_different_numbers_still_diverge() -> None:
    assert _div("four eight seven nine", "1 2 3 4") > 0.5
    assert _div("eight hundred forty one thousand", "") == 1.0


def test_scale_names_match_their_powers() -> None:
    for i, name in enumerate(SCALES):
        if i:
            assert asr_verify._SCALE_VALUES[name] == 1000**i


def test_large_scale_words_match_digits() -> None:
    assert asr_verify.normalize_words("one trillion") == asr_verify.normalize_words("1000000000000")


def test_spoken_word_count_keeps_numbers_whole() -> None:
    assert asr_verify.spoken_word_count("404") == 1
    assert asr_verify.spoken_word_count("error 404 was returned") == 4
    assert asr_verify.spoken_word_count("F O R T R A N rocks") == 2

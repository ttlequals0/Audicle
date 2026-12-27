"""Text-level divergence between expected narration and an ASR transcript.

When ASR verification is enabled, the tts-wrapper transcribes each produced
chunk with faster-whisper and the pipeline compares that transcript against the
text we asked it to speak. A high divergence means the audio does not say what
it should -- dropped content, a repeated/hallucinated run, or a leaked cleanup
preamble -- which the quality loop treats as a regen trigger.

The metrics are intentionally simple and dependency-free: normalize both sides
to lowercase whitespace-separated word lists (punctuation dropped, since ASR
rarely matches the source punctuation) and diff the word sequences with
``SequenceMatcher``. Two signals come out of one diff: the global divergence
(``1 - ratio``, 0.0 identical .. 1.0 nothing in common) and the worst divergent
run (longest contiguous stretch of diverging words). The global ratio catches
whole-chunk failures but dilutes localized garbage -- 15 bad words inside a
100-word chunk score ~0.15 -- which is exactly what the run length measures.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from itertools import groupby
from typing import NamedTuple

from app.services.number_words import ONES, SCALES, TENS

# Keep word-internal apostrophes (don't, it's) but drop every other punctuation
# mark so "U.S." vs "us" and "end." vs "end" do not register as differences.
_NON_WORD = re.compile(r"[^\w'\s]")

# Runs of this many-or-more single-character words are spaced acronyms from TTS
# normalization ("F O R T R A N", "A I" -- pipeline._normalize_dotted_acronyms
# spaces acronyms of 2+ letters); ASR hears the joined word, so join them for
# comparison. Isolated "a"/"I" prose words are runs of 1 and stay untouched;
# accidental prose adjacency ("plan B I guess") collapses identically on both
# sides, so it introduces no divergence.
_ACRONYM_MIN_RUN = 2

# An equal block this short between two mismatch blocks is an accidental match
# (a stray "the" or "and" inside babble) and does not split a divergent run.
_RUN_BRIDGE_WORDS = 2

# ...but only when the mismatch on at least one side of the bridge is this
# big. Two isolated one-word mishears around an accidental match are ASR noise
# (rhythmic name/jargon mishears on fine audio), not one garbage stretch.
_RUN_MERGE_MIN_BLOCK = 2


def _collapse_single_letter_runs(words: list[str]) -> list[str]:
    out: list[str] = []
    # isalpha: the acronym normalizer only emits letters; digit lists
    # ("scores 7 8 9") are real content and must not fuse.
    for is_single, group in groupby(words, key=lambda w: len(w) == 1 and w.isalpha()):
        run = list(group)
        if is_single and len(run) >= _ACRONYM_MIN_RUN:
            out.append("".join(run))
        else:
            out.extend(run)
    return out


# word -> (value, kind); the zero words and "hundred" are handled separately.
_NUMBER_WORDS: dict[str, tuple[int, str]] = {
    **{w: (i, "unit") for i, w in enumerate(ONES) if 1 <= i <= 9},
    **{w: (i, "teen") for i, w in enumerate(ONES) if i >= 10},
    **{w: (i * 10, "tens") for i, w in enumerate(TENS) if w},
}
_SCALE_VALUES = {w: 1000**i for i, w in enumerate(SCALES) if i >= 1}
_ZEROS = {"zero", "oh"}
# New word kind -> previous kinds that end the current number ("five six", "twenty ten").
_FLUSH_AFTER = {
    "unit": {"unit", "teen"},
    "teen": {"unit", "teen", "tens"},
    "tens": {"unit", "teen", "tens"},
}

_MIXED_SPLIT = re.compile(r"\d+\D*|\D{1,2}\d+")  # "58s", "v4"
_DIGIT_SPLIT = re.compile(r"\d|\D+")

# Spoken-form words that ASR writes as symbols ("$0.0093", "5%"): "point" between
# digits, the unit words right after a digit.
_UNIT_FILLER = {"dollar", "dollars", "percent", "cents"}


def _spell_numbers(words: list[str]) -> list[str]:
    """Replace runs of English number words with their integer, as a digit string."""

    out: list[str] = []
    total = cur = 0
    started = False
    last = ""

    def flush() -> None:
        nonlocal total, cur, started, last
        if started:
            out.append(str(total + cur))
        total = cur = 0
        started = False
        last = ""

    for word in words:
        if word in _ZEROS:
            flush()
            out.append("0")
        elif word in _NUMBER_WORDS:
            value, kind = _NUMBER_WORDS[word]
            if last in _FLUSH_AFTER[kind]:
                flush()
            cur += value
            started, last = True, kind
        elif word == "hundred":
            if last == "unit" and cur < 10:
                cur *= 100
            else:
                flush()
                cur = 100
            started, last = True, "hundred"
        elif word in _SCALE_VALUES:
            total += (cur or 1) * _SCALE_VALUES[word]
            cur = 0
            started, last = True, "scale"
        else:
            flush()
            out.append(word)
    flush()
    return out


def _split_digits(words: list[str]) -> list[str]:
    """One token per digit; short-stem mixed tokens ("58s", "v4") split too."""

    out: list[str] = []
    for word in words:
        if word.isdigit() or _MIXED_SPLIT.fullmatch(word):
            out.extend(_DIGIT_SPLIT.findall(word))
        else:
            out.append(word)
    return out


def _drop_number_filler(words: list[str]) -> list[str]:
    is_digit = [w.isdigit() for w in words]
    last = len(words) - 1
    return [
        w
        for i, w in enumerate(words)
        if not (
            (w == "point" and 0 < i < last and is_digit[i - 1] and is_digit[i + 1])
            or (w in _UNIT_FILLER and i > 0 and is_digit[i - 1])
        )
    ]


def _tokens(text: str) -> list[str]:
    """Lowercase, strip punctuation and split on whitespace."""

    return _NON_WORD.sub(" ", text.lower()).split()


def spoken_word_count(text: str) -> int:
    """Word count with numbers left whole ("404" is one word), for length thresholds."""

    return len(_collapse_single_letter_runs(_tokens(text)))


def normalize_words(text: str) -> list[str]:
    """Lowercase, strip punctuation and split into words; numbers become one token per digit."""

    words = _split_digits(_spell_numbers(_tokens(text)))
    return _collapse_single_letter_runs(_drop_number_filler(words))


class AsrAnalysis(NamedTuple):
    divergence: float
    worst_run: int
    run_expected: list[str]  # expected-side words of the worst run
    run_heard: list[str]  # transcript-side words of the worst run


def analyze(expected: str, transcript: str) -> AsrAnalysis:
    """Return divergence, worst divergent run length and that run's words, from one diff.

    Divergence is ``1 - SequenceMatcher.ratio`` over the normalized word lists:
    0.0 for identical wording (including both sides empty), 1.0 when nothing
    matches (including an empty transcript against expected text -- total
    dropout). The worst run counts the diverging words of the longest garbage
    stretch: an equal block of <= _RUN_BRIDGE_WORDS words joins the mismatch
    blocks around it (without itself counting) when at least one of them has
    >= _RUN_MERGE_MIN_BLOCK words, and a run's length is the max of its
    expected-side and transcript-side word counts so dropout (delete) and
    inserted babble (insert) both count. ``run_expected`` / ``run_heard`` are
    the diverging words of that run on each side (bridge words excluded).
    """

    expected_words = normalize_words(expected)
    transcript_words = normalize_words(transcript)
    # autojunk=False: the default heuristic marks any word occurring in >1% of a
    # sequence longer than 200 items as "junk" and skips it when finding matching
    # blocks. Chunks routinely exceed 200 words and common words (the, and, of)
    # clear that bar, which fragments the match and inflates divergence -- a
    # single changed word in a 250-word chunk scored ~0.6 with it on. Off, the
    # ratio is a faithful word-level similarity regardless of chunk length.
    matcher = SequenceMatcher(None, expected_words, transcript_words, autojunk=False)
    worst = 0
    worst_exp: list[str] = []
    worst_tr: list[str] = []
    run_exp: list[str] = []
    run_tr: list[str] = []
    last_block = 0  # size of the current run's most recent mismatch block
    bridged = False  # a short equal block sits between the run and the next mismatch

    def close_run() -> None:
        nonlocal worst, worst_exp, worst_tr, run_exp, run_tr, last_block
        length = max(len(run_exp), len(run_tr))
        if length > worst:
            worst, worst_exp, worst_tr = length, run_exp, run_tr
        run_exp, run_tr, last_block = [], [], 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        exp_len, tr_len = i2 - i1, j2 - j1
        if tag == "equal":
            bridged = bool(run_exp or run_tr) and exp_len <= _RUN_BRIDGE_WORDS
            if not bridged:
                close_run()
            continue
        size = max(exp_len, tr_len)
        if bridged and max(last_block, size) < _RUN_MERGE_MIN_BLOCK:
            close_run()
        run_exp.extend(expected_words[i1:i2])
        run_tr.extend(transcript_words[j1:j2])
        last_block = size
        bridged = False
    close_run()
    return AsrAnalysis(1.0 - matcher.ratio(), worst, worst_exp, worst_tr)

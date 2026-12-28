from __future__ import annotations

from app.services import cleanup_output

# --- is_empty_section ------------------------------------------------------


def test_is_empty_section_detects_sentinel_and_disclaimers() -> None:
    assert cleanup_output.is_empty_section("NO_ARTICLE_CONTENT")
    assert cleanup_output.is_empty_section("NO_ARTICLE_CONTENT.")
    assert cleanup_output.is_empty_section('"NO_ARTICLE_CONTENT"')
    assert cleanup_output.is_empty_section('"NO_ARTICLE_CONTENT".')
    # The two real disclaimers the model leaked in the incident.
    assert cleanup_output.is_empty_section(
        "There is no article content in what you provided. The entire text is "
        "website cookie-consent and privacy-policy boilerplate."
    )
    assert cleanup_output.is_empty_section(
        "If you paste the article body text, I can clean it for you."
    )


def test_is_empty_section_keeps_real_prose() -> None:
    # Normal narration is not dropped, even when it mentions "article".
    assert not cleanup_output.is_empty_section(
        "This article explains how the kernel boots in six phases. " * 5
    )
    assert not cleanup_output.is_empty_section(
        "The mayor announced a five hundred thousand dollar settlement today."
    )
    # A real column that opens "There is no article this week" must survive: it
    # hits the disclaimer opener but has no supplied-input signal.
    assert not cleanup_output.is_empty_section(
        "There is no article this week, so instead we round up the month's best reads."
    )


def test_is_empty_section_catches_sentinel_with_stray_prose() -> None:
    # Model adds stray text around the sentinel -> still dropped (containment).
    assert cleanup_output.is_empty_section("NO_ARTICLE_CONTENT\n\nSkip to main content")


# --- extract_clean_output --------------------------------------------------


def test_extract_clean_output_slices_between_markers() -> None:
    raw = (
        "I don't have any stored instructions for how to clean articles. Could "
        "you point me to the rules?\n\n"
        "<<<AUDICLE_BEGIN>>>\nThe mayor announced the budget today.\n<<<AUDICLE_END>>>\n"
        "Let me know if you want more."
    )
    # Preamble before the markers and trailing slop after are both dropped.
    assert (
        cleanup_output.extract_clean_output(raw)
        == "The mayor announced the budget today."
    )


def test_extract_clean_output_stops_at_first_end_marker() -> None:
    # Model emits the end marker, then trailing slop that repeats the end token.
    # The slice must stop at the FIRST end marker, not the last (rfind would keep
    # the intervening slop).
    raw = (
        "<<<AUDICLE_BEGIN>>>\nThe mayor announced the budget today.\n<<<AUDICLE_END>>>\n"
        "Want me to do another? <<<AUDICLE_END>>>"
    )
    assert (
        cleanup_output.extract_clean_output(raw) == "The mayor announced the budget today."
    )


def test_extract_clean_output_open_marker_only() -> None:
    # A truncated response missing the closing marker keeps everything after the
    # opening marker rather than losing the window.
    raw = "<<<AUDICLE_BEGIN>>>\nThe council met on Tuesday to vote."
    assert (
        cleanup_output.extract_clean_output(raw) == "The council met on Tuesday to vote."
    )


def test_extract_clean_output_no_markers_strips_leading_preamble() -> None:
    raw = (
        "Sure, here is the cleaned article.\n\n"
        "The committee released its findings this morning.\n\n"
        "A second paragraph continues the story."
    )
    out = cleanup_output.extract_clean_output(raw)
    assert out.startswith("The committee released its findings")
    assert "Sure, here is" not in out


def test_extract_clean_output_scrubs_stray_marker_tokens() -> None:
    # A stray marker token with no opening marker is removed (the surrounding
    # spaces stay -- TTS normalization collapses whitespace later).
    raw = "The report <<<AUDICLE_END>>> landed today."
    assert "AUDICLE" not in cleanup_output.extract_clean_output(raw)
    assert cleanup_output.extract_clean_output(raw).startswith("The report")


# --- is_refusal_output -----------------------------------------------------


def test_is_refusal_output_detects_short_assistant_speak() -> None:
    assert cleanup_output.is_refusal_output(
        "I don't have any stored instructions for how to clean articles."
    )
    assert cleanup_output.is_refusal_output("Could you point me to the specific rules?")
    # A long real article that merely opens with "Sure," is not a refusal.
    assert not cleanup_output.is_refusal_output("Sure enough, the bridge held. " * 40)


# --- needs_compliance_retry ------------------------------------------------


def test_needs_compliance_retry_trusts_markers_and_sentinel() -> None:
    # Markers honored -> no retry, even if a preamble was glued on top.
    assert not cleanup_output.needs_compliance_retry(
        "preamble\n<<<AUDICLE_BEGIN>>>\nbody\n<<<AUDICLE_END>>>", "body"
    )
    # Explicit sentinel is a valid "boilerplate only" answer -> no retry.
    assert not cleanup_output.needs_compliance_retry("NO_ARTICLE_CONTENT", "")
    # Bare conversational refusal (no markers, no sentinel) -> retry.
    assert cleanup_output.needs_compliance_retry(
        "I don't have any stored instructions.", "I don't have any stored instructions."
    )


def test_ascii_punctuation_rewrites_ai_tell_characters() -> None:
    # Escapes rather than literal characters so the test file itself stays
    # clean under RUF001; the decoded string carries the real dashes/quotes.
    sample = (
        "the Study \u2014 a previously opaque model \u2014 shows 3.8\u20134 GW; "
        "prices of $270\u2013333 \u2014 yet \u201Cquoted\u201D text\u2026 \U0001F600"
    )
    out = cleanup_output.ascii_punctuation(sample)
    assert "\u2014" not in out and "\u2013" not in out
    assert "3.8-4" in out and "$270-333" in out
    assert '"quoted"' in out and "..." in out
    assert "\U0001F600" not in out
    assert "the Study, a previously opaque model, shows" in out


def test_ascii_punctuation_keeps_accented_letters() -> None:
    assert cleanup_output.ascii_punctuation("Ren\u00e9e Nu\u00f1ez\u2019s caf\u00e9") == (
        "Ren\u00e9e Nu\u00f1ez's caf\u00e9"
    )


def test_extract_keeps_full_section_followed_by_sentinel() -> None:
    body = "The committee met on Tuesday and voted on the measure. " * 20
    raw = f"{cleanup_output.BEGIN_MARKER}\n{body}\n{cleanup_output.EMPTY_SECTION_SENTINEL}"
    part = cleanup_output.extract_clean_output(raw)
    assert part == body.strip()
    assert not cleanup_output.is_empty_section(part)
    bold = f"{raw[: -len(cleanup_output.EMPTY_SECTION_SENTINEL)]}\n**{cleanup_output.EMPTY_SECTION_SENTINEL}**."
    assert cleanup_output.extract_clean_output(bold) == body.strip()
    quoted = body + '"The meeting is over."'
    assert cleanup_output.extract_clean_output(
        f"{quoted}\n**{cleanup_output.EMPTY_SECTION_SENTINEL}**"
    ) == quoted


def test_extract_leaves_sentinel_with_short_or_trailing_prose() -> None:
    short = f"{cleanup_output.BEGIN_MARKER}\nSkip to main content\n{cleanup_output.EMPTY_SECTION_SENTINEL}"
    assert cleanup_output.is_empty_section(cleanup_output.extract_clean_output(short))
    leading = f"{cleanup_output.EMPTY_SECTION_SENTINEL}\n\n" + "Subscribe to our newsletter today. " * 30
    assert cleanup_output.is_empty_section(cleanup_output.extract_clean_output(leading))

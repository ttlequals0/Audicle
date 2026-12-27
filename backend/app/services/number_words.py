"""English number-word vocabulary shared by narration and ASR normalization."""

# Self-contained integer-to-words (num2words is LGPL, outside the project's
# license allow-list). Covers up to quintillions; beyond the scale table callers
# fall back to digit-by-digit, which is never wrong.
ONES = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)
TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
SCALES = ("", "thousand", "million", "billion", "trillion", "quadrillion", "quintillion")

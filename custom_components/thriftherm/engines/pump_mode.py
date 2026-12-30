"""The pump mode of a Vaillant boiler (d.18) as ebusd names it.

0 post_run: the pump runs with the burner plus overrun. 1 permanent (some definition files say "comfort"): it runs
while heating is released. 2 winter and 3 eco exist on some boilers only.

No Home Assistant imports.
"""

from __future__ import annotations

import json
from typing import Final

POST_RUN: Final = "post_run"
PERMANENT: Final = "permanent"
NUMBERS: Final[dict[str, int]] = {POST_RUN: 0, PERMANENT: 1, "winter": 2, "eco": 3}
OFFERED: Final = (POST_RUN, PERMANENT)  # what can be chosen; another value in force is only shown
_NAMES: Final = {number: name for name, number in NUMBERS.items()}
_ALIASES: Final = {"comfort": PERMANENT}


def parse(payload: str) -> str | None:
    """The mode in a payload of ebusd: a name of NUMBERS, the bare number of one not listed, None without a value.

    Plain `post_run` or `value=post_run`, with --mqttverbose followed by the field's comment in [], with --mqttjson
    `{"value": {"value": "post_run"}}`, with --mqttjson=short `{"0": "post_run"}`: the field is named by its position
    there.
    """
    text = payload.strip()
    if text.startswith("{"):
        try:
            fields = json.loads(text)
        except ValueError:
            return None
        if not isinstance(fields, dict) or len(fields) != 1:
            return None
        value = next(iter(fields.values()))
        if isinstance(value, dict):
            value = value.get("value")
        if value is None or isinstance(value, bool):
            return None
        text = str(value).strip()
    else:
        text = text.partition(" [")[0]  # the comment may hold a "=" of its own
        if "=" in text:
            text = text.partition("=")[2].strip()
    word = text.lower().replace(" ", "_")  # older definition files say "post run"
    if word.isdecimal():
        return _NAMES.get(int(word), str(int(word)))
    word = _ALIASES.get(word, word)
    return word if word in NUMBERS else None


def shown_number(mode: str) -> str:
    """The number the boiler's own display shows for a mode."""
    return str(NUMBERS.get(mode, mode))

"""Temporary passwords: two random words and a two-digit number, such as mango-river-42.

words.txt is the "EFF Short Wordlist 1" by the Electronic Frontier Foundation, licensed CC BY
(https://www.eff.org/dice), from https://www.eff.org/files/2016/09/08/eff_short_wordlist_1.txt.
Changes: the dice numbers are removed, and "yo-yo" is left out because its hyphen is the
password's separator.
"""

import secrets
from importlib.resources import files

TEMPORARY_PASSWORD_DAYS = 7
WORDS = tuple(files("openflow.core").joinpath("words.txt").read_text(encoding="utf-8").split())


def new_temporary_password() -> str:
    """A password that is easy to pass on, with over 100 million combinations."""
    number = 10 + secrets.randbelow(90)
    return f"{secrets.choice(WORDS)}-{secrets.choice(WORDS)}-{number}"

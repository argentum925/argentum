#!/usr/bin/env python3
#
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
#
# A translated GUI string must name argentum, and no other chain.
#
# Where the English source is chain-neutral ("Send Coins"), a translator is free
# to write the chain's name in their own language. Such a string survives a
# rename of the sources untouched -- nothing about it changed -- so it keeps
# whatever name it was written with, and the GUI shows that name.
#
# Only LIVE translations can reach a user: Qt looks a translation up by the pair
# (context, source string), so a translation whose source no longer exists in the
# tree is never displayed. The English catalogue is regenerated from the sources,
# so it is the authority for which sources exist. Checking the live set keeps this
# lint aimed at what ships, and leaves the (large) set of translations already
# invalidated by the rename to the next re-translation round.
#
# "Bitcoin" is deliberately not checked: it appears legitimately in argentum's own
# strings (BIP names, "Partially Signed Bitcoin Transactions").

import re
import sys
from pathlib import Path

LOCALE_DIR = Path(__file__).resolve().parents[2] / "src" / "qt" / "locale"
SOURCE_OF_TRUTH = "digibyte_en.ts"
FOREIGN_CHAIN = re.compile(r"digi ?bytes?", re.IGNORECASE)
PAIR = re.compile(r"<source>([^<]*)</source>\s*<translation[^>]*>([^<]*)</translation>")


def read(path):
    return path.read_text(encoding="utf-8", errors="replace")


def main():
    en = LOCALE_DIR / SOURCE_OF_TRUTH
    if not en.is_file():
        print(f"lint-translation-branding: {en} not found")
        return 1
    live_sources = set(re.findall(r"<source>([^<]*)</source>", read(en)))
    if not live_sources:
        print(f"lint-translation-branding: no sources parsed from {SOURCE_OF_TRUTH}")
        return 1

    violations = []
    for ts in sorted(LOCALE_DIR.glob("*.ts")):
        if ts.name == SOURCE_OF_TRUTH:
            continue
        for source, translation in PAIR.findall(read(ts)):
            if source in live_sources and FOREIGN_CHAIN.search(translation):
                violations.append((ts.name, source, translation))

    if violations:
        print("A displayed translation names another chain:")
        for name, source, translation in violations:
            print(f"  {name}\n    source:    {source}\n    displayed: {translation}")
        print(f"{len(violations)} translated strings name another chain.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

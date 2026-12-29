# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: FTS5 full-text discovery search with porter stemming and BM25 ranking.
# Connections: registry owns the FTS tables, gateway filters results by agent grants.

from __future__ import annotations

import re

# Words that carry no discovery signal. Dropping them keeps BM25 ranking honest.
STOPWORDS = frozenset({
    "a", "an", "and", "are", "by", "can", "do", "for", "get", "how", "i", "in",
    "is", "it", "me", "my", "of", "on", "or", "please", "show", "the", "to",
    "want", "with", "you",
})

_TOKEN = re.compile(r"[a-z0-9]+")


def fts_query(text: str) -> str:
    """Turn plain language into a safe FTS5 MATCH expression.

    Terms are quoted so user input can never inject FTS5 operators, joined
    with OR for recall, and left for BM25 to rank. Porter stemming in the
    index makes "refunding" match "refund".
    """
    terms = [t for t in _TOKEN.findall(text.lower()) if t not in STOPWORDS]
    return " OR ".join(f'"{term}"' for term in terms)

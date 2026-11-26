"""Rank accessible passages using text matches and embedding similarity."""

import math
import re
import struct
from collections import Counter

from . import store
from .ollama import ModelError

TOKEN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
IDENTIFIER = re.compile(r"[a-z]{2,8}(?:-[a-z0-9]+)*-\d+[a-z]?(?:-[a-z0-9]+)*")
STOP = set("a an on the was is were are of in to for from after at it this that and or "
           "according actually what which who how when where did does can could please".split())
SEARCH_LIMIT = 12
SHORTLIST = 3


def terms(text):
    def normalize(term):
        for suffix in ("ation", "ing", "ed", "s"):
            if len(term) > len(suffix) + 3 and term.endswith(suffix):
                return term[:-len(suffix)]
        return term

    tokens = TOKEN.findall(text.casefold())
    return {normalize(token) for token in tokens if token not in STOP and len(token) >= 3}


def ranked_sources(question, role, policy, ollama, mode):
    with store.database() as db:
        rows = [row for row in db.execute(
            """SELECT c.id,c.location,c.text,c.vector,d.id AS document_id,d.name,d.kind,d.collection
               FROM chunks c JOIN documents d ON c.doc=d.id
               WHERE d.status='ready' AND c.model=? AND (d.collection=?)=?""",
            (ollama.embedding, store.DEMO_COLLECTION, mode == "demo"),
        ) if store.role_can_read(policy, role, row["collection"])]
    if not rows:
        return [], 0

    query, = ollama.embed([f"task: search result | query: {question}"])
    query_terms = terms(question)
    identifiers = {token for token in TOKEN.findall(question.casefold()) if IDENTIFIER.fullmatch(token)}
    hits = [query_terms & terms(row["text"]) for row in rows]
    counts = Counter(term for match in hits for term in match)
    weights = {term: math.log1p(len(rows) / (1 + count)) for term, count in counts.items()}
    total_weight = sum(weights.values()) or 1
    sources = []
    for row, matches in zip(rows, hits, strict=True):
        if len(row["vector"]) != 4 * len(query):
            raise ModelError("Stored embedding dimensions differ from the current model. Reindex the affected corpus.")
        vector = struct.unpack(f"<{len(query)}f", row["vector"])
        similarity = math.fsum(value * coordinate for value, coordinate in zip(query, vector))
        keyword_score = math.fsum(weights[term] for term in sorted(matches)) / total_weight
        name_ids = identifiers.intersection(TOKEN.findall(row["name"].casefold()))
        source = {key: row[key] for key in row.keys() if key != "vector"}
        source.update(similarity=round(similarity, 5), keyword_score=round(keyword_score, 5),
                      matched_terms=sorted(matches), exact_record_ids=sorted(name_ids),
                      rank_score=round(0.65 * similarity + 0.35 * keyword_score + 0.4 * bool(name_ids), 5))
        sources.append(source)

    candidates = sorted(sources, key=lambda source: (-source["rank_score"], source["id"]))[:SEARCH_LIMIT]
    shortlisted, seen = [], set()
    for source in candidates:
        if source["document_id"] not in seen:
            shortlisted.append(source)
            seen.add(source["document_id"])
        if len(shortlisted) == SHORTLIST:
            break
    selected = {source["id"] for source in shortlisted}
    shortlist = (shortlisted + [source for source in candidates if source["id"] not in selected])[:SHORTLIST]
    # Keep a second passage from an explicitly named record if it outranks the
    # fallback from another document. The name match alone does not cite a fact.
    if len(name_matches := [source for source in candidates if source["exact_record_ids"]]) > 1:
        preferred = name_matches[:2]
        preferred_ids = {source["id"] for source in preferred}
        shortlist = (preferred + [source for source in shortlist if source["id"] not in preferred_ids])[:SHORTLIST]
    return shortlist, len(rows)

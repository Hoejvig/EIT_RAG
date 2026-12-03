"""Verify explicitly named fields in indexed work-order records."""

import re

from . import store

ASSET = r"[A-Z]{2,8}-\d{2,}(?:-[A-Z0-9]+)+"
PREFIX = r"(?:According to (?:work order )?(?P<record>WO-[\d-]+),\s*)?"
FILTER_QUERY = re.compile(
    PREFIX + r"(?:which filter was|what was the (?:replacement )?filter) "
    r"(?:actually )?installed on (?P<asset>" + ASSET + r")\?", re.I,
)
FLOW_QUERY = re.compile(
    PREFIX + r"What calibrated coolant flow was recorded after the filter change on "
    r"(?P<asset>" + ASSET + r")\?", re.I,
)
EQUIPMENT = re.compile(r'(?:\bEquipment\s+|"asset"\s*:\s*")(' + ASSET + r")\b", re.I)
INSTALLED = re.compile(
    r'\bInstalled filter\s+([A-Z]{2,8}-[0-9][A-Z0-9-]*)\b|'
    r'\b([A-Z]{2,8}-[0-9][A-Z0-9-]*)\s+installed as (?:a\s+)?(?:temporary\s+)?replacement\b', re.I,
)
FLOW_FIELD = re.compile(r"\bCoolant flow\s+FM-\d+\s+(Required field blank|\d+(?:[.,]\d+)?\s*L/min)\b", re.I)


def verify(question, mode, role, policy, embedding):
    match = FILTER_QUERY.fullmatch(question)
    field = "Installed filter"
    if match is None:
        match = FLOW_QUERY.fullmatch(question)
        field = "Coolant flow"
    if match is None or mode != "demo":
        return None
    asset = match["asset"].upper()
    record = (match["record"] or "").upper()

    with store.database() as db:
        rows = [dict(row) for row in db.execute(
            """SELECT c.id,c.location,c.text,d.id AS document_id,d.name,d.kind,d.collection
               FROM chunks c JOIN documents d ON c.doc=d.id
               WHERE d.status='ready' AND c.model=? AND d.kind='Work order' AND d.collection=?
               ORDER BY d.name,c.rowid""", (embedding, store.DEMO_COLLECTION),
        ) if store.role_can_read(policy, role, row["collection"])]

    equipment = {}
    named = set()
    for row in rows:
        equipment.setdefault(row["document_id"], set()).update(
            value.upper() for value in EQUIPMENT.findall(row["text"])
        )
        if record and re.search(r"(?<![A-Z0-9-])" + re.escape(record) + r"(?![A-Z0-9-])",
                                row["name"] + " " + row["text"], re.I):
            named.add(row["document_id"])

    fields = {}
    pattern = INSTALLED if field == "Installed filter" else FLOW_FIELD
    for row in rows:
        doc = row["document_id"]
        if equipment[doc] != {asset} or (record and doc not in named):
            continue
        for found in pattern.finditer(row["text"]):
            value = next(group for group in found.groups() if group is not None)
            fields.setdefault(value.casefold(), (value, row, found[0]))
    if not fields:
        return None
    if len(fields) > 1:
        return {"field": field, "asset": asset, "conflict": True,
                "matches": [{"value": value, "source": source, "quote": quote}
                            for value, source, quote in fields.values()]}
    value, source, quote = next(iter(fields.values()))
    return {"field": field, "asset": asset, "value": value, "source": source, "quote": quote}

"""Fictional work cells and their local maintenance records."""

from . import store


def snapshot(db, asset=""):
    machines = [dict(row) for row in db.execute(
        "SELECT * FROM demo_machines WHERE asset=? OR ?='' ORDER BY asset", (asset, asset),
    )]
    activity = [dict(row) for row in db.execute(
        """SELECT asset,kind,note,created,run FROM demo_activity
           WHERE asset=? OR ?='' ORDER BY rowid DESC LIMIT 12""", (asset, asset),
    )]
    counts = {row["asset"]: row["count"] for row in db.execute(
        """SELECT asset,COUNT(*) AS count FROM tickets
           WHERE asset=? OR ?='' GROUP BY asset""", (asset, asset),
    )}
    for machine in machines:
        machine["tickets"] = counts.get(machine["asset"], 0)
    return {"machines": machines, "activity": activity}


def apply(db, run, intent, asset, summary):
    machine = db.execute("SELECT * FROM demo_machines WHERE asset=?", (asset,)).fetchone()
    if machine is None:
        raise ValueError("Choose a simulated asset: MX-240-A or MX-240-B.")
    if intent == "schedule_inspection":
        db.execute("UPDATE demo_machines SET inspection='Scheduled' WHERE asset=?", (asset,))
        kind = "Inspection scheduled"
    elif intent == "place_quality_hold":
        db.execute("UPDATE demo_machines SET quality='On hold' WHERE asset=?", (asset,))
        kind = "Quality hold recorded"
    elif intent == "start_machine":
        if machine["quality"] == "On hold":
            raise ValueError("This simulated machine has a quality hold. The start action was not applied.")
        db.execute("UPDATE demo_machines SET state='Running' WHERE asset=?", (asset,))
        kind = "Simulated machine started"
    elif intent == "stop_machine":
        db.execute("UPDATE demo_machines SET state='Stopped' WHERE asset=?", (asset,))
        kind = "Simulated machine stopped" if machine["state"] != "Stopped" else "Simulated machine already stopped"
    else:
        kind = "Ticket opened"
    db.execute("INSERT INTO demo_activity(run,asset,kind,note) VALUES(?,?,?,?)",
               (run["id"], asset, kind, summary))
    return {"tool": intent, "asset": asset, "change": kind, "note": summary}


def available_asset(asset):
    with store.database() as db:
        return db.execute("SELECT 1 FROM demo_machines WHERE asset=?", (asset,)).fetchone() is not None

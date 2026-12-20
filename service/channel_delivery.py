"""Durable tenant-specific delivery preferences and signed receipt reconciliation."""

import hashlib
import re
import time

from service.business_operations import connection


def email_opt_out(subject, text):
    """Hold ambiguous mentions for review without permanently blocking a customer."""
    for part in (subject, text):
        if re.search(
            r"(?im)^\s*(?:(?:hi|hello|thanks)[,! ]+)?(?:please\s+)?"
            r"(?:unsubscribe(?: me)?|opt[ -]?out|stop (?:emailing|contacting) me|"
            r"remove me from (?:your |the )?(?:mailing |email )?list|"
            r"do not (?:email|contact) me)(?:[.! ,]*(?:please|thanks|thank you|from (?:your |the )?(?:mailing |email )?list))?[.! ,]*$",
            part,
        ):
            return True
    return False


def contact_key(tenant, channel, address):
    normal = address.strip().lower()
    if channel == "whatsapp":
        normal = normal.removeprefix("whatsapp:").lstrip("+")
    return hashlib.sha256(
        f"contact-v1\0{tenant.casefold()}\0{channel}\0{normal}".encode()
    ).hexdigest()


def held(tenant, channel, address):
    with connection(tenant) as db:
        row = db.execute(
            "SELECT reason FROM channel_address_rules WHERE tenant=? AND channel=? AND contact=?",
            (tenant, channel, contact_key(tenant, channel, address)),
        ).fetchone()
    return row["reason"] if row else ""


def _set(db, tenant, channel, contact, reason, stamp):
    db.execute(
        """INSERT INTO channel_address_rules(tenant,channel,contact,reason,stamp)
        VALUES(?,?,?,?,?) ON CONFLICT(tenant,channel,contact) DO UPDATE SET
        reason=excluded.reason,stamp=excluded.stamp
        WHERE (channel_address_rules.stamp<excluded.stamp OR
               (channel_address_rules.stamp=excluded.stamp AND excluded.reason<>''))
        AND channel_address_rules.reason NOT IN ('complained','bounced','suppressed')""",
        (tenant, channel, contact, reason, stamp),
    )


def preference(tenant, channel, address, *, resume=False, stamp=None):
    if resume and channel != "whatsapp":
        raise ValueError("unsupported_preference")
    with connection(tenant, write=True) as db:
        _set(
            db,
            tenant,
            channel,
            contact_key(tenant, channel, address),
            "" if resume else "opt_out",
            time.time() if stamp is None else stamp,
        )


def remember(db, tenant, channel, receipt, status, stamp, contact=""):
    """Only a match against an authoritative outgoing job can suppress a recipient."""
    db.execute(
        "DELETE FROM channel_feedback WHERE tenant=? AND stamp<?", (tenant, stamp - 14 * 86400)
    )
    db.execute(
        """INSERT INTO channel_feedback(tenant,channel,receipt,status,stamp,contact)
        VALUES(?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
        (tenant, channel, receipt, status, stamp, contact),
    )
    if channel == "email":
        events = {
            r["status"]: r["contact"]
            for r in db.execute(
                "SELECT status,contact FROM channel_feedback WHERE tenant=? AND channel=? AND receipt=?",
                (tenant, channel, receipt),
            ).fetchall()
        }
        for failure in ("complained", "bounced", "suppressed"):
            if failure in events and events.get("bound"):
                _set(db, tenant, channel, events["bound"], failure, stamp)
                break


def bind_email(db, tenant, operation, provider):
    from service.channel_activity import key

    row = db.execute(
        "SELECT source_address FROM business_operations WHERE tenant=? AND id=? AND channel='email'",
        (tenant, operation),
    ).fetchone()
    if row:
        remember(
            db,
            tenant,
            "email",
            key(tenant, "email", provider),
            "bound",
            time.time(),
            contact_key(tenant, "email", row["source_address"]),
        )

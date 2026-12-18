"""Phone: tell a general policy question from a request about one caller's account."""
import re

# Whole-utterance match only. Anything personal, imperative or compound falls through to the team.
_GENERAL = re.compile(
    r"(?:(?:what(?:'s| is)) (?:your|the) (?:refund|returns?|cancellation) policy"
    r"|(?:do|does) (?:you|the (?:business|shop|company|team)) (?:do|offer|give|provide|have) "
    r"(?:any |free |no[- ]obligation )*(?:quotes?|estimates?|refunds?|invoices?))",
    re.I)


def is_general_policy_question(text):
    value = re.sub(r"[’]", "'", text).strip().rstrip('?.!').strip()
    value = re.sub(r"^(?:and |also |sorry,? |so )", '', value, flags=re.I)
    value = re.sub(r"(?: please)$", '', value, flags=re.I)
    return bool(_GENERAL.fullmatch(value))

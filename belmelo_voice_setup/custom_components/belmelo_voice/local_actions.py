"""Recognise fully specified room power requests. Device selection stays on the server."""
import re

# Keep open-ended questions, negations, individual fixtures and multi-step
# requests on Belle's ordinary conversation path. The server must also match
# any spoken room to the paired satellite's currently authorised room.
_ROOM = (r"(?:living room|lounge(?: room)?|family room|sitting room|dining room|"
         r"main bedroom|master bedroom|guest bedroom|bedroom|bathroom|kitchen|"
         r"study|office|hallway|laundry|garage|nursery|playroom|rumpus room)")
_OBJECT = r"(?:(?:the|all the) )?(?:(?P<room>" + _ROOM + r") )?(?P<object>lights|tv|television)"
_PLACE = r"(?: (?:in (?:the (?P<place>" + _ROOM + r")|this room)|here))?"
_VERB = r"(?:(?:can|could|would) you )?(?:please )?(?:turn|switch) "
_POLARITY = r"(?P<desired>on|off)"
_PATTERNS = tuple(re.compile(_VERB + order + r"(?: please)?") for order in (
    _POLARITY + " " + _OBJECT + _PLACE,
    _OBJECT + " " + _POLARITY + _PLACE,
    _OBJECT + _PLACE + " " + _POLARITY,
))


def local_power_intent(text):
    if not isinstance(text, str) or len(text) > 120:
        return None
    phrase = " ".join(text.lower().strip().rstrip(".?!").split())
    for pattern in _PATTERNS:
        match = pattern.fullmatch(phrase)
        if not match:
            continue
        room, place = match.group("room", "place")
        if room and place or "all the" in phrase and match["object"] != "lights":
            return None
        return {"target": "lights" if match["object"] == "lights" else "tv",
                "desired": match["desired"], "room": room or place or ""}
    return None

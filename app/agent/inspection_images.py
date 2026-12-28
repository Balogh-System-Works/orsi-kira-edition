"""The Kira edition has no page inspector, so no run ever carries an inspection image.

The shared engine still asks these questions. The answers are always empty.
"""


def submitted_inspections(messages, pending):
    return {}


def inspection_evidence(calls, deliveries):
    return {}


def inspection_guidance(calls, deliveries):
    return ""


def without_inspection_pixels(messages):
    return list(messages)


def inspection_image_message(tool, result, model, pending=None, *, transcript=None):
    return None

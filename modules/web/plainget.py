"""Answers of the page's server that only read: what the first snapshot leaves out (core/snapcut.py)."""


def schedule_ended(web, handler):
    """Every finished schedule job: the snapshot carries only the newest (core/views.schedule_view, schedule_ended)"""
    import copy
    from core import views
    with handler.reading():   # a copy of its own: the jobs' lists are the reader's, it goes on changing them
        return copy.deepcopy(views.schedule_ended(web.tail.reader.state))


def past_rows(web, handler, name):
    """What /api/history reads of the reader, under one hold of its lock: the session's live feed, the names of its
    conversations and what the delivery records of the page's messages are built from — the page comes from the live
    feed or the journal's archive, and the core keeps a delivered message for a day or so either way. A copy of the
    two maps, not of the records: they are built for the page's rows only. A second hold for a page already built
    could answer 503 under load."""
    from core.history import names
    with handler.reading():
        st = web.tail.reader.state
        live = list(web.tail.reader.timelines.get(name) or [])
        known = {"messages": dict(st["messages"]),   # core/snapcut.records reads these two
                 "sessions": {k: {"inserted_unread": list(s.get("inserted_unread") or ())}
                              for k, s in st["sessions"].items() if s.get("inserted_unread")}}
        return live, names(st, name), known


def past_page(web, page, known):
    """A page of the feed's past (/api/history) as the page reads it: the pictures' sizes, as in /api/timeline, and the
    delivery records of its messages (core/views.Reader.message_records) — the snapshot carries only the newest
    delivered; known — what past_rows took under the reader's lock"""
    from core import snapcut, views
    from modules.web import attach
    found = (known["messages"].get(it.get("id") or "") for it in page["items"] if it.get("kind") == "in")
    return {**page, "items": attach.sized(page["items"], web.shown.servable_many),
            "messages": snapcut.records(known, [m for m in found if m], views.MESSAGE_LABELS)}

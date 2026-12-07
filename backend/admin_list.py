"""The /admins reply, shared by the official and custom bots.

One line per admin: name, @username, and their Telegram admin title (the
"tag" set in the group, e.g. CW or Collab). Owner first. Anonymous admins and
bots are left out: listing an anonymous admin would reveal who they are.
"""
from html import escape


def _name(user):
    full = " ".join(p for p in ((user.first_name or "").strip(), (getattr(user, "last_name", None) or "").strip()) if p)
    return full or (f"@{user.username}" if user.username else str(user.id))


def format_admins(admins, chat_title=None):
    """HTML text for a list of telegram ChatMember admins."""
    people = [a for a in admins
              if not getattr(a.user, "is_bot", False) and not getattr(a, "is_anonymous", False)]
    people.sort(key=lambda a: (a.status != "creator", _name(a.user).lower()))
    head = f"👮 <b>Admins</b> · {len(people)}"
    if chat_title:
        head = f"👮 <b>{escape(chat_title)}</b> · {len(people)} admin{'s' if len(people) != 1 else ''}"
    if not people:
        return head + "\n\nNo admins to show."
    lines = [head, ""]
    for a in people:
        u = a.user
        icon = "👑" if a.status == "creator" else "🛡"
        parts = [f"<b>{escape(_name(u))}</b>"]
        if u.username:
            parts.append(f"@{escape(u.username)}")
        title = (getattr(a, "custom_title", None) or "").strip()
        if title:
            parts.append(f"<code>{escape(title)}</code>")
        elif a.status == "creator":
            parts.append("<i>Owner</i>")
        lines.append(f"{icon} " + " · ".join(parts))
    # Telegram caps a message at 4096 characters; a group can have 50 admins.
    out = "\n".join(lines)
    while len(out) > 4000 and len(lines) > 3:
        lines.pop()
        out = "\n".join(lines) + "\n…"
    return out

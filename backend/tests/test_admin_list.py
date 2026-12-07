from types import SimpleNamespace as NS

from backend.admin_list import format_admins


def _a(uid, first, status="administrator", username=None, title=None, bot=False, anon=False):
    return NS(status=status, custom_title=title, is_anonymous=anon,
              user=NS(id=uid, first_name=first, last_name=None, username=username, is_bot=bot))


def test_owner_first_titles_shown_bots_and_anonymous_hidden():
    out = format_admins([
        _a(2, "Zed", username="zed", title="CW"),
        _a(1, "Ann", status="creator"),
        _a(3, "Helper", bot=True),
        _a(4, "Ghost", anon=True),
    ], "Crypto <Hub>")
    lines = out.splitlines()
    assert lines[0] == "👮 <b>Crypto &lt;Hub&gt;</b> · 2 admins"
    assert lines[2].startswith("👑 <b>Ann</b>") and "<i>Owner</i>" in lines[2]
    assert lines[3] == "🛡 <b>Zed</b> · @zed · <code>CW</code>"
    assert "Helper" not in out and "Ghost" not in out


def test_long_lists_fit_in_one_telegram_message():
    out = format_admins([_a(i, "N" * 60, username="u" * 30, title="T" * 16) for i in range(50)])
    assert len(out) <= 4096 and out.endswith("…")

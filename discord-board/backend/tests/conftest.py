import pytest


@pytest.fixture(autouse=True)
def _no_live_signin_flag_lookup():
    """account_link.signin_flag_on() asks Telegizer over HTTP; tests treat the switch as on
    unless they reset the cache themselves."""
    import account_link
    saved = list(account_link._signin_flag)
    account_link._signin_flag[0], account_link._signin_flag[1] = float("inf"), True
    yield
    account_link._signin_flag[0], account_link._signin_flag[1] = saved


@pytest.fixture(autouse=True)
def _fresh_settings_scan_cache():
    """settings_scan keeps a process-wide cache; start every test without it."""
    import settings_scan
    settings_scan.invalidate()
    yield
    settings_scan.invalidate()


@pytest.fixture(autouse=True)
def _fresh_work_pulse():
    """work_pulse keeps a process-wide answer for a few seconds; start every test without it."""
    import work_pulse
    work_pulse.reset()
    yield
    work_pulse.reset()

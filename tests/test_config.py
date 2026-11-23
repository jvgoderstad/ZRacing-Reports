from datetime import timedelta

from zracing.config import Config


def test_defaults_need_no_environment(monkeypatch):
    for name in ("SUPABASE_URL", "RECHECK_OFFSETS_HOURS", "DIGEST_WEEKDAY"):
        monkeypatch.delenv(name, raising=False)
    config = Config.from_env()
    assert config.recheck_offsets == (timedelta(hours=2), timedelta(hours=8), timedelta(hours=24))
    assert config.digest_weekday == 0


def test_each_field_reads_its_own_variable(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", " https://x.supabase.co ")
    monkeypatch.setenv("REQUEST_DELAY_S", "3.5")
    monkeypatch.setenv("BACKFILL_WINDOW_HOURS", "12")
    monkeypatch.setenv("RECHECK_OFFSETS_HOURS", "1,4")
    monkeypatch.setenv("DIGEST_WEEKDAY", "-1")
    config = Config.from_env()
    assert config.supabase_url == "https://x.supabase.co"
    assert config.request_delay_s == 3.5
    assert config.backfill_window_hours == 12
    assert config.recheck_offsets == (timedelta(hours=1), timedelta(hours=4))
    assert config.digest_weekday == -1


def test_blank_variables_keep_the_default(monkeypatch):
    monkeypatch.setenv("POLL_INTERVAL_MINUTES", "")
    assert Config.from_env().poll_interval_minutes == 60


def test_missing_names_what_is_unset():
    config = Config(supabase_url="https://x.supabase.co")
    assert config.missing("supabase_url", "supabase_key") == ["SUPABASE_KEY"]

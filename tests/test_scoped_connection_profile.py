"""Pure test for profiling classification/aggregation; no database required."""
from pathlib import Path
import importlib.util

path = Path(__file__).resolve().parents[1] / "scripts" / "scoped_connection_profile.py"
spec = importlib.util.spec_from_file_location("scoped_connection_profile", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_profile_records_only_aggregate_timing_and_counts():
    times = iter([0, 2_000_000, 3_000_000, 7_000_000, 9_000_000, 12_000_000])
    profile = module.ScopedConnectionProfile(lambda: next(times))
    profile.begin()
    profile.checkout()
    sql = "WITH scoped AS MATERIALIZED (SELECT private_fixture)"
    profile.before_cursor(None, None, sql, {"private_fixture": "never retain"}, None, False)
    profile.after_cursor(None, None, sql, {}, None, False)
    profile.checkin()
    result = profile.finish()
    assert result["start_to_checkout"] == 2
    assert result["connection_residence"] == 7
    assert result["cursor_rank"] == 4
    assert result["connection_residual"] == 3
    assert result["checkin_to_return"] == 3
    report = profile.report(lambda values: values)
    assert report["cursor_call_counts"]["rank"] == [1]
    assert "private_fixture" not in repr(report)


def test_profile_rejects_incomplete_event_sequence():
    profile = module.ScopedConnectionProfile(lambda: 0)
    profile.begin()
    try:
        profile.finish()
    except ValueError:
        return
    raise AssertionError("Incomplete profile was accepted")

def test_combined_read_binding_timeout_has_distinct_cursor_phase():
    profile = module.ScopedConnectionProfile
    assert profile._phase("WITH binding AS MATERIALIZED (SELECT fixture)") == "binding_timeout"
    assert profile._phase("SELECT pg_catalog.current_schema()") == "binding"
    assert profile._phase("SELECT pg_catalog.set_config('statement_timeout','10000',true)") == "timeout"

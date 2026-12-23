"""Offline SQL inventory boundaries for both storage layouts."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from diamond_mcp.service import DiscoveryService


@pytest.mark.parametrize("modern", [False, True], ids=["legacy", "catalog"])
@pytest.mark.parametrize("count", [0, 2, 3, 4])
def test_inventory_only_offers_a_page_if_another_row_exists(modern, count):
    records = [{"evidence": {"file": "sample.sql", "line": i + 1}} for i in range(count)]
    units = [
        {"id": str(i), "language": "SQL", "analysis": row, **row["evidence"]}
        for i, row in enumerate(records)
    ]

    def page(project, app, job, kind, limit, offset):
        assert (project, app, job, kind) == ("p", "a", "j", "sql")
        return units[offset:offset + limit]

    service = SimpleNamespace(
        ready=Mock(),
        is_new=lambda *args: modern,
        store=SimpleNamespace(get=lambda *args: {"sql": records}),
        catalog=SimpleNamespace(unit_page=page),
    )
    lines = []
    for offset in (0, 2):
        result = DiscoveryService.sql_inventory(service, None, "p", "a", "j", limit=2, offset=offset)
        lines.extend(row["line"] for row in result["queries"])
        assert result["next_offset"] == (offset + 2 if count > offset + 2 else None)
        if result["next_offset"] is None:
            break
    assert lines == list(range(1, count + 1))


@pytest.mark.parametrize("error", [KeyError("missing analysis"), ValueError("not published")])
def test_inventory_checks_analysis_before_reading_rows(error):
    service = SimpleNamespace(ready=Mock(side_effect=error), is_new=Mock())
    with pytest.raises(type(error)) as exc:
        DiscoveryService.sql_inventory(service, None, "p", "a", "j")
    assert exc.value is error
    service.is_new.assert_not_called()

from pathlib import Path

import pytest
import yaml


@pytest.mark.parametrize("role", ["api", "worker"])
def test_production_compose_bounds_application_resources(role):
    compose_path = Path(__file__).resolve().parents[1] / "infrastructure/compose.production.yaml"
    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    service = compose["services"][role]

    assert service["mem_limit"] == "4g"
    assert service["pids_limit"] == 256
    assert service["tmpfs"] == ["/tmp:size=134217728,mode=1777"]
    assert service["environment"]["DIAMOND_MAX_ACTIVE_ANALYSES"] == "8"
    assert service["environment"]["DIAMOND_MIN_FREE_BYTES"] == "1073741824"

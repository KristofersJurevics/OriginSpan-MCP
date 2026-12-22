import hashlib
import importlib.util
import io
from pathlib import Path

import pytest

path = Path(__file__).resolve().parents[1] / "scripts" / "qualify_installed_package.py"
spec = importlib.util.spec_from_file_location("qualify_installed_package", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.url = url

    def geturl(self):
        return self.url


def test_bootstrap_fetch_verifies_bytes_before_writing_and_pins_local_offline_install(tmp_path, monkeypatch):
    assert module.PINNED_PIP_VERSION == "26.3.1"
    assert module.PINNED_PIP_SHA256 == "5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"
    fixture = b"wheel fixture"
    digest = hashlib.sha256(fixture).hexdigest()
    monkeypatch.setattr(module, "PINNED_PIP_SHA256", digest)
    def opener(request, timeout):
        assert request.full_url == module.PINNED_PIP_URL
        return Response(fixture, request.full_url)
    wheel, requirements = module.fetch_pinned_pip(tmp_path, opener=opener)
    assert wheel.read_bytes() == fixture
    assert requirements.read_text() == f"pip==26.3.1 --hash=sha256:{digest}\n"
    calls = []
    monkeypatch.setattr(module, "run", lambda args, **kwargs: calls.append(args))
    module.pin_pip("isolated-python", wheel=wheel, requirements=requirements,
                   report=tmp_path / "bootstrap.json", cwd=tmp_path, env={})
    assert len(calls) == 2
    assert {"--no-index", "--no-deps", "--require-hashes", "--force-reinstall",
            "--only-binary=:all:", "--report"} <= set(calls[0])
    assert "--find-links" in calls[0]
    assert "26.3.1" == calls[1][-1]


@pytest.mark.parametrize("hostile", ["wrong-hash", "redirect"])
def test_bootstrap_download_rejects_before_writing(tmp_path, hostile):
    def opener(request, timeout):
        return Response(b"not the pinned wheel", "https://example.invalid/wheel" if hostile == "redirect" else request.full_url)
    with pytest.raises(ValueError):
        module.fetch_pinned_pip(tmp_path, opener=opener)
    assert not list(tmp_path.iterdir())

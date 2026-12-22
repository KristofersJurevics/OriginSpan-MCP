from html.parser import HTMLParser
from pathlib import Path


class ViewerParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.labels = {}
        self.controls = set()
        self._label_for = None
        self._label_text = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "label" and attributes.get("for"):
            self._label_for = attributes["for"]
            self._label_text = []
        if tag in {"input", "select", "textarea"} and attributes.get("id"):
            self.controls.add(attributes["id"])

    def handle_data(self, data):
        if self._label_for:
            self._label_text.append(data)

    def handle_endtag(self, tag):
        if tag == "label" and self._label_for:
            self.labels[self._label_for] = " ".join(
                "".join(self._label_text).split()
            )
            self._label_for = None
            self._label_text = []


def test_registration_upload_and_search_fields_have_accessible_names():
    root = Path(__file__).resolve().parents[1]
    page = (root / "src/diamond_mcp/viewer/index.html").read_text(encoding="utf-8")
    parser = ViewerParser()
    parser.feed(page)

    expected = {
        "appname": "Application name",
        "localpath": "Local approved folder path",
        "zip": "Application ZIP archive",
        "query": "Evidence search query",
    }
    for control_id, accessible_name in expected.items():
        assert control_id in parser.controls
        assert parser.labels[control_id] == accessible_name

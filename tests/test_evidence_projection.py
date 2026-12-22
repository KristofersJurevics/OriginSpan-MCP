"""Synthetic metadata projection tests; all token-shaped values are invented."""
import json
from types import MethodType, SimpleNamespace

from diamond_mcp.corpus import build_corpus
from diamond_mcp.engine import Engine
from diamond_mcp.evidence_projection import public_evidence, minimize_index_evidence
from diamond_mcp.pipeline import parse_file
from diamond_mcp.service import DiscoveryService

TOKEN_A = "ghp_" + "A" * 32
TOKEN_B = "ghp_" + "B" * 32


def item():
    return dict(
        id="ev-fixture", name="Contract", kind="compiler_definition",
        file="fixture.scip", line=1, end_line=1, analysis_id="fixture-analysis",
        description="Documentation " + TOKEN_A,
        entity="ContractTable", data_type=["string", "null"],
        compiler_symbol="scip fixture " + TOKEN_A + "/Contract#",
        supplied_location={"file":"fixture.py","line":5,
                           "range":{"start":{"line":4,"character":0},"end":{"line":4,"character":8}},
                           "opaque":TOKEN_B},
        search_text="Unreturned " + TOKEN_A, vector=[1.0, 2.0],
        source_node=TOKEN_B, raw_payload={"credential":TOKEN_B}, excerpt=TOKEN_B,
        terms=["normal", TOKEN_A, {"private":TOKEN_B}],
    )


def assert_no_token(value):
    encoded=json.dumps(value)
    for token in (TOKEN_A,TOKEN_B,"A"*32,"B"*32):
        assert token not in encoded


def test_public_metadata_allowlist_and_minimized_internal_index():
    raw=item()
    projected=public_evidence(raw)
    assert_no_token(projected)
    assert projected["id"]=="ev-fixture" and projected["name"]=="Contract"
    assert projected["entity"]=="ContractTable" and projected["data_type"]==["string","null"]
    assert projected["supplied_location"]["file"]=="fixture.py"
    assert projected["supplied_location"]["range"]["end"]["character"]==8
    for key in ("source_node","search_text","vector","raw_payload","excerpt"):
        assert key not in projected
    assert raw["search_text"].endswith(TOKEN_A)  # projection never mutates stored legacy item
    minimized=minimize_index_evidence(raw)
    assert_no_token(minimized)
    assert "search_text" in minimized and "vector" not in minimized
    assert minimized["file"]==raw["file"]
    assert public_evidence({**raw,"file":"/private/absolute/path"})["location_redacted"]
    assert "uri" not in public_evidence({**raw,"supplied_location":{"uri":"file:///private/machine"}}).get("supplied_location",{})


def test_legacy_new_and_impact_read_boundaries_use_explicit_projection():
    old=SimpleNamespace(app=lambda *args: {"snippets":False})
    assert_no_token(Engine.public_item(old,None,"p","app",item()))
    assert "excerpt" not in Engine.public_item(old,None,"p","app",item())
    fake=SimpleNamespace(
        app=lambda *args: {"snippets":False},
        is_new=lambda *args: True,
        evidence_item=lambda *args: None,
        catalog=SimpleNamespace(neighbors=lambda *args,**kwargs: [],
            get_chunks=lambda *args,**kwargs:[item()]),
    )
    fake.public_item=MethodType(DiscoveryService.public_item,fake)
    assert_no_token(fake.public_item(None,"p","app",item()))
    impacted=DiscoveryService.impact(fake,None,"p","app","fixture-analysis","ev-fixture")
    assert impacted["nodes"][0]["id"]=="ev-fixture"
    assert "search_text" not in impacted["nodes"][0]
    assert "vector" not in impacted["nodes"][0]
    assert "excerpt" not in impacted["nodes"][0]
    assert_no_token(impacted)


def test_source_corpus_redacts_before_tokenization_and_alias_build(tmp_path):
    (tmp_path/"fixture.py").write_text(
        f"def lookup():\n    \"\"\"Metadata {TOKEN_A}\"\"\"\n    return {TOKEN_B}\n",encoding="utf-8")
    items,_,_=build_corpus(tmp_path,{"limitations":[],"nodes":[],"edges":[],"sql":[]})
    assert items
    assert_no_token(items)
    assert any(i["name"]=="lookup" and "lookup" in i["search_text"] for i in items)


def _vi(value):
    result=bytearray()
    while value>127:
        result.append((value & 127)|128)
        value>>=7
    result.append(value)
    return bytes(result)


def _blob(n,value):
    value=value.encode() if isinstance(value,str) else value
    return _vi((n<<3)|2)+_vi(len(value))+value


def test_isolated_scip_projection_retains_distinct_symbol_identity(tmp_path):
    # Both symbols collapse to the same safe display name. Their identity and
    # explicit definition/reference relationship must stay distinct.
    a="scip-python pypi fixture 1 "+TOKEN_A+"/Contract#"
    b="scip-python pypi fixture 1 "+TOKEN_B+"/Contract#"
    def occurrence(symbol,definition):
        return _blob(1,b"\x04\x00\x04")+_blob(2,symbol)+_vi(3<<3)+_vi(int(definition))
    def documentation(symbol):
        return _blob(1,symbol)+_blob(3,"Documentation "+TOKEN_A)
    doc=_blob(1,"fixture.py")+b"".join(_blob(2,occurrence(s,is_def)) for s in (a,b) for is_def in (True,False))
    doc+=_blob(2,occurrence(a,True))  # identical duplicate occurrence
    doc+=_blob(3,documentation(a))+_blob(3,documentation(b))
    blob=tmp_path/"fixture.scip"
    blob.write_bytes(_blob(2,doc))
    work=tmp_path/"work";work.mkdir()
    parsed=parse_file(blob,"fixture.scip",work)
    evidence=parsed["evidence"]
    assert len(evidence)==4
    assert len({e["id"] for e in evidence})==4
    assert len({e["name"] for e in evidence})==1
    assert len([edge for edge in parsed["edges"] if edge["type"]=="COMPILER_REFERENCE"])==2
    assert all(e["supplied_location"]=={"file":"fixture.py","line":5} for e in evidence)
    assert all("_symbol_identity" not in e for e in evidence)
    assert_no_token(evidence)

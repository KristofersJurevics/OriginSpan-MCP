"""Synthetic literal-redaction regressions; no private/customer data or live scans."""
import json
from types import SimpleNamespace

from diamond_mcp.pipeline import parse_file, EXTRACTION_VERSION
from diamond_mcp.service import DiscoveryService
from diamond_mcp.sql_intelligence import analyze_sql, metadata_sql, project_sql_analysis


MARKER = "SYNTHETIC_SQL_LITERAL_SENTINEL_014"
NUMBER = "987654321"


def test_sql_ast_metadata_keeps_lineage_not_literals():
    sql = f"""SELECT name || '{MARKER}' AS label, amount + {NUMBER} AS adjusted
              FROM account /* {MARKER} */
              WHERE code = '{MARKER}' AND amount > {NUMBER}"""
    result = analyze_sql(sql)
    assert result["metadata_projection"] == "literal-redacted-1"
    assert MARKER not in json.dumps(result)
    assert NUMBER not in json.dumps(result)
    assert MARKER not in metadata_sql(sql)
    assert "account" in result["tables"]
    assert {"label", "adjusted"} <= set(result["outputs"])
    assert any("code" in str(entry["fields"]) for entry in result["predicate_dependencies"])
    assert any("name" in str(row["sources"]) for row in result["value_lineage"])
    assert result["metadata_statements"] and result["metadata_statements"][0] != sql


def test_sql_special_literals_and_unnamed_projection_are_not_labels():
    sql = f"SELECT '{MARKER}', E'{MARKER}' AS text_value, 987654321 AS count_value"
    result = analyze_sql(sql)
    assert MARKER not in json.dumps(result)
    assert NUMBER not in json.dumps(result)
    assert "text_value" in result["outputs"]
    assert "count_value" in result["outputs"]
    assert "projection_1" in result["outputs"]


def test_sql_unparseable_diagnostic_drops_source():
    raw = f"SELECT FROM WHERE '{MARKER}"
    result = analyze_sql(raw)
    assert MARKER not in json.dumps(result)
    assert metadata_sql(raw) is None
    assert result["status"] == "unsupported"


def test_sql_legacy_projection_reanalyzes_only_metadata():
    legacy = {
        "dialect": "postgres",
        "metadata_statements": [f"SELECT name AS label FROM account WHERE code='{MARKER}'"],
        "original_expression": MARKER,
        "outputs": [MARKER],
        "conditions": [{"expression": MARKER}],
        "value_lineage": [{"output": MARKER, "transformation": MARKER}],
        "predicate_dependencies": [{"expression": MARKER}],
        "limitations": [MARKER],
    }
    safe = project_sql_analysis(legacy)
    assert MARKER not in json.dumps(safe)
    assert "account" in safe["tables"]
    assert any("code" in str(row["fields"]) for row in safe["predicate_dependencies"])
    assert "Historical SQL" in " ".join(safe["limitations"])
    assert MARKER not in json.dumps(project_sql_analysis({"original_expression": MARKER}))


def test_sql_pipeline_cache_projection_and_public_inventory(tmp_path):
    blob = tmp_path / "input.sql"
    work = tmp_path / "parser-work"
    work.mkdir()
    blob.write_text(f"SELECT name || '{MARKER}' AS label FROM account WHERE code='{MARKER}'", encoding="utf-8")
    result = parse_file(blob, "fixture.sql", work)
    assert EXTRACTION_VERSION.endswith("sql-metadata")
    assert result["sql"]
    assert MARKER not in json.dumps(result["sql"])

    legacy = {
        "dialect": "postgres",
        "metadata_statements": [f"SELECT name AS label FROM account WHERE code='{MARKER}'"],
        "value_lineage": [{"output": MARKER, "transformation": MARKER}],
        "predicate_dependencies": [{"expression": MARKER}],
        "limitations": [MARKER],
        "evidence": {"file": "fixture.sql", "line": 1},
    }
    fake = SimpleNamespace(
        ready=lambda *args: None,
        is_new=lambda *args: False,
        store=SimpleNamespace(get=lambda *args: {"sql": [legacy]}),
    )
    old = DiscoveryService.sql_inventory(fake, None, "p", "a", "j")
    assert old["queries"][0]["file"] == "fixture.sql"
    assert MARKER not in json.dumps(old)
    fake.is_new = lambda *args: True
    fake.catalog = SimpleNamespace(unit_page=lambda *args: [
        {"id": "synthetic", "file": "fixture.sql", "line": 1, "language": "SQL",
         "metadata_sql": f"SELECT name FROM account WHERE code='{MARKER}'",
         "analysis": legacy},
    ])
    new = DiscoveryService.sql_inventory(fake, None, "p", "a", "j")
    assert MARKER not in json.dumps(new)
    assert new["queries"][0]["metadata_sql"] is not None
    assert "account" in new["queries"][0]["tables"]


def test_schema_wildcard_expansion_preserves_names_and_redacts_unaliased_literals():
    schema = {"person": {"id": "INT", "dob": "DATE"}}
    result = analyze_sql("SELECT * FROM person", schema=schema)
    assert set(result["outputs"]) == {"id", "dob"}
    assert all(row["status"] == "AST_CONFIRMED" for row in result["lineage"])
    mixed = analyze_sql(
        f"SELECT p.*, '{MARKER}', p.dob AS birthday FROM person p", schema=schema
    )
    assert set(mixed["outputs"]) == {"id", "dob", "projection_2", "birthday"}
    assert MARKER not in json.dumps(mixed)
    assert any(row["output"] == "dob" and "person.dob" in row["sources"] for row in mixed["lineage"])


def test_jpql_metadata_round_trip_preserves_static_mapping_without_literals(tmp_path):
    from diamond_mcp.discovery_dossier import resolve_jpql

    blob = tmp_path / "Repo.java"
    work = tmp_path / "parser-work"
    work.mkdir()
    blob.write_text(
        'interface Repo {\n'
        f' @Query("SELECT p FROM Payment p WHERE p.paymentId > ?1 AND p.reference <> \'{MARKER}\'")\n'
        ' List<Payment> find(long after);\n}\n',
        encoding="utf-8",
    )
    parsed = parse_file(blob, "Repo.java", work)
    query = next(item for item in parsed["sql"] if item["language"] == "JPQL")
    assert MARKER not in json.dumps(query)
    facts = [
        dict(kind="orm_column", framework="jpa", entity="Payment", name=name,
             table="PAYMENTS", column=column, file="Payment.java", line=index)
        for index, (name, column) in enumerate(
            [("paymentId", "PAYMENT_ID"), ("reference", "REFERENCE")], 1
        )
    ]
    # Public inventory first reprojects stored metadata; the resolver must
    # consume precisely that dialect's placeholder syntax without raw text.
    resolved = resolve_jpql(metadata_sql(query["metadata_expression"]), facts)
    assert resolved is not None
    assert resolved["resolution"] == "EXPLICIT_JPA_MAPPING"
    assert {"payment_id", "reference"} == set(resolved["analysis"]["outputs"])
    assert MARKER not in json.dumps(resolved)
    assert metadata_sql(resolved["metadata_sql"]) is not None

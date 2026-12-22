"""Synthetic duplicate field fixtures.

The same short field name is declared by clearly different entities. Exact
declaring entity and source evidence must survive, while an unqualified
reference must remain unresolved instead of being assigned by name alone.
"""

from diamond_mcp.discovery_dossier import resolve_jpql
from diamond_mcp.discovery_facts import evidence_for_facts, extract_facts
from diamond_mcp.sql_intelligence import analyze_sql


JAVA_ENTITIES = """@Entity
@Table(name = "ALPHA_RECORDS")
class AlphaRecord {
    @Column(name = "CODE")
    private String code;
}

@Table(name = "BETA_RECORDS")
@Entity
class BetaRecord {
    @Column(name = "CODE")
    private String code;
}
"""


def test_duplicate_java_field_preserves_each_declaring_entity():
    facts = extract_facts(JAVA_ENTITIES, "SyntheticEntities.java")
    columns = [fact for fact in facts if fact["kind"] == "orm_column"]

    assert [
        (fact["name"], fact["entity"], fact["table"], fact["column"], fact["line"])
        for fact in columns
    ] == [
        ("code", "AlphaRecord", "ALPHA_RECORDS", "CODE", 4),
        ("code", "BetaRecord", "BETA_RECORDS", "CODE", 11),
    ]

    evidence = [
        item for item in evidence_for_facts(facts) if item["kind"] == "orm_column"
    ]
    assert [(item["name"], item["entity"], item["file"], item["line"]) for item in evidence] == [
        ("code", "AlphaRecord", "SyntheticEntities.java", 4),
        ("code", "BetaRecord", "SyntheticEntities.java", 11),
    ]
    assert "table=ALPHA_RECORDS" in evidence[0]["description"]
    assert "table=BETA_RECORDS" in evidence[1]["description"]


def test_explicit_entity_query_resolves_without_merging_duplicate_fields():
    facts = extract_facts(JAVA_ENTITIES, "SyntheticEntities.java")

    alpha = resolve_jpql("SELECT a FROM AlphaRecord a WHERE a.code = :code", facts)
    beta = resolve_jpql("SELECT b FROM BetaRecord b WHERE b.code = :code", facts)

    assert alpha is not None
    assert beta is not None
    assert "ALPHA_RECORDS" in alpha["metadata_sql"]
    assert "BETA_RECORDS" not in alpha["metadata_sql"]
    assert "BETA_RECORDS" in beta["metadata_sql"]
    assert "ALPHA_RECORDS" not in beta["metadata_sql"]
    assert alpha["mapping_evidence"] == [
        {"file": "SyntheticEntities.java", "line": 4}
    ]
    assert beta["mapping_evidence"] == [
        {"file": "SyntheticEntities.java", "line": 11}
    ]


def test_ambiguous_python_reference_has_no_fabricated_entity_binding():
    source = """raise RuntimeError("MUST NOT EXECUTE")
alpha = Table("alpha_records", metadata, Column("code", String))
beta = Table("beta_records", metadata, Column("code", String))

def read_code(values):
    return values["code"]
"""
    facts = extract_facts(source, "synthetic_records.py")
    columns = [fact for fact in facts if fact["kind"] == "orm_column"]
    usage = [fact for fact in facts if fact["kind"] == "field_usage"]

    assert [(fact["name"], fact["table"], fact["binding"], fact["line"]) for fact in columns] == [
        ("code", "alpha_records", "alpha", 2),
        ("code", "beta_records", "beta", 3),
    ]
    assert len(usage) == 1
    assert usage[0]["name"] == "code"
    assert usage[0]["line"] == 6
    assert "entity" not in usage[0]
    assert "table" not in usage[0]
    assert "binding" not in usage[0]


def test_ambiguous_sql_reference_remains_unresolved():
    analysis = analyze_sql(
        """
        CREATE TABLE alpha_records (code TEXT);
        CREATE TABLE beta_records (code TEXT);
        SELECT code
        FROM alpha_records
        JOIN beta_records
          ON alpha_records.code = beta_records.code;
        """
    )

    assert analysis["schema_fields"] == [
        {"table": "alpha_records", "name": "code", "data_type": "TEXT"},
        {"table": "beta_records", "name": "code", "data_type": "TEXT"},
    ]
    assert len(analysis["lineage"]) == 1
    assert analysis["lineage"][0]["output"] == "code"
    assert analysis["lineage"][0]["status"] == "UNRESOLVED"
    assert not any(
        "alpha_records" in source or "beta_records" in source
        for source in analysis["lineage"][0]["sources"]
    )
    assert any(
        "no physical source is guessed" in limitation
        for limitation in analysis["limitations"]
    )

"""Deterministic SQL AST inventory and conservative, scope-aware projection lineage."""
from __future__ import annotations

from typing import Any
import logging

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError, ErrorLevel
from sqlglot.lineage import lineage
from sqlglot.optimizer.qualify import qualify

# SQLGlot fallback warnings can contain full source statements. Diagnostics go
# through bounded result limitations instead of dumping source to stderr/logs.
logging.getLogger("sqlglot").setLevel(logging.CRITICAL + 1)

# Stored SQL projections are metadata, not a copy of customer literals.
SQL_METADATA_VERSION = "literal-redacted-1"
MAX_SQL_BYTES = 2_000_000
_LITERAL_NODES = tuple(cls for name in (
    "Literal", "RawString", "ByteString", "HexString", "BitString",
    "National", "UnicodeString", "JSONPath",
) if isinstance(cls := getattr(exp, name, None), type))


def _metadata_expression(expression: exp.Expression, dialect: str) -> str | None:
    """Render a copied AST without data literals or comments; no raw fallback."""
    try:
        if any(isinstance(node, exp.Command) for node in expression.walk()):
            return None
        value = expression.copy()
        for node in value.walk():
            # Comments are arbitrary source text, not lineage evidence.
            if node.comments:
                node.comments = []
        def mask(node):
            if isinstance(node, _LITERAL_NODES):
                # Numeric precision/scale/length is declared schema shape,
                # not a row value. String-valued enum/type arguments are masked.
                if (isinstance(node, exp.Literal) and node.is_number
                        and isinstance(node.parent, exp.DataTypeParam)):
                    return node
                return exp.Placeholder()
            return node
        return value.transform(mask).sql(dialect=dialect, comments=False)
    except (SqlglotError, ValueError, TypeError, AttributeError, RecursionError):
        return None


def metadata_sql(sql: str, dialect: str = "postgres") -> str | None:
    """Parse and redact SQL, including legacy metadata. Fail closed for unknown syntax."""
    if not isinstance(sql, str) or len(sql.encode("utf-8", errors="replace")) > MAX_SQL_BYTES:
        return None
    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect, error_level=ErrorLevel.RAISE) if s is not None]
        rendered = [_metadata_expression(s, dialect) for s in statements]
        if not rendered or any(value is None for value in rendered):
            return None
        return ";\n".join(rendered)
    except (SqlglotError, ValueError, TypeError, RecursionError):
        return None


def _empty_projection(dialect):
    return {
        "dialect": dialect, "parser": "sqlglot", "status": "parsed",
        "metadata_projection": SQL_METADATA_VERSION,
        "tables": [], "columns": [], "outputs": [], "lineage": [],
        "conditions": [], "rules": [], "ctes": [], "schema_fields": [], "limitations": [],
        "predicate_dependencies": [], "value_lineage": [], "write_targets": [],
        "parameters": [], "statement_kinds": [], "metadata_statements": [],
    }


def project_sql_analysis(raw: dict) -> dict:
    """Read boundary for persisted source SQL records, including historical caches.

    Old records may contain literal-bearing expressions, result names and
    parser diagnostics. Re-analyze only freshly redacted metadata statements;
    do not forward any historical raw fields. Reindex for exact legacy fidelity.
    Current server-computed metadata projection is already stripped at AST
    generation and uses an explicit allowlist, never a raw original expression.
    """
    if not isinstance(raw, dict):
        raw = {}
    dialect = raw.get("dialect", "postgres")
    if not isinstance(dialect, str) or not dialect.isascii() or not dialect.replace("_","").isalnum() or len(dialect) > 80:
        dialect = "postgres"
    if raw.get("metadata_projection") == SQL_METADATA_VERSION:
        keys = _empty_projection(dialect).keys()
        return {key: raw[key] for key in keys if key in raw}
    statements = raw.get("metadata_statements")
    if (isinstance(statements, list) and len(statements) <= 1000 and all(isinstance(item, str) for item in statements)
            and sum(len(item.encode("utf-8", errors="replace")) for item in statements) <= MAX_SQL_BYTES):
        sanitized = metadata_sql(";\n".join(statements), dialect)
        if sanitized is not None:
            result = analyze_sql(sanitized, dialect)
            result["limitations"].append("Historical SQL projected from redacted metadata; reindex to recover exact source lineage.")
            return result
    result = _empty_projection(dialect)
    result["status"] = "UNRESOLVED" if raw.get("status") == "UNRESOLVED" else "unsupported"
    result["limitations"].append("Stored SQL has no safe metadata projection; reindex or resolve the approved source.")
    return result


def analyze_sql(sql: str, dialect: str = "postgres", schema: dict | None = None) -> dict[str, Any]:
    if len(sql.encode()) > MAX_SQL_BYTES:
        raise ValueError("SQL exceeds the 2 MB analysis limit")
    result: dict[str, Any] = _empty_projection(dialect)
    try:
        statements = sqlglot.parse(sql, read=dialect, error_level=ErrorLevel.RAISE)
    except (SqlglotError, ValueError, RecursionError):
        return {**result, "status": "unsupported", "limitations": ["SQL parse failed; no source text or parser diagnostic disclosed"]}
    tables: set[str] = set()
    columns: set[str] = set()
    for index, statement in enumerate(statements):
        if statement is None:
            continue
        result["statement_kinds"].append(statement.key.upper())
        result["parameters"].extend(sorted({p.sql(dialect=dialect, comments=False) for p in statement.find_all(exp.Placeholder)}))
        if isinstance(statement, exp.Command):
            result["status"] = "partial"
            result["limitations"].append("An unsupported command was not semantically analyzed")
            continue
        metadata = _metadata_expression(statement, dialect)
        if metadata is None:
            result["status"] = "partial"
            result["limitations"].append("Statement has no safe metadata projection")
            continue
        result["metadata_statements"].append(metadata)
        ctes = {cte.alias_or_name for cte in statement.find_all(exp.CTE)}
        result["ctes"].extend(sorted(ctes))
        # A CTE reference is not a physical table. Qualified tables remain physical.
        tables.update(".".join(p for p in [table.catalog, table.db, table.name] if p)
                      for table in statement.find_all(exp.Table)
                      if table.name not in ctes or table.db)
        for column in statement.find_all(exp.Column):
            columns.add(column.sql(dialect=dialect, comments=False))
        for schema_node in statement.find_all(exp.Schema):
            if isinstance(schema_node.this, exp.Table):
                for definition in schema_node.expressions:
                    if isinstance(definition, exp.ColumnDef):
                        result["schema_fields"].append({"table": schema_node.this.name, "name": definition.name,
                            "data_type": _metadata_expression(definition.kind, dialect) if definition.kind else None})
        for predicate_type in (exp.Where, exp.Having, exp.Join, exp.If):
            for condition in statement.find_all(predicate_type):
                expression = condition.args.get("on") if isinstance(condition, exp.Join) else condition.this
                if expression is None:
                    continue
                rendered = _metadata_expression(expression, dialect)
                if rendered is None:
                    result["limitations"].append("Predicate could not be safely rendered")
                    continue
                entry = {"kind": condition.key.upper(), "expression": rendered,
                         "original_expression": rendered, "expression_format": "AST_METADATA",
                         "dependent_fields": sorted({c.sql(dialect=dialect, comments=False) for c in expression.find_all(exp.Column)}),
                         "evidence_status": "AST_CONFIRMED", "interpretation_status": "review_required",
                         "approval_status": "pending", "statement": index}
                result["conditions"].append(entry)
                result["rules"].append(entry)
        query = statement if isinstance(statement, exp.Query) else statement.expression if isinstance(statement,(exp.Insert,exp.Create)) and isinstance(statement.expression,exp.Query) else None
        target_columns=[]
        if isinstance(statement,(exp.Insert,exp.Create,exp.Update,exp.Delete,exp.Merge)):
            target=statement.this.this if isinstance(statement.this,exp.Schema) else statement.this
            if isinstance(target,exp.Table):
                result["write_targets"].append(_metadata_expression(target, dialect) or "[UNRESOLVED METADATA]")
            if isinstance(statement.this,exp.Schema):
                target_columns=[c.name for c in statement.this.expressions]
        if isinstance(statement,exp.Merge):
            result["limitations"].append("MERGE writes identified; branch-specific value lineage requires further resolution")
        queries=[]
        if query is not None:
            queries.append((query,target_columns))
        elif isinstance(statement,exp.Update):
            for assignment in statement.expressions:
                if not isinstance(assignment,exp.EQ) or not isinstance(assignment.this,exp.Column):
                    continue
                projection=exp.select(assignment.expression.copy().as_(assignment.this.name)).from_(statement.this.copy())
                from_clause=statement.args.get("from_")
                if from_clause is not None:
                    projection=projection.join(from_clause.this.copy(),join_type="CROSS")
                if statement.args.get("where"):
                    projection.set("where",statement.args["where"].copy())
                queries.append((projection,[assignment.this.name]))
        for query,target_names in queries:
            source_selections = list(query.selects)
            if schema:
                try:
                    candidate = query.copy()
                    # Give unaliased expressions safe output names before schema
                    # qualification can invent a literal-bearing alias. Wildcards
                    # may expand to multiple columns, so only inspect the
                    # qualified selection list after successful qualification.
                    for position, selection in enumerate(list(candidate.selects)):
                        if not isinstance(selection, (exp.Alias, exp.Column, exp.Star)):
                            selection.replace(selection.copy().as_(f"projection_{position+1}"))
                    query=qualify(candidate,schema=schema,dialect=dialect,validate_qualify_columns=True,quote_identifiers=False,identify=False)
                    source_selections = list(query.selects)
                except (SqlglotError,ValueError):
                    result["limitations"].append("Schema qualification incomplete; raw parser diagnostics withheld")
            for position,output in enumerate(query.named_selects):
                selection = source_selections[position] if position < len(source_selections) else None
                # Unaliased literal/expression names may themselves be data values.
                target_name = (target_names[position] if position < len(target_names)
                    else output if isinstance(selection, (exp.Alias, exp.Column, exp.Star))
                    else f"projection_{position+1}")
                result["outputs"].append(target_name)
                if output == "*":
                    result["limitations"].append("Wildcard requires approved schema metadata for exact expansion")
                    continue
                try:
                    node = lineage(output, query, schema=schema or {}, dialect=dialect)
                    leaves = sorted({
                        ".".join(p for p in [n.expression.catalog, n.expression.db, n.expression.name, sqlglot.parse_one(n.name,into=exp.Column,dialect=dialect).name] if p)
                        if isinstance(n.expression, exp.Table)
                        else "literal" if isinstance(n.expression, _LITERAL_NODES)
                        else "parameter" if isinstance(n.expression, exp.Placeholder)
                        else "unresolved"
                        for n in node.walk() if not n.downstream
                    })
                    unresolved = any(isinstance(n.expression, exp.Placeholder) for n in node.walk()) or any(
                        not isinstance(n.expression, (exp.Table, exp.Literal))
                        for n in node.walk() if not n.downstream
                    )
                    result["lineage"].append({"output": target_name, "sources": leaves,
                                              "status": "UNRESOLVED" if unresolved else "AST_CONFIRMED",
                                              "statement": index, "transformation":(_metadata_expression(node.expression, dialect) or "[UNRESOLVED METADATA]")[:2000]})
                    if unresolved:
                        result["limitations"].append(f"Projection {target_name} includes unresolved or aggregate row-dependency lineage")
                except (SqlglotError, ValueError, KeyError):
                    result["lineage"].append({"output": target_name, "sources": [], "status": "UNRESOLVED",
                                              "reason": "Lineage could not be resolved from the supported AST", "statement": index})
    result["value_lineage"] = result["lineage"]
    result["predicate_dependencies"] = [{"kind": c["kind"], "expression": c["expression"],
        "fields": c["dependent_fields"], "statement": c["statement"]} for c in result["conditions"]
        if c["kind"] in {"WHERE", "HAVING", "JOIN"}]
    result["tables"] = sorted(tables)
    result["columns"] = sorted(columns)
    if any(c for c in result["columns"] if "." not in c):
        result["limitations"].append("Unqualified columns may require schema metadata; no physical source is guessed")
    result["limitations"].append("Static SQL only; runtime-generated SQL and stored-procedure semantics are not resolved")
    return result

"""Catalog schema initialization must not mutate unsupported versions."""
import pytest
from sqlalchemy import create_engine, inspect, select, update

from diamond_mcp.catalog import Catalog, meta, versions


@pytest.mark.parametrize("unsupported", [-1, 0, Catalog.VERSION + 1])
def test_unsupported_schema_is_rejected_before_ddl(unsupported):
    engine = create_engine("sqlite://")
    try:
        # A partial schema reproduces the old bug: create_all would insert
        # every missing catalog table before refusing this version.
        with engine.begin() as conn:
            versions.create(conn)
            conn.execute(versions.insert().values(component="catalog", version=unsupported))
        before = inspect(engine).get_table_names()

        with pytest.raises(ValueError, match="Unsupported catalog migration"):
            Catalog(engine, migrate=True)

        assert inspect(engine).get_table_names() == before
        with engine.connect() as conn:
            assert conn.execute(select(versions.c.version).where(
                versions.c.component == "catalog")).scalar_one() == unsupported
    finally:
        engine.dispose()


def test_fresh_and_current_catalog_migration():
    engine = create_engine("sqlite://")
    try:
        Catalog(engine, migrate=True)
        names = set(inspect(engine).get_table_names())
        assert set(meta.tables).issubset(names)
        assert "d3_fts" in names

        Catalog(engine, migrate=True)
        Catalog(engine, migrate=False)
        assert set(inspect(engine).get_table_names()) == names
    finally:
        engine.dispose()


@pytest.mark.parametrize("previous", [1, 2, 3])
def test_supported_upgrade_preserves_catalog_data(previous):
    engine = create_engine("sqlite://")
    try:
        Catalog(engine, migrate=True)
        with engine.begin() as conn:
            if previous == 1:
                # The v1 layout had no entity column or entity index.
                conn.exec_driver_sql("DROP INDEX d3_entity_idx")
                conn.exec_driver_sql("ALTER TABLE d3_chunks DROP COLUMN entity")
            conn.execute(update(versions).where(versions.c.component == "catalog")
                         .values(version=previous))
            conn.exec_driver_sql(
                "INSERT INTO d3_chunks (project,app,job,id,file,name,alias,kind,body,payload) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("p", "a", "j", "id", "path", "name", "alias", "kind", "body",
                 '{"entity":"example"}'))
        Catalog(engine, migrate=True)
        Catalog(engine, migrate=False)
        with engine.connect() as conn:
            assert conn.execute(select(versions.c.version).where(
                versions.c.component == "catalog")).scalar_one() == Catalog.VERSION
            entity, body = conn.exec_driver_sql("SELECT entity,body FROM d3_chunks").one()
            assert entity == ("example" if previous == 1 else "")
            assert body == "body"
    finally:
        engine.dispose()

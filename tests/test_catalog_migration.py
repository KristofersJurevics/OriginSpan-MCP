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


@pytest.mark.parametrize("shared,migrate", [(False, None), (True, None), (True, True)])
@pytest.mark.parametrize("unsupported", [0, Catalog.VERSION + 1])
def test_service_rejects_unsupported_catalog_before_legacy_ddl(tmp_path, shared, migrate, unsupported):
    from diamond_mcp.engine import Config
    from diamond_mcp.service import DiscoveryService

    url = "sqlite:///" + (tmp_path / "future.sqlite").as_posix()
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            versions.create(conn)
            conn.execute(versions.insert().values(component="catalog", version=unsupported))
            journal = conn.exec_driver_sql("PRAGMA journal_mode").scalar_one()
        config = Config(tmp_path / "state", database_url=url, shared=shared)
        with pytest.raises(ValueError, match="Unsupported catalog migration|Catalog schema version mismatch"):
            DiscoveryService(config, migrate=migrate)
        assert inspect(engine).get_table_names() == ["diamond_schema"]
        with engine.connect() as conn:
            assert conn.execute(select(versions.c.version)).scalar_one() == unsupported
            assert conn.exec_driver_sql("PRAGMA journal_mode").scalar_one() == journal
    finally:
        engine.dispose()


def test_shared_startup_requires_both_schema_components_without_repairing_them(tmp_path):
    from diamond_mcp.engine import Config
    from diamond_mcp.service import DiscoveryService

    url = "sqlite:///" + (tmp_path / "shared.sqlite").as_posix()
    config = Config(tmp_path / "state", database_url=url, shared=True)
    engine = create_engine(url)
    try:
        assert inspect(engine).get_table_names() == []
        with pytest.raises(ValueError, match="Run originspan migrate"):
            DiscoveryService(config)
        assert inspect(engine).get_table_names() == []

        Catalog(engine, migrate=True)
        before = inspect(engine).get_table_names()
        with engine.begin() as conn:
            conn.execute(update(versions).where(versions.c.component == "catalog")
                         .values(version=Catalog.VERSION - 1))
        with pytest.raises(ValueError, match="Catalog schema version mismatch"):
            DiscoveryService(config)
        assert inspect(engine).get_table_names() == before
        with engine.begin() as conn:
            conn.execute(update(versions).where(versions.c.component == "catalog")
                         .values(version=Catalog.VERSION))
        with pytest.raises(ValueError, match="Legacy discovery storage is incomplete"):
            DiscoveryService(config)
        assert inspect(engine).get_table_names() == before
    finally:
        engine.dispose()


def test_migrated_shared_service_opens_and_reads_store_without_startup_ddl(tmp_path):
    from sqlalchemy import event
    from sqlalchemy.engine import Engine as SQLAlchemyEngine
    from diamond_mcp.engine import Config
    from diamond_mcp.service import DiscoveryService

    url = "sqlite:///" + (tmp_path / "migrated.sqlite").as_posix()
    config = Config(tmp_path / "state", database_url=url, shared=True)
    migration = DiscoveryService(config, migrate=True)
    migration.store.put("p", "a", "fixture", "id", {"value": "synthetic"})
    migration.store.engine.dispose()

    statements = []
    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.strip().upper())

    event.listen(SQLAlchemyEngine, "before_cursor_execute", record)
    runtime = None
    try:
        runtime = DiscoveryService(config)
        assert runtime.catalog.engine is runtime.store.engine
        assert runtime.store.get("p", "a", "fixture", "id") == {"value": "synthetic"}
        assert statements
        assert not any(sql.startswith(("CREATE ", "ALTER ", "DROP ", "INSERT ", "UPDATE ",
                                       "DELETE ", "PRAGMA JOURNAL_MODE")) for sql in statements)
    finally:
        event.remove(SQLAlchemyEngine, "before_cursor_execute", record)
        if runtime is not None:
            runtime.store.engine.dispose()

"""Executed only from an isolated installed package environment by CI."""
from __future__ import annotations

import asyncio
import importlib.metadata
import importlib.resources
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import diamond_mcp
from diamond_mcp.chat_output import payload


async def scenario(source, state, env):
    params = StdioServerParameters(
        command=sys.executable, args=["-I", "-m", "diamond_mcp", "serve"], env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {item.name for item in (await session.list_tools()).tools}
            assert {"register_application", "start_analysis", "get_analysis", "search_findings"} <= tools
            async def call(tool, **kwargs):
                return payload(await session.call_tool(tool, {"project_id": "local", **kwargs}))
            register = await call("register_application", name="InstalledFixture", local_path=str(source))
            application = register["data"]["id"]
            job = (await call("start_analysis", application_id=application))["data"]
            async with asyncio.timeout(60):
                while job["status"] not in {"COMPLETED", "FAILED", "PARTIAL", "CANCELLED"}:
                    await asyncio.sleep(.10)
                    job = (await call("get_analysis", application_id=application, analysis_id=job["id"]))["data"]
            assert job["status"] == "COMPLETED", job["status"]
            result = await call("search_findings", application_id=application, analysis_id=job["id"], query="FIND_FIXTURE_TOKEN")
            assert result["data"]["findings"]
            foreign = await session.call_tool("get_complete_discovery", {
                "project_id": "foreign", "application_id": application, "analysis_id": job["id"]})
            assert payload(foreign)["status"] == "DENIED"
            resource = await session.read_resource(f"originspan://local/{application}/{job['id']}/report")
            assert "observed_facts" in str(resource)


def main():
    root = Path(sys.argv[1]).resolve()
    imported = Path(diamond_mcp.__file__).resolve()
    assert imported.is_relative_to(root) and "site-packages" in imported.parts, imported.name
    distribution = importlib.metadata.distribution("originspan-mcp")
    assert distribution.version == diamond_mcp.__version__
    assert Path(distribution.locate_file("")).resolve().is_relative_to(root)
    assert {"originspan", "diamond"} <= {ep.name for ep in distribution.entry_points}
    assert importlib.resources.files("diamond_mcp").joinpath("viewer/index.html").is_file()
    with tempfile.TemporaryDirectory(prefix="originspan-smoke-local-") as directory:
        base = Path(directory)
        source = base / "source"
        state = base / "state"
        source.mkdir()
        (source / "domain.py").write_text("def locate(FIND_FIXTURE_TOKEN): return FIND_FIXTURE_TOKEN\n", encoding="utf-8")
        env = {key: value for key, value in os.environ.items()
               if not key.upper().startswith(("ORIGINSPAN_", "DIAMOND_", "PYTHONPATH", "PYTHONHOME"))}
        env.update(DIAMOND_STATE=str(state), DIAMOND_TRUSTED_ROOTS=str(source),
                   ORIGINSPAN_PGVECTOR="false")
        # Separate fresh state for CLI; no source import or external service.
        subprocess.run([sys.executable, "-I", "-m", "diamond_mcp", "--state", str(base / "cli-state"),
                        "--root", str(source), "applications"], env=env, cwd=base, check=True, timeout=30)
        asyncio.run(scenario(source, state, env))
        print("Installed-only MCP synthetic registration, analysis, retrieval, foreign denial and resource verified")


if __name__ == "__main__":
    main()

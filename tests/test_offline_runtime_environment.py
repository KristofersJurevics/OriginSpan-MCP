"""Synthetic runtime environment boundary; never execute a model or child."""
from collections.abc import Mapping
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import MagicMock, patch

from diamond_mcp.offline import runtime


class SyntheticParent(Mapping):
    def __init__(self):
        self.values = {
            "PATH": "/synthetic/native",
            "SYSTEMROOT": "C:\\SyntheticWindows",
            "WINDIR": "C:\\SyntheticWindows",
            "LANG": "C.UTF-8",
            "CUDA_VISIBLE_DEVICES": "0",
            "DATABASE_URL": "private-fixture",
            "ORIGINSPAN_ACCESS_TOKEN": "private-fixture",
            "DIAMOND_ACCESS_TOKEN": "private-fixture",
            "HF_TOKEN": "private-fixture",
            "AWS_SECRET_ACCESS_KEY": "private-fixture",
            "HTTP_PROXY": "private-fixture",
            "ALL_PROXY": "private-fixture",
            "PYTHONPATH": "private-fixture",
            "LD_PRELOAD": "private-fixture",
            "LD_LIBRARY_PATH": "private-fixture",
            "DYLD_LIBRARY_PATH": "private-fixture",
            "LLAMA_ARG_HOST": "private-fixture",
            "LLAMA_ARG_PORT": "private-fixture",
            "LLAMA_ARG_API_KEY": "private-fixture",
            "HF_HUB_OFFLINE": "0",
            "HOME": "private-fixture",
            "USERPROFILE": "private-fixture",
            "TMPDIR": "private-fixture",
            "XDG_CACHE_HOME": "private-fixture",
        }
        self.accessed = []

    def __getitem__(self, key):
        self.accessed.append(key)
        return self.values[key]

    def __iter__(self):
        raise AssertionError("Ambient environment must never be enumerated")

    def __len__(self):
        raise AssertionError("Ambient environment must never be enumerated")


class RuntimeEnvironmentTest(TestCase):
    def test_only_explicit_process_loader_locale_and_device_values_are_read(self):
        parent = SyntheticParent()
        env = runtime.runtime_environment("/synthetic/private", parent)
        self.assertEqual(env["PATH"], "/synthetic/native")
        self.assertEqual(env["SystemRoot"], "C:\\SyntheticWindows")
        self.assertEqual(env["WINDIR"], "C:\\SyntheticWindows")
        self.assertEqual(env["LANG"], "C.UTF-8")
        self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "0")
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")
        self.assertEqual(env["TRANSFORMERS_OFFLINE"], "1")
        self.assertEqual(env["HF_HUB_DISABLE_TELEMETRY"], "1")
        for name in ("HOME", "USERPROFILE", "TMPDIR", "TEMP", "XDG_CACHE_HOME", "HF_HOME"):
            self.assertEqual(env[name], "/synthetic/private")
        for forbidden in ("DATABASE_URL", "ORIGINSPAN_ACCESS_TOKEN", "DIAMOND_ACCESS_TOKEN",
                          "HF_TOKEN", "AWS_SECRET_ACCESS_KEY", "HTTP_PROXY", "ALL_PROXY",
                          "PYTHONPATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH",
                          "LLAMA_ARG_HOST", "LLAMA_ARG_PORT", "LLAMA_ARG_API_KEY"):
            self.assertNotIn(forbidden, env)
            self.assertNotIn(forbidden, parent.accessed)
        self.assertNotIn("private-fixture", env.values())
        self.assertTrue(set(parent.accessed) <= set(runtime._RUNTIME_ENV_ALLOWLIST) | {"SYSTEMROOT"})

    def test_empty_and_nonportable_null_values_do_not_inherit_or_override(self):
        env = runtime.runtime_environment("/synthetic/private",
            {"PATH": "bad\x00path", "LANG": "", "LC_CTYPE": "C", "HF_HUB_OFFLINE": "0"})
        self.assertNotIn("PATH", env)
        self.assertNotIn("LANG", env)
        self.assertEqual(env["LC_CTYPE"], "C")
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")


class ActualLaunchBoundaryTest(IsolatedAsyncioTestCase):
    async def test_popen_receives_minimal_environment_and_failure_cleans_temp(self):
        # Fake every OS boundary. The deliberate Popen fault prevents any
        # model process, loopback socket, HTTP client or real file write.
        parent = SyntheticParent()
        local_socket = MagicMock()
        local_socket.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 12345)
        credential_dir = MagicMock()
        credential_dir.name = "/synthetic/private"
        profile = {"tier": "laptop", "runtime": {"path": "/synthetic/approved-llama"},
            "model": {"path": "/synthetic/approved-model"},
            "budgets": {"context": 1024, "threads": 1, "gpu_layers": 0}}
        with (
            patch.object(runtime.os, "environ", parent),
            patch.object(runtime.socket, "socket", return_value=local_socket),
            patch.object(runtime.tempfile, "TemporaryDirectory", return_value=credential_dir),
            patch.object(runtime.Path, "write_text"),
            patch.object(runtime.Path, "chmod"),
            patch.object(runtime.secrets, "token_urlsafe", return_value="fixture-key"),
            patch.object(runtime.subprocess, "Popen", side_effect=OSError("fixture launch failure")) as launch,
            patch.object(runtime.httpx, "AsyncClient") as client,
        ):
            with self.assertRaisesRegex(OSError, "fixture launch failure"):
                await runtime.LocalRuntime(profile).__aenter__()
        launch.assert_called_once()
        command = launch.call_args.args[0]
        env = launch.call_args.kwargs["env"]
        self.assertEqual(launch.call_args.kwargs["cwd"], credential_dir.name)
        self.assertEqual(command[0], "/synthetic/approved-llama")
        self.assertEqual(command[command.index("--host") + 1], "127.0.0.1")
        self.assertEqual(command[command.index("--api-key-file") + 1],
            str(runtime.Path(credential_dir.name) / "key"))
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")
        self.assertNotIn("DATABASE_URL", env)
        self.assertNotIn("LLAMA_ARG_HOST", env)
        self.assertNotIn("private-fixture", env.values())
        client.assert_not_called()
        credential_dir.cleanup.assert_called_once()

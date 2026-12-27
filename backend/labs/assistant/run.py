"""Run one selected synthetic profile against a fresh disposable loopback cluster."""

import argparse
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path


def summarize(path, output):
    suite = ET.parse(path).find("testsuite")
    cases = [x.attrib["name"] for x in suite.findall("testcase")]
    totals = {k: int(suite.attrib[k]) for k in ["tests", "errors", "failures", "skipped"]}
    if (
        not cases
        or totals != {"tests": len(cases), "errors": 0, "failures": 0, "skipped": 0}
        or len(set(cases)) != len(cases)
    ):
        raise ValueError("partial run or duplicates")
    with output.open("x") as f:
        json.dump(
            {"summary": totals, "seconds": float(suite.attrib["time"]), "cases": cases},
            f,
            indent=2,
        )
        f.write("\n")
    print(totals)


def main():
    parser = argparse.ArgumentParser()
    for name in ("bindir", "result"):
        parser.add_argument(name, type=Path)
    parser.add_argument(
        "--coverage-file", type=Path, help="append app coverage to an explicit absolute file"
    )
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument(
        "--chain", action="store_true", help="also run the complete Alembic and lifecycle suite"
    )
    profiles.add_argument(
        "--sdk", action="store_true", help="isolated combined MCP, bridge and PostgreSQL profile"
    )
    profiles.add_argument(
        "--focus",
        choices=("storage", "rollover", "process", "search"),
        help="separate disposable lifecycle checks",
    )
    profiles.add_argument("--chromium", type=Path, help="isolated browser with intercepted requests")
    args = parser.parse_args()
    coverage_file = args.coverage_file
    if coverage_file is not None:
        if not coverage_file.is_absolute():
            parser.error("--coverage-file must be absolute")
        coverage_file = coverage_file.resolve()
        if not coverage_file.parent.is_dir() or (
            coverage_file.exists() and not coverage_file.is_file()
        ):
            parser.error("--coverage-file requires an existing parent directory and a file path")
    if args.chromium:
        chrome = args.chromium.resolve(strict=True)
        with chrome.open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() != (
                "78af8b346e62fd075f14f898754c867a217302095cac0efb5560f9307aff3121"
            ):
                raise SystemExit("expected the pinned lab browser")
    if not sys.flags.no_user_site:
        raise SystemExit("run with python -sB in a clean lab virtual environment")
    if os.geteuid() == 0:
        raise SystemExit("use a disposable unprivileged account")
    os.umask(0o077)
    bin = args.bindir.resolve(strict=True)
    backend = Path(__file__).resolve().parents[2]
    module = backend / "labs/assistant/test_assistant_grants_postgres.py"
    if args.focus:
        module = module.with_name(f"test_assistant_{args.focus}_postgres.py")
    if not module.is_file() or args.result.exists():
        raise SystemExit("check lab files and choose a new result file")
    if any(
        p.exists()
        for p in (
            backend / ".env",
            backend.parent / ".env",
            module.parent / "conftest.py",
            module.parent.parent / "conftest.py",
        )
    ):
        raise SystemExit("use a clean checkout without real settings or other fixtures")
    with tempfile.TemporaryDirectory(prefix="grants-") as folder:
        tmp = Path(folder)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {
            "HOME": folder,
            "TMPDIR": folder,
            "PATH": str(bin) + os.pathsep + os.defpath,
            "LANG": "C",
            "PYTHONPATH": str(backend),
            "AI_OFFLINE_MODE": "true",
            "TESTING": "true",
            "METRICS_ENABLED": "false",
            "OTEL_ENABLED": "false",
        }
        if coverage_file is not None:
            env["COVERAGE_FILE"] = str(coverage_file)
        if args.chromium:
            env["PYTHONPATH"] += os.pathsep + str(module.parent)
            env["TL_LAB_CHROME"] = str(chrome)
            module = tmp / "test_consent_chromium.py"
            module.write_bytes(Path(__file__).with_name("browser_lab.py").read_bytes())
        if args.sdk:
            env.update(OTEL_SDK_DISABLED="true", JWT_SECRET_KEY=secrets.token_urlsafe(48))
            env["PYTHONPATH"] += os.pathsep + str(module.parent) + os.pathsep + str(backend.parent / "mcp")
            module = tmp / "test_sdk_lab.py"
            module.write_bytes(Path(__file__).with_name("sdk_lab.py").read_bytes())
        data = tmp / "pg"
        secret = secrets.token_hex(28)

        def run(cmd, timeout=60, *, input=None):
            subprocess.run(cmd, cwd=tmp, env=env, check=True, timeout=timeout, input=input)

        # This Linux-only lab gives initdb an anonymous pipe, never a clear-text
        # password file. The password is absent from argv and startup logs.
        run(
            [
                bin / "initdb",
                "--no-locale",
                "-E",
                "UTF8",
                "-D",
                data,
                "-U",
                "grant_lab",
                "-A",
                "scram-sha-256",
                "--pwfile",
                "/dev/stdin",
            ],
            input=(secret + "\n").encode("ascii"),
        )
        ctl = [bin / "pg_ctl", "-D", data, "-w"]
        try:
            run([*ctl, "-l", tmp / "pg.log", "-o", f"-h 127.0.0.1 -p {port} -k ''", "start"])
            env.update(
                TL_GRANT_LAB_DSN=f"postgresql+asyncpg://grant_lab:{secret}@127.0.0.1:{port}/postgres",
                TL_GRANT_RESTORE_LAB="1",
            )
            run(
                [
                    sys.executable,
                    "-sB",
                    "-m",
                    "pytest",
                    "-q",
                    "--assert=plain",
                    "--tb=no",
                    "--show-capture=no",
                    "--asyncio-mode=auto",
                    "-o",
                    "asyncio_default_fixture_loop_scope=function",
                    "-p",
                    "no:cacheprovider",
                    "--confcutdir",
                    module.parent,
                    "--junitxml",
                    tmp / "suite.xml",
                    *(
                        ["--cov=app", "--cov-append", "--cov-report="]
                        if coverage_file is not None
                        else []
                    ),
                    module,
                    *(
                        [
                            module.with_name("test_assistant_lifecycle_postgres.py"),
                            module.with_name("test_assistant_bridge_postgres.py"),
                            module.with_name("test_assistant_wire_postgres.py"),
                        ]
                        if args.chain
                        else []
                    ),
                ],
                timeout=420,
            )
        finally:
            if (data / "postmaster.pid").exists():
                run([*ctl, "-m", "fast", "stop"])
        summarize(tmp / "suite.xml", args.result)


if __name__ == "__main__":
    main()

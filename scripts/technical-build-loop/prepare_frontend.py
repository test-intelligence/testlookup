"""Install the pinned comparison dependencies on Windows without directory symlinks."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def package_files(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def verify_modules(stage, original, stub):
    records = read_json(stage / "node_modules/.package-lock.json")["packages"]
    missing = [p for p, spec in original.items() if p.startswith("node_modules/")
               and not spec.get("optional") and p not in records]
    if missing:
        raise ValueError(f"Missing required dependencies: {missing}")

    for path, installed in records.items():
        expected = original[path] if path != "node_modules/elkjs" else original["stubs/elkjs"]
        manifest = read_json(stage / path / "package.json")
        if manifest["version"] != expected["version"] or installed["version"] != expected["version"]:
            raise ValueError(f"Version differs from the pinned package at {path}")
        for key in ("resolved", "integrity"):
            if key in expected and installed.get(key) != expected[key]:
                raise ValueError(f"Installed {key} differs from the pinned lockfile at {path}")

    if package_files(stub) != package_files(stage / "node_modules/elkjs"):
        raise ValueError("Packed elkjs stub files differ from the candidate")
    return len(records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True, type=Path, help="Build loop root containing candidate/frontend")
    parser.add_argument("--cache", type=Path, help="Writable npm cache (defaults to npm-cache in the run directory)")
    args = parser.parse_args()
    run = args.run_dir.resolve(strict=True)
    frontend = run / "candidate/frontend"
    destination = frontend / "node_modules"
    if os.path.lexists(destination):
        parser.exit(2, f"{destination} already exists. Run the comparison check to use this installation.\n")

    npm_shim = shutil.which("npm.cmd")
    node = shutil.which("node.exe")
    npm_cli = Path(npm_shim).parent / "node_modules/npm/bin/npm-cli.js" if npm_shim else None
    if not node or not npm_cli or not npm_cli.is_file():
        parser.error("This helper requires the Windows Node.js installation with npm.cmd and npm-cli.js")

    npm = [node, str(npm_cli)]
    cache = (args.cache or run / "npm-cache").resolve()
    options = ["--cache", str(cache), "--logs-dir", str(run / "frontend-install-logs")]
    manifest = read_json(frontend / "package.json")
    lock = read_json(frontend / "package-lock.json")
    records = lock["packages"]
    links = {p: spec.get("resolved") for p, spec in records.items() if spec.get("link")}
    if (lock.get("lockfileVersion") != 3 or links != {"node_modules/elkjs": "stubs/elkjs"}
            or manifest["dependencies"].get("elkjs") != "file:./stubs/elkjs"
            or records[""]["dependencies"].get("elkjs") != manifest["dependencies"]["elkjs"]):
        parser.error("The candidate's lockfile or local package layout changed. Check its install requirements.")
    install_hooks = {"preinstall", "install", "postinstall", "prepublish", "preprepare", "prepare", "postprepare"}
    if install_hooks.intersection(manifest.get("scripts", {})):
        parser.error("The frontend now defines an install hook requiring its source tree")

    stub = frontend / "stubs/elkjs"
    with tempfile.TemporaryDirectory(dir=run, prefix="frontend-install-") as temporary:
        stage = Path(temporary)
        subprocess.run([*npm, "pack", *options, "--ignore-scripts", "--offline", "--pack-destination",
                        str(stage), str(stub)], cwd=frontend, check=True)
        archive, = stage.glob("*.tgz")
        archive_ref = "file:" + archive.name
        integrity = "sha512-" + base64.b64encode(hashlib.sha512(archive.read_bytes()).digest()).decode("ascii")
        manifest["dependencies"]["elkjs"] = archive_ref
        # Read a separate copy for staging so verification uses the original lock.
        staged_lock = read_json(frontend / "package-lock.json")
        staged = staged_lock["packages"]
        staged[""]["dependencies"]["elkjs"] = archive_ref
        staged["node_modules/elkjs"] = {**staged.pop("stubs/elkjs"), "resolved": archive_ref, "integrity": integrity}
        for name, data in (("package.json", manifest), ("package-lock.json", staged_lock)):
            (stage / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        subprocess.run([*npm, "ci", *options, "--prefer-offline", "--include=dev", "--include=optional",
                        "--no-audit", "--no-fund"], cwd=stage, check=True)
        verified = verify_modules(stage, records, stub)
        (stage / "node_modules").rename(destination)
    print(f"Verified {verified} installed lock records and byte equality of the elkjs package in {destination}.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from error

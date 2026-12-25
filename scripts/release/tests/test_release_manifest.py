"""Regression tests for the immutable release-image manifest contract."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import release_manifest as manifests  # noqa: E402


SOURCE_SHA = "a" * 40
DIGESTS = {
    component: format(index, "x") * 64
    for index, component in enumerate(manifests.COMPONENTS, start=1)
}


def image(component: str) -> str:
    return f"{manifests.EXPECTED_SOURCE_NAMES[component]}@sha256:{DIGESTS[component]}"


def valid_manifest() -> dict:
    return manifests.create_manifest(
        source_sha=SOURCE_SHA,
        version="v1.2.3",
        images={component: image(component) for component in manifests.COMPONENTS},
    )


def test_create_and_validate_requires_all_release_components():
    manifest = valid_manifest()

    assert manifests.validate_manifest(manifest, expected_source_sha=SOURCE_SHA) == manifest
    assert list(manifest["images"]) == list(manifests.COMPONENTS)


def test_legacy_application_only_manifest_remains_readable():
    legacy = valid_manifest()
    legacy["schema_version"] = manifests.LEGACY_SCHEMA_VERSION
    legacy["images"] = {
        component: legacy["images"][component]
        for component in manifests.APPLICATION_COMPONENTS
    }

    assert list(manifests.validate_manifest(legacy)["images"]) == list(manifests.APPLICATION_COMPONENTS)


def test_deployment_schema_gate_rejects_legacy_but_keeps_inspection_compatible():
    legacy = valid_manifest()
    legacy["schema_version"] = manifests.LEGACY_SCHEMA_VERSION
    legacy["images"] = {
        component: legacy["images"][component]
        for component in manifests.APPLICATION_COMPONENTS
    }

    inspected = manifests.validate_manifest(legacy)
    with pytest.raises(manifests.ManifestError, match="inspection only.*schema_version 2"):
        manifests.require_schema_version(inspected, manifests.SCHEMA_VERSION)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda manifest: manifest["images"]["backend"].__setitem__("source_ref", "ghcr.io/test-intelligence/testlookup/backend:v1.2.3"), "immutable"),
        (lambda manifest: manifest["images"].pop("mcp"), "exactly"),
        (lambda manifest: manifest["images"]["postgres"].__setitem__("source_ref", image("mongo")), "must lock postgres"),
        (lambda manifest: manifest.__setitem__("source_sha", "A" * 40), "lowercase"),
        (lambda manifest: manifest.__setitem__("surprise", "unreviewed"), "unexpected"),
    ],
)
def test_validate_rejects_mutable_or_incomplete_release_identity(mutate, message):
    manifest = valid_manifest()
    mutate(manifest)

    with pytest.raises(manifests.ManifestError, match=message):
        manifests.validate_manifest(manifest)


def test_materialization_preserves_each_verified_digest_without_a_tag():
    materialized = manifests.materialize_destination_refs(
        valid_manifest(), destination_prefix="us-central1-docker.pkg.dev/example/release"
    )

    expected = {}
    for component in manifests.COMPONENTS:
        if component in manifests.APPLICATION_COMPONENTS:
            path = f"testlookup/{component}"
        else:
            path = manifests.EXPECTED_SOURCE_NAMES[component].rsplit(":", 1)[0]
        expected[component] = f"us-central1-docker.pkg.dev/example/release/{path}@sha256:{DIGESTS[component]}"
    assert materialized["destination_refs"] == expected
    assert all(":v" not in ref for ref in materialized["destination_refs"].values())
    assert manifests.validate_materialized_manifest(
        materialized,
        expected_source_sha=SOURCE_SHA,
        expected_destination_prefix="us-central1-docker.pkg.dev/example/release",
    ) == materialized


def test_materialized_manifest_rejects_a_destination_digest_swap():
    materialized = manifests.materialize_destination_refs(valid_manifest(), destination_prefix="registry.example/release")
    materialized["destination_refs"]["frontend"] = materialized["destination_refs"]["backend"]

    with pytest.raises(manifests.ManifestError, match="does not preserve"):
        manifests.validate_materialized_manifest(materialized)


def test_cli_round_trip_writes_then_validates_then_materializes(tmp_path: Path):
    script = Path(manifests.__file__)
    base = tmp_path / "release.json"
    deployment = tmp_path / "deployment.json"
    create = [
        sys.executable,
        str(script),
        "create",
        "--source-sha",
        SOURCE_SHA,
        "--version",
        "v1.2.3",
        "--output",
        str(base),
    ]
    for component in manifests.COMPONENTS:
        create.extend(("--image", f"{component}={image(component)}"))
    assert subprocess.run(create, check=False, capture_output=True, text=True).returncode == 0
    assert subprocess.run(
        [sys.executable, str(script), "validate", "--manifest", str(base), "--expected-source-sha", SOURCE_SHA],
        check=False,
        capture_output=True,
        text=True,
    ).returncode == 0
    assert subprocess.run(
        [
            sys.executable,
            str(script),
            "materialize",
            "--manifest",
            str(base),
            "--destination-prefix",
            "registry.example/team",
            "--output",
            str(deployment),
        ],
        check=False,
        capture_output=True,
        text=True,
    ).returncode == 0
    written = json.loads(deployment.read_text(encoding="utf-8"))
    assert written["destination_refs"]["mcp"].endswith(f"@sha256:{DIGESTS['mcp']}")


def test_cli_returns_nonzero_when_a_mutable_tag_is_supplied(tmp_path: Path):
    script = Path(manifests.__file__)
    command = [
        sys.executable,
        str(script),
        "create",
        "--source-sha",
        SOURCE_SHA,
        "--version",
        "v1.2.3",
        "--output",
        str(tmp_path / "release.json"),
    ]
    command.extend(("--image", "backend=ghcr.io/test-intelligence/testlookup/backend:v1.2.3"))
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert "immutable" in result.stderr


def test_refs_cli_emits_the_complete_immutable_infrastructure_set(tmp_path: Path):
    manifest = tmp_path / "release.json"
    manifest.write_text(json.dumps(valid_manifest()), encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(Path(manifests.__file__)), "refs", "--manifest", str(manifest),
         "--kind", "infrastructure"],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert result.stdout.splitlines() == [
        f"{component}\t{image(component)}" for component in manifests.INFRASTRUCTURE_COMPONENTS
    ]


def test_refs_cli_ends_its_lines_the_same_way_on_windows(tmp_path: Path, monkeypatch):
    """The deploy scripts read these lines in Bash, which keeps the "\r" that
    Windows adds: every reference but the last then named no existing image."""
    manifest = tmp_path / "release.json"
    manifest.write_text(json.dumps(valid_manifest()), encoding="utf-8")
    written = io.BytesIO()
    windows_stdout = io.TextIOWrapper(written, encoding="utf-8", newline="\r\n")
    monkeypatch.setattr(sys, "stdout", windows_stdout)

    assert manifests.main(["refs", "--manifest", str(manifest), "--kind", "all"]) == 0

    windows_stdout.flush()
    assert written.getvalue().decode() == "".join(
        f"{component}\t{image(component)}\n" for component in manifests.COMPONENTS
    )


def test_refs_cli_materializes_private_registry_digests(tmp_path: Path):
    manifest = tmp_path / "release.json"
    manifest.write_text(json.dumps(valid_manifest()), encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(Path(manifests.__file__)), "refs", "--manifest", str(manifest),
         "--kind", "all", "--destination-prefix", "pull.internal.example/releases"],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    refs = dict(line.split("\t", 1) for line in result.stdout.splitlines())
    assert refs["backend"] == (
        f"pull.internal.example/releases/testlookup/backend@sha256:{DIGESTS['backend']}"
    )
    assert refs["versitygw"] == (
        "pull.internal.example/releases/ghcr.io/versity/versitygw"
        f"@sha256:{DIGESTS['versitygw']}"
    )
    assert all("@sha256:" in ref for ref in refs.values())


# --- The image names another revision locked ---------------------------------
#
# A bundled service image is bumped by changing its name in this module, so a
# build made before the bump records the name its own revision locked. The
# upgrade proof reads that revision's names to validate such an earlier build.

NAMES = dict(manifests.EXPECTED_SOURCE_NAMES)
EARLIER = {**NAMES, "versitygw": "ghcr.io/versity/versitygw:0.0.1-before-the-bump"}


def lock(names: object) -> str:
    return f"EXPECTED_SOURCE_NAMES = {names!r}\n"


def test_this_revisions_own_source_states_the_names_it_locks():
    """If this fails, no later revision can read this one's names, and its builds stop being usable earlier builds."""
    source = Path(manifests.__file__).read_text(encoding="utf-8")

    assert manifests.locked_source_names(source) == manifests.EXPECTED_SOURCE_NAMES


@pytest.mark.parametrize("source", [
    lock(EARLIER),
    "import os\n\nOTHER = 1\n" + lock(EARLIER) + "LATER = 2\n",
    f"EXPECTED_SOURCE_NAMES: dict[str, str] = {EARLIER!r}\n",
])
def test_another_revisions_image_names_are_read_from_its_source(source):
    names = manifests.locked_source_names(source)

    assert names == EARLIER
    assert list(names) == list(manifests.COMPONENTS)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("EXPECTED_SOURCE_NAMES = {", "cannot be read"),
        ("OTHER = 1\n", "exactly once"),
        ("EXPECTED_SOURCE_NAMES: dict[str, str]\n", "exactly once"),
        (lock(NAMES) + lock(EARLIER), "exactly once"),
        ("def names():\n    " + lock(NAMES), "exactly once"),
        ("EXPECTED_SOURCE_NAMES = dict(postgres='postgres:16-alpine')\n", "not a literal"),
        ("EXPECTED_SOURCE_NAMES = __import__('os').environ\n", "not a literal"),
        (lock(sorted(NAMES)), "another set of components"),
        (lock({name: value for name, value in NAMES.items() if name != "chroma"}), "another set of components"),
        (lock({**NAMES, "another": "example.invalid/another:1"}), "another set of components"),
        (lock({**NAMES, "postgres": "postgres:16 alpine"}), "postgres is not an image name"),
        (lock({**NAMES, "postgres": "postgres:16-alpine@sha256:" + "1" * 64}), "postgres is not an image name"),
        (lock({**NAMES, "postgres": " postgres:16-alpine"}), "postgres is not an image name"),
        (lock({**NAMES, "postgres": ""}), "postgres is not an image name"),
        (lock({**NAMES, "postgres": 16}), "postgres is not an image name"),
    ],
)
def test_another_revisions_image_names_are_read_strictly(source, message):
    with pytest.raises(manifests.ManifestError, match=message):
        manifests.locked_source_names(source)


def test_another_revisions_source_is_parsed_and_never_run(tmp_path: Path):
    marker = tmp_path / "ran"
    source = f"open({str(marker)!r}, 'w').close()\n" + lock(EARLIER) + "raise SystemExit(3)\n"

    assert manifests.locked_source_names(source) == EARLIER
    assert not marker.exists()


def test_a_manifest_is_held_to_the_image_names_it_is_given():
    earlier = valid_manifest()
    earlier["images"]["versitygw"] = {"source_ref": f"{EARLIER['versitygw']}@sha256:{DIGESTS['versitygw']}"}

    with pytest.raises(manifests.ManifestError, match="must lock " + NAMES["versitygw"] + "$"):
        manifests.validate_manifest(earlier)
    assert manifests.validate_manifest(earlier, source_names=EARLIER) == earlier
    assert manifests.validate_manifest(earlier, expected_source_sha=SOURCE_SHA, source_names=EARLIER) == earlier
    # The names given replace this revision's; they do not add to them.
    with pytest.raises(manifests.ManifestError, match="must lock " + EARLIER["versitygw"] + "$"):
        manifests.validate_manifest(valid_manifest(), source_names=EARLIER)
    # Every other rule still applies.
    earlier["images"]["backend"]["source_ref"] = "ghcr.io/test-intelligence/testlookup/backend:v1.2.3"
    with pytest.raises(manifests.ManifestError, match="immutable"):
        manifests.validate_manifest(earlier, source_names=EARLIER)

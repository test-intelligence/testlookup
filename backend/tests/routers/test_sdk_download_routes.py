"""Client SDK downloads: public, whole files, and an honest answer when a deployment holds none."""
from __future__ import annotations

import io
import zipfile

import pytest

from app.routers import sdk
from tests.routers.router_app import database, running_app

SDK = "/api/v1/sdk"


@pytest.fixture
async def client(monkeypatch, fake_redis):
    async with database() as sessions, running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
def mounted(monkeypatch, tmp_path):
    """The folder the deployment serves SDKs from."""
    monkeypatch.setattr(sdk, "SDK_BASE_PATH", str(tmp_path))

    def _put(name, content="source"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    return _put


async def _listed(client):
    return {row["lang"]: (row["filename"], row["available"]) for row in (await client.get(SDK)).json()["sdks"]}


def _names(response):
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        return sorted(name.replace("\\", "/") for name in archive.namelist())


@pytest.mark.parametrize("lang,file", [("go", "reporter.go"), ("js", "src/index.ts")])
async def test_a_source_sdk_is_downloaded_as_an_archive_without_local_files(client, mounted, lang, file):
    mounted(f"{lang}/{file}")
    mounted(f"{lang}/.env")

    answer = await client.get(f"{SDK}/{lang}")

    assert answer.status_code == 200
    assert _names(answer) == [f"{lang}/{file}"]
    assert f'filename="testlookup-{lang}-sdk.zip"' in answer.headers["content-disposition"]
    assert "no-store" in answer.headers["cache-control"]
    assert await _listed(client) == {
        "python": ("testlookup-python-sdk.zip", False), "java": ("testlookup-java-sdk.zip", False),
        "go": ("testlookup-go-sdk.zip", lang == "go"), "js": ("testlookup-js-sdk.zip", lang == "js"),
        "cli": (None, False)}


async def test_java_is_its_sources_until_the_jar_is_built(client, mounted):
    mounted("java/src/Reporter.java")

    sources = await client.get(f"{SDK}/java")
    before = await _listed(client)
    mounted("java/target/testlookup-reporter-1.0.0-all.jar", "built")
    jar = await client.get(f"{SDK}/java")

    assert (sources.status_code, _names(sources)) == (200, ["java/src/Reporter.java"])
    assert 'filename="testlookup-java-sdk.zip"' in sources.headers["content-disposition"]
    assert before["java"] == ("testlookup-java-sdk.zip", True)
    assert (jar.status_code, jar.content, jar.headers["content-type"]) == (200, b"built", "application/java-archive")
    assert 'filename="testlookup-reporter-1.0.0-all.jar"' in jar.headers["content-disposition"]
    assert (await _listed(client))["java"] == ("testlookup-reporter-1.0.0-all.jar", True)


async def test_what_the_deployment_does_not_hold_is_refused_not_served_in_part(client, mounted):
    mounted("testlookup_reporter.py")  # the Python SDK without the modules it imports

    partial, missing, unknown = [await client.get(f"{SDK}/{lang}") for lang in ("python", "js", "cobol")]

    assert (partial.status_code, partial.json()["detail"]) == (
        503, "Python SDK files are incomplete in this environment.")
    assert missing.status_code == 503 and "not mounted" in missing.json()["detail"]
    assert unknown.status_code == 404 and "'cobol'" in unknown.json()["detail"]
    assert (await _listed(client))["python"] == ("testlookup-python-sdk.zip", False)

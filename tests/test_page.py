import re

from fastapi.testclient import TestClient

from app.main import create_app


def test_every_asset_the_page_and_manifest_use_is_served():
    c = TestClient(create_app())
    page = c.get("/configure").text
    names = set(re.findall(r'"/assets/([^"?]+)', page))
    names.add(c.get("/manifest.json").json()["logo"].rsplit("/", 1)[1])
    assert {"sky.js", "logo-animated-256.png"} <= names
    for n in names:
        assert c.get(f"/assets/{n}").status_code == 200, n
    assert c.get("/assets/configure.html").status_code == 404
    assert c.get("/assets/..%2fconfigure.html").status_code == 404

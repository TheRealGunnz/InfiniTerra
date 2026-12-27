import pytest

from app.urlvalidate import url_allowed


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [
    "http://localhost:8181",
    "http://127.0.0.1:9696",
    "http://[::1]/",
    "http://0.0.0.0",
    "http://10.0.0.5",
    "http://172.16.0.1",
    "http://192.168.1.1",
    "http://169.254.169.254/latest/meta-data",
    "http://169.254.170.2",
    "http://100.64.0.1",
    "http://224.0.0.1",
    "http://192.0.2.1",
    "http://198.51.100.1",
])
async def test_strict_rejects_private_and_reserved(url):
    assert await url_allowed(url, allow_private=False) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "gopher://internal:70/",
    "ftp://192.168.1.1",
    "javascript:alert(1)",
    "http://user:pass@1.1.1.1/",
    "not a url",
    "",
    "http://",
    "://missing-scheme",
])
async def test_rejects_bad_schemes_and_malformed(url):
    assert await url_allowed(url, allow_private=False) is False
    assert await url_allowed(url, allow_private=True) is False


@pytest.mark.asyncio
async def test_strict_allows_public_ip():
    assert await url_allowed("https://1.1.1.1/health", allow_private=False) is True
    assert await url_allowed("https://8.8.8.8", allow_private=False) is True


@pytest.mark.asyncio
async def test_strict_resolves_hostname():
    assert await url_allowed("http://localhost/", allow_private=False) is False
    assert await url_allowed("http://ip6-localhost/", allow_private=False) is False


@pytest.mark.asyncio
async def test_strict_real_public_domain():
    assert await url_allowed("https://feed.animetosho.net", allow_private=False) is True



@pytest.mark.asyncio
async def test_permissive_allows_lan():
    assert await url_allowed("http://192.168.1.50:8181", allow_private=True) is True
    assert await url_allowed("http://localhost:9696", allow_private=True) is True
    assert await url_allowed("http://zilean:8181", allow_private=True) is True


@pytest.mark.asyncio
async def test_permissive_still_blocks_schemes():
    assert await url_allowed("file:///etc/passwd", allow_private=True) is False
    assert await url_allowed("javascript:alert(1)", allow_private=True) is False

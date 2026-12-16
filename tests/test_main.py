import ssl

import certifi

from redbot.certs import use_certifi_bundle


def test_certifi_bundle_is_used_by_default_ssl_context(monkeypatch):
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    use_certifi_bundle()
    import os
    assert os.environ["SSL_CERT_FILE"] == certifi.where()
    # The default context (used by aiohttp/discord.py) picks the bundle up.
    ctx = ssl.create_default_context()
    assert ctx.cert_store_stats()["x509_ca"] > 50
    monkeypatch.delenv("SSL_CERT_FILE")


def test_explicit_ssl_cert_file_is_kept(monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", "/custom.pem")
    use_certifi_bundle()
    import os
    assert os.environ["SSL_CERT_FILE"] == "/custom.pem"


def test_main_sets_bundle_before_aiohttp_builds_its_context(tmp_path):
    """aiohttp caches its SSL context at import time, so the order of imports matters."""
    import subprocess
    import sys

    code = (
        "import os; os.environ.pop('SSL_CERT_FILE', None)\n"
        "import redbot.__main__, aiohttp.connector as c, certifi\n"
        "assert os.environ['SSL_CERT_FILE'] == certifi.where()\n"
        "import sys; assert sys.modules['redbot.certs']\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True, cwd=tmp_path,
                   env={**__import__("os").environ, "PYTHONPATH": str(__import__("pathlib").Path(__file__).parents[1])})

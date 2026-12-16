"""Make HTTPS work on Windows Server hosts with an outdated certificate store.

Windows Server (especially Server Core containers) often lacks root certificates until something asks Windows to
download them, which Python never does. Logging in to Discord then fails with
"CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate".

Python's default SSL context also loads the file named in SSL_CERT_FILE, so pointing it at certifi's CA bundle fixes
discord.py and our own requests. aiohttp builds its SSL context when it is imported, so this must run before
discord/aiohttp are imported (see redbot/__main__.py).
"""

import os


def use_certifi_bundle() -> None:
    if os.environ.get("SSL_CERT_FILE"):
        return  # an admin chose a bundle on purpose
    try:
        import certifi
    except ImportError:
        return
    os.environ["SSL_CERT_FILE"] = certifi.where()

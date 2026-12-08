from __future__ import annotations

import httpx

# Loading the CA bundle takes milliseconds of CPU, so every client shares one context.
SSL_CONTEXT = httpx.create_ssl_context()

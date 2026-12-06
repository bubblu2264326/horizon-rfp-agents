#!/usr/bin/env python3
"""Container healthcheck: GET http://127.0.0.1:$HEALTHCHECK_PORT$HEALTHCHECK_PATH, exit 0 on 2xx.

The slim base image has no curl/wget; the interpreter is already there, so this adds nothing.
"""

import os
import sys
import urllib.request

port = os.environ.get("HEALTHCHECK_PORT", "8000")
path = os.environ.get("HEALTHCHECK_PATH", "/healthz")
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3) as r:
        sys.exit(0 if 200 <= r.status < 300 else 1)
except Exception as exc:  # any failure is "unhealthy"
    print(f"healthcheck failed: {exc}", file=sys.stderr)
    sys.exit(1)

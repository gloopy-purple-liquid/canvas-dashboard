"""Send notifications through Home Assistant's notify services."""
import logging
import os

import requests

log = logging.getLogger(__name__)


def ha_notify(service, title, message, url=None):
    base = os.getenv("HA_URL", "").rstrip("/")
    token = os.getenv("HA_TOKEN", "")
    if not base or not token:
        return False
    try:
        r = requests.post(f"{base}/api/services/notify/{service}",
                          headers={"Authorization": f"Bearer {token}"},
                          json={"title": title, "message": message,
                                "data": {"url": url, "clickAction": url}},
                          timeout=10)
        if not r.ok:
            log.warning("HA notify %s failed: %s", service, getattr(r, "status_code", "?"))
        return bool(r.ok)
    except Exception as exc:
        log.warning("HA notify %s error: %s", service, exc)
        return False

"""Firebase Cloud Messaging HTTP v1 sender with no Google SDK dependency."""

from __future__ import annotations

import base64
import json
import threading
import time
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
TOKEN_URL = "https://oauth2.googleapis.com/token"


class ProviderTokenInvalid(RuntimeError):
    pass


def _segment(value: dict[str, Any]) -> str:
    raw = json.dumps(value, separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


class FcmSender:
    def __init__(self, service_account_file: Path, *, client: httpx.Client | None = None):
        try:
            values = json.loads(service_account_file.read_text(encoding="utf-8"))
            self.project_id = str(values["project_id"])
            self.client_email = str(values["client_email"])
            private_key = str(values["private_key"]).encode()
            self._private_key = serialization.load_pem_private_key(private_key, password=None)
        except Exception as exc:
            raise RuntimeError("Firebase service-account configuration is invalid") from exc
        self._client = client or httpx.Client(timeout=15, follow_redirects=False)
        self._owns_client = client is None
        self._access_token: str | None = None
        self._access_token_expires_at = 0.0
        self._lock = threading.Lock()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _oauth_token(self) -> str:
        with self._lock:
            now = time.time()
            if self._access_token and now < self._access_token_expires_at - 300:
                return self._access_token
            header = _segment({"alg": "RS256", "typ": "JWT"})
            claims = _segment(
                {
                    "iss": self.client_email,
                    "scope": FCM_SCOPE,
                    "aud": TOKEN_URL,
                    "iat": int(now),
                    "exp": int(now) + 3600,
                }
            )
            unsigned = f"{header}.{claims}".encode("ascii")
            signature = self._private_key.sign(unsigned, padding.PKCS1v15(), hashes.SHA256())
            assertion = (
                unsigned.decode("ascii")
                + "."
                + base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
            )
            response = self._client.post(
                TOKEN_URL,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
            )
            response.raise_for_status()
            payload = response.json()
            token = payload.get("access_token") if isinstance(payload, dict) else None
            expires_in = payload.get("expires_in", 3600) if isinstance(payload, dict) else 3600
            if not isinstance(token, str) or not token:
                raise RuntimeError("Firebase OAuth response was invalid")
            self._access_token = token
            self._access_token_expires_at = now + int(expires_in)
            return token

    def send(self, platform: str, provider_token: str, wake_event_id: str) -> None:
        message: dict[str, Any] = {
            "token": provider_token,
            "notification": {
                "title": "DoseHearth",
                "body": "A household reminder needs attention. Open DoseHearth.",
            },
            "data": {
                "event_type": "caregiver_attention",
                "wake_event_id": wake_event_id,
            },
        }
        if platform == "android":
            message["android"] = {"priority": "high"}
        else:
            message["apns"] = {
                "headers": {"apns-priority": "10"},
                "payload": {"aps": {"sound": "default"}},
            }
        response = self._client.post(
            f"https://fcm.googleapis.com/v1/projects/{self.project_id}/messages:send",
            headers={"Authorization": f"Bearer {self._oauth_token()}"},
            json={"message": message},
        )
        if response.status_code in {400, 404} and any(
            marker in response.text for marker in ("UNREGISTERED", "INVALID_ARGUMENT")
        ):
            raise ProviderTokenInvalid("push provider rejected the device registration")
        response.raise_for_status()

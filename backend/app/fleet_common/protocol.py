"""Version 1 signed fleet messages. Payloads use JSON integers and UTF-8 strings."""

import base64
import json
from datetime import datetime
from typing import Literal
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    v: Literal[1]
    type: Literal["hello", "heartbeat", "policy_offer", "policy_ack", "ping", "pong"]
    session_id: str = Field(min_length=1)
    device_id: str = Field(min_length=1)
    sequence: int = Field(ge=1)
    ack: int = Field(ge=0)
    request_id: UUID
    policy_version: int = Field(ge=0)
    issued_at: AwareDatetime
    expires_at: AwareDatetime
    payload: dict[str, JsonValue]

    def signing_bytes(self) -> bytes:
        return json.dumps(self.model_dump(mode="json"), ensure_ascii=False, allow_nan=False,
                          sort_keys=True, separators=(",", ":")).encode("utf-8")

    def sign(self, key: Ed25519PrivateKey) -> str:
        return base64.b64encode(key.sign(self.signing_bytes())).decode("ascii")

    def verify(self, signature: str, key: Ed25519PublicKey, *, device_id: str,
               session_id: str, last_sequence: int, now: datetime) -> None:
        key.verify(base64.b64decode(signature, validate=True), self.signing_bytes())
        if self.device_id != device_id or self.session_id != session_id:
            raise ValueError("Fleet identity mismatch")
        if not self.issued_at <= now < self.expires_at:
            raise ValueError("Fleet message outside validity period")
        if self.sequence <= last_sequence:
            raise ValueError("Fleet sequence already consumed")

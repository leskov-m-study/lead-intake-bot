import json
from base64 import b64decode
from time import time
from urllib.parse import parse_qsl

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

MINI_APP_PATH = "/mini-app"
MAX_INIT_DATA_AGE = 5 * 60
TELEGRAM_PUBLIC_KEY = Ed25519PublicKey.from_public_bytes(
    bytes.fromhex("e7bf03a2fa4602af4580703d88dda5bb59f32ed8b02a56c187fe7d34caed242d")
)


def verify_init_data(init_data: str, bot_id: str) -> int | None:
    try:
        pairs = parse_qsl(
            init_data,
            keep_blank_values=True,
            strict_parsing=True,
            errors="strict",
            max_num_fields=40,
        )
        fields = dict(pairs)
        if len(fields) != len(pairs):
            return None
        signature = fields.pop("signature")
        fields.pop("hash", None)
        if not -30 <= int(time()) - int(fields["auth_date"]) <= MAX_INIT_DATA_AGE:
            return None
        signature += "=" * (-len(signature) % 4)
        signed = "\n".join(
            [
                f"{bot_id}:WebAppData",
                *(f"{key}={value}" for key, value in sorted(fields.items())),
            ]
        )
        TELEGRAM_PUBLIC_KEY.verify(
            b64decode(signature, altchars=b"-_", validate=True), signed.encode()
        )
        user_id = json.loads(fields["user"])["id"]
    except (InvalidSignature, KeyError, ValueError, TypeError):
        return None
    return user_id if type(user_id) is int and 0 < user_id < 2**63 else None

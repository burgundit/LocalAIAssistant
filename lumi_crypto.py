"""End-to-end authenticated queue envelopes. Keys never go to the relay."""
import base64
import json
import os
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from lumi_queue import envelope, valid_id


def new_key():
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


def key_bytes(value=None):
    if value is None:
        value = os.environ.get("LUMI_QUEUE_KEY", "")
    try:
        key = base64.b64decode(value, altchars=b"-_", validate=True)
    except (ValueError, TypeError) as error:
        raise ValueError("Set LUMI_QUEUE_KEY locally to a generated key") from error
    if len(key) != 32:
        raise ValueError("Set LUMI_QUEUE_KEY locally to a generated key")
    return key


def aad(job_id, purpose):
    valid_id(job_id)
    if purpose not in {"job","result"}:
        raise ValueError("Invalid purpose")
    return ("lumi-v1:" + purpose + ":" + job_id).encode()


def seal(job_id, purpose, value, key=None):
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(key_bytes(key)).encrypt(
        nonce, json.dumps(value, ensure_ascii=False,separators=(",",":")).encode(), aad(job_id,purpose))
    return envelope(base64.urlsafe_b64encode(nonce+ciphertext).decode())


def open_envelope(job_id, purpose, value, key=None):
    raw = base64.b64decode(envelope(value), altchars=b"-_", validate=True)
    if len(raw)<28:
        raise ValueError("Invalid ciphertext")
    return json.loads(AESGCM(key_bytes(key)).decrypt(raw[:12],raw[12:],aad(job_id,purpose)))

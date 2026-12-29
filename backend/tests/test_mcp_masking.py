from __future__ import annotations

from app.mcp.masking import MASK, mask_secrets


def test_mask_camel_case_and_pass_keys() -> None:
    payload = {
        "privateKey": "reality-secret",
        "private_key": "reality-secret-2",
        "pass": "proxy-pass",
        "proxyPass": "proxy-pass-2",
        "password": "pw",
        "secret": "sec",
        "token": "tok",
        "accessToken": "access-tok",
        "connectorToken": "conn-tok",
        "nested": {"sshPrivateKey": "ssh-key", "passphrase": "phrase"},
    }
    masked = mask_secrets(payload)
    assert masked["privateKey"] == MASK
    assert masked["private_key"] == MASK
    assert masked["pass"] == MASK
    assert masked["proxyPass"] == MASK
    assert masked["password"] == MASK
    assert masked["secret"] == MASK
    assert masked["token"] == MASK
    assert masked["accessToken"] == MASK
    assert masked["connectorToken"] == MASK
    assert masked["nested"]["sshPrivateKey"] == MASK
    assert masked["nested"]["passphrase"] == MASK


def test_regular_fields_are_not_masked() -> None:
    payload = {
        "public_key": "public-value",
        "publicKey": "public-camel-value",
        "idempotencyKey": "idem-key",
        "sub_token": "sub-value",
        "subToken": "sub-camel-value",
        "hostname": "example.com",
        "port": 443,
        "enabled": True,
        "name": "node-1",
        "bypass": False,
        "passport": "A123",
        "token_valid": True,
        "api_token_masked": "****abcd",
        "short_ids": ["abcd1234"],
        "nested": {"publicKey": "nested-public-value"},
    }
    masked = mask_secrets(payload)
    assert masked == payload

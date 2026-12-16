"""tools/sanitize_capture.py removes secrets, also under unknown names."""

import importlib.util
import json
from pathlib import Path

TOOL = Path(__file__).parents[1] / "tools" / "sanitize_capture.py"
_spec = importlib.util.spec_from_file_location("sanitize_capture", TOOL)
assert _spec and _spec.loader
sanitize = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sanitize)

# Synthetic secrets only.
SECRETS = {
    "httpToken": "tok-123456",
    "Password": "hunter2",
    "wifi_ssid": "Familie Muster",
    "macAddress": "secret-mac-field",
    "accessKeyId": "ASIAABCDEFGHIJKLMNOP",
}


def test_secret_keys_in_any_case_and_depth() -> None:
    payload = {"cmd": "X", "outer": {"inner": [dict(SECRETS)]}, "level": 3}
    text = json.dumps(sanitize.scrub(payload))
    for value in SECRETS.values():
        assert value not in text
    assert '"level": 3' in text


def test_secret_values_under_harmless_keys() -> None:
    payload = {
        "note": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.c2lnbmF0dXJlMTIz",
        "url": "https://b.example/x?X-Amz-Signature=deadbeef&X-Amz-Credential=ASIAXX",
        "contact": "someone@example.org",
        "dev": "seen 12:34:56:78:9A:BC and 192.168.7.20",
        "serial": "LB0102030405060708F4",
    }
    text = json.dumps(sanitize.scrub(payload))
    for leak in (
        "eyJhbGci",
        "deadbeef",
        "someone@",
        "12:34:56:78:9A:BC",
        "192.168.7.20",
    ):
        assert leak not in text
    assert sanitize.FAKE_SERIAL in text


def test_pet_names_get_stand_ins() -> None:
    pets: dict[str, str] = {}
    first = sanitize.scrub(
        {"pets": [{"id": 1, "name": "Minka", "embeddings": []}]}, None, pets
    )
    again = sanitize.scrub({"petId": 1, "name": "Minka"}, None, pets)
    assert first["pets"][0]["name"] == again["name"] == "Pet 1"
    assert "Minka" not in json.dumps([first, again])

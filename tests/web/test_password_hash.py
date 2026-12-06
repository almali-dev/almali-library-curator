"""S3 (#236, AUD-010): the stored password hash is made with explicit scrypt parameters.

Werkzeug 3.1.9 hashes with ``scrypt:32768:8:1`` (N=2^15) by default and the
OWASP Password Storage Cheat Sheet asks for N=2^17, r=8, p=1, so the app
passes the parameters itself. Two things must stay true: a hash written with
the old default keeps verifying (``ALC_AUTH_PASSWORD_HASH`` is the owner's
file format, and nothing forces a rehash), and a hash written with the new
parameters is accepted at start, which also proves Werkzeug's derived
``maxmem`` is large enough for the 128 MiB scrypt needs.

The hash is only made twice per module: the new parameters cost about
0.25 s here.
"""
from __future__ import annotations

import os
import re

import pytest
from werkzeug.security import check_password_hash, generate_password_hash

from almali_library_curator.app import create_app
from almali_library_curator.auth import (
    PASSWORD_HASH_VARIABLE,
    PASSWORD_VARIABLE,
    USER_VARIABLE,
    login_from_environment,
)
from almali_library_curator.config import Settings


PLAIN = "an owner password 4f2c"
# OWASP Password Storage Cheat Sheet: N=2^17, r=8, p=1.
OWASP_PARAMETERS = (2**17, 8, 1)
OWASP_METHOD = "scrypt:131072:8:1"
# Werkzeug's default before this change; the hash an existing install stores.
WERKZEUG_DEFAULT_METHOD = "scrypt:32768:8:1"
HASH_PREFIX = re.compile(r"scrypt:(\d+):(\d+):(\d+)\$")


def build(settings):
    app = create_app(Settings(config_dir=settings.config_dir, scheduler_enabled=False))
    app.config.update(TESTING=True)  # CSRF stays enabled, as in production
    return app


def login(client, password=PLAIN):
    page = client.get("/login").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    return client.post("/login", data={
        "user": os.environ["ALC_AUTH_USER"], "password": password, "csrf_token": token})


@pytest.fixture(scope="module")
def new_hash() -> str:
    """The hash the app makes from a plain password, once for the module."""
    setup = login_from_environment(
        {USER_VARIABLE: "owner", PASSWORD_VARIABLE: PLAIN}, b"password-hash-test")
    assert setup.credentials is not None
    return setup.credentials.password_hash


def test_a_new_hash_uses_the_owasp_scrypt_parameters(new_hash):
    parameters = HASH_PREFIX.match(new_hash)
    assert parameters, new_hash[:20]
    assert tuple(int(value) for value in parameters.groups()) == OWASP_PARAMETERS


def test_the_new_hash_verifies_the_password_and_no_other(new_hash):
    assert check_password_hash(new_hash, PLAIN) is True
    assert check_password_hash(new_hash, PLAIN + "x") is False


def test_a_hash_with_the_old_werkzeug_default_still_signs_the_owner_in(
        settings, monkeypatch):
    monkeypatch.setenv(
        PASSWORD_HASH_VARIABLE, generate_password_hash(PLAIN, method=WERKZEUG_DEFAULT_METHOD))
    client = build(settings).test_client()
    assert login(client).status_code == 303
    assert login(build(settings).test_client(), password=PLAIN + "x").status_code == 401


def test_a_stored_hash_with_the_new_parameters_starts_and_signs_the_owner_in(
        settings, monkeypatch, new_hash):
    # No rehash is forced anywhere: the value the owner stores is used as is.
    monkeypatch.setenv(PASSWORD_HASH_VARIABLE, new_hash)
    assert login(build(settings).test_client()).status_code == 303

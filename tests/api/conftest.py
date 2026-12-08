"""Fixtures shared by the API tests beyond the root conftest: the sign-in's clock and switch."""

from tests.api.auth_kit import auth_on, clock, key_file  # noqa: F401 — fixtures, by name

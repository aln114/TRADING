"""Broker credentials, stored only in the OS credential store (Windows Credential
Manager via `keyring`). Never in files, logs, the audit DB or git.

Save them once, on your own machine, with:  python -m scalper.credentials
"""
from dataclasses import dataclass

import keyring

_FIELDS = ("app_key", "app_secret", "market_key", "market_secret")


@dataclass(frozen=True, repr=False)
class Credentials:
    app_key: str
    app_secret: str
    market_key: str
    market_secret: str

    def __repr__(self) -> str:
        return ("Credentials(app_key='****', app_secret='****', "
                "market_key='****', market_secret='****')")

    __str__ = __repr__


class CredentialStore:
    def __init__(self, service: str = "scalper") -> None:
        self._service = service

    def save(self, c: Credentials) -> None:
        for name in _FIELDS:
            keyring.set_password(self._service, name, getattr(c, name))

    def load(self) -> Credentials | None:
        values = [keyring.get_password(self._service, name) for name in _FIELDS]
        if any(v is None for v in values):
            return None
        return Credentials(*values)

    def delete(self) -> None:
        for name in _FIELDS:
            try:
                keyring.delete_password(self._service, name)
            except keyring.errors.PasswordDeleteError:
                pass


def _prompt_and_save() -> None:  # pragma: no cover - interactive
    from getpass import getpass

    print("Saving XTS API keys to the Windows Credential Manager (service 'scalper').")
    print("Input is hidden. Nothing is written to disk by this program.")
    creds = Credentials(
        app_key=getpass("Interactive API app key: ").strip(),
        app_secret=getpass("Interactive API secret: ").strip(),
        market_key=getpass("Market Data API app key: ").strip(),
        market_secret=getpass("Market Data API secret: ").strip(),
    )
    if not all((creds.app_key, creds.app_secret, creds.market_key, creds.market_secret)):
        raise SystemExit("All four values are required; nothing was saved.")
    CredentialStore().save(creds)
    print("Saved.")


if __name__ == "__main__":  # pragma: no cover
    _prompt_and_save()

"""Credential storage, separate from the database.

Order of preference: the operating system keychain (via the optional `keyring` package), then an encrypted file in
the NEXUS home folder (Fernet, AES-128-CBC with HMAC, key file mode 600). The browser editions use a vault instead:
the same Fernet file, but its key is derived from a passphrase (PBKDF2-SHA256) that is never stored, so a copy of the
browser's storage is useless without it; until a passphrase is set, keys live in memory for the session only.
Secrets are write-only through the API: the
interface can set, test and delete a key and see whether one is set, never read it back. They are never logged and
never placed in events, the database or exports.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets as pysecrets
from pathlib import Path

SERVICE = "nexus"


class SecretStore:
    def __init__(self, home: Path | None, backend: str | None = None):
        self.home = home
        self._mem: dict[str, str] = {}
        self.backend = backend or os.environ.get("NEXUS_SECRET_BACKEND") or self._detect()
        self._vault = None  # Fernet while the vault is unlocked
        if self.backend == "file":
            self._fernet = self._file_key()

    def _detect(self) -> str:
        if self.home is None:
            return "memory"
        try:
            import keyring
            from keyring.backends import fail

            kr = keyring.get_keyring()
            if isinstance(kr, fail.Keyring) or "fail" in type(kr).__module__ or kr.priority < 1:
                raise RuntimeError("no usable keychain")
            return "keyring"
        except Exception:
            return "file"

    # ----------------------------------------------------------------------------------------------- file backend
    def _file_key(self):
        from cryptography.fernet import Fernet

        assert self.home is not None
        kf = self.home / "secrets.key"
        if not kf.exists():
            kf.write_bytes(Fernet.generate_key())
            try:
                os.chmod(kf, 0o600)
            except OSError:
                pass
        return Fernet(kf.read_bytes())

    def _read_file(self) -> dict[str, str]:
        assert self.home is not None
        f = self.home / "secrets.enc"
        if not f.exists():
            return {}
        return json.loads(self._fernet.decrypt(f.read_bytes()))

    def _write_file(self, data: dict[str, str]) -> None:
        assert self.home is not None
        f = self.home / "secrets.enc"
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(self._fernet.encrypt(json.dumps(data).encode()))
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(f)

    # ---------------------------------------------------------------------------------------------- vault backend
    VAULT_CHECK = b"nexus-vault-ok"

    def _vault_meta(self) -> dict | None:
        f = self.home / "vault.json" if self.home else None
        return json.loads(f.read_text()) if f and f.exists() else None

    def _derive(self, passphrase: str, meta: dict):
        from cryptography.fernet import Fernet

        raw = hashlib.pbkdf2_hmac("sha256", passphrase.encode(), base64.b64decode(meta["salt"]), int(meta["iter"]), 32)
        return Fernet(base64.urlsafe_b64encode(raw))

    @property
    def locked(self) -> bool:
        return self.backend == "vault" and self._vault_meta() is not None and self._vault is None

    def vault_status(self) -> dict:
        meta = self._vault_meta() if self.backend == "vault" else None
        state = "not_used" if self.backend != "vault" else "not_set" if meta is None else "locked" if self._vault is None else "unlocked"
        names = sorted(meta["names"]) if meta else sorted(self._mem)
        return {"state": state, "keys": [n.split(":", 1)[-1] for n in names], "iterations": meta["iter"] if meta else None}

    def vault_setup(self, passphrase: str, iterations: int = 210_000) -> dict:
        if self.backend != "vault":
            raise ValueError("this edition keeps keys in the operating system keychain or an encrypted file")
        if self._vault_meta() is not None:
            raise ValueError("a vault already exists: unlock it, or delete everything to start over")
        if len(passphrase) < 8:
            raise ValueError("use a passphrase of at least 8 characters")
        meta = {"v": 1, "salt": base64.b64encode(pysecrets.token_bytes(16)).decode(), "iter": iterations, "names": []}
        f = self._derive(passphrase, meta)
        meta["check"] = f.encrypt(self.VAULT_CHECK).decode()
        assert self.home is not None
        (self.home / "vault.json").write_text(json.dumps(meta))
        self._vault = f
        pending, self._mem = dict(self._mem), {}
        self._write_vault(pending)
        return self.vault_status()

    def vault_unlock(self, passphrase: str) -> dict:
        from cryptography.fernet import InvalidToken

        meta = self._vault_meta()
        if meta is None:
            raise ValueError("no vault yet: set a passphrase first")
        f = self._derive(passphrase, meta)
        try:
            ok = f.decrypt(meta["check"].encode()) == self.VAULT_CHECK
        except InvalidToken:
            ok = False
        if not ok:
            raise ValueError("wrong passphrase")
        self._vault = f
        return self.vault_status()

    def vault_lock(self) -> dict:
        self._vault = None
        return self.vault_status()

    def _read_vault(self) -> dict[str, str]:
        assert self.home is not None and self._vault is not None
        f = self.home / "secrets.vault"
        return json.loads(self._vault.decrypt(f.read_bytes())) if f.exists() else {}

    def _write_vault(self, data: dict[str, str]) -> None:
        assert self.home is not None and self._vault is not None
        (self.home / "secrets.vault").write_bytes(self._vault.encrypt(json.dumps(data).encode()))
        meta = self._vault_meta() or {}
        meta["names"] = sorted(data)
        (self.home / "vault.json").write_text(json.dumps(meta))

    # ------------------------------------------------------------------------------------------------------- API
    def get(self, name: str) -> str | None:
        if self.backend == "vault":
            if self._vault_meta() is None:
                return self._mem.get(name)
            return self._read_vault().get(name) if self._vault is not None else None
        if self.backend == "memory":
            return self._mem.get(name)
        if self.backend == "keyring":
            import keyring

            return keyring.get_password(SERVICE, name)
        return self._read_file().get(name)

    def set(self, name: str, value: str) -> None:
        value = value.strip()
        if not value:
            raise ValueError("empty secret")
        if self.backend == "vault" and self._vault_meta() is not None:
            if self._vault is None:
                raise ValueError("the key vault is locked: unlock it first")
            d = self._read_vault()
            d[name] = value
            self._write_vault(d)
        elif self.backend in ("memory", "vault"):
            self._mem[name] = value
        elif self.backend == "keyring":
            import keyring

            keyring.set_password(SERVICE, name, value)
        else:
            d = self._read_file()
            d[name] = value
            self._write_file(d)

    def delete(self, name: str) -> None:
        if self.backend == "vault" and self._vault_meta() is not None:
            if self._vault is None:
                raise ValueError("the key vault is locked: unlock it first")
            d = self._read_vault()
            if d.pop(name, None) is not None:
                self._write_vault(d)
        elif self.backend in ("memory", "vault"):
            self._mem.pop(name, None)
        elif self.backend == "keyring":
            import keyring

            try:
                keyring.delete_password(SERVICE, name)
            except Exception:
                pass
        else:
            d = self._read_file()
            if d.pop(name, None) is not None:
                self._write_file(d)

    def has(self, name: str) -> bool:
        if self.locked:
            return name in (self._vault_meta() or {}).get("names", [])
        return bool(self.get(name))

    def hint(self, name: str) -> str | None:
        """Last four characters only, for 'which key is this' without revealing it."""
        if self.locked:
            return "locked" if self.has(name) else None
        v = self.get(name)
        return f"••••{v[-4:]}" if v and len(v) >= 12 else ("set" if v else None)

    def describe(self) -> dict:
        labels = {"keyring": "Operating system keychain", "file": "Encrypted file in the NEXUS folder (Fernet)", "memory": "In memory only (not saved)"}
        if self.backend == "vault":
            st = self.vault_status()["state"]
            labels["vault"] = {
                "not_set": "This browser session only: set a vault passphrase to keep keys",
                "locked": "Passphrase vault in this browser (locked)",
                "unlocked": "Passphrase vault in this browser (PBKDF2 + Fernet)",
            }[st]
            return {"backend": "vault", "label": labels["vault"], "vault": st}
        return {"backend": self.backend, "label": labels.get(self.backend, self.backend)}

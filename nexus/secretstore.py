"""Credential storage, separate from the database.

Order of preference: the operating system keychain (via the optional `keyring` package), then an encrypted file in
the NEXUS home folder (Fernet, AES-128-CBC with HMAC, key file mode 600). Secrets are write-only through the API: the
interface can set, test and delete a key and see whether one is set, never read it back. They are never logged and
never placed in events, the database or exports.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

SERVICE = "nexus"


class SecretStore:
    def __init__(self, home: Path | None, backend: str | None = None):
        self.home = home
        self._mem: dict[str, str] = {}
        self.backend = backend or os.environ.get("NEXUS_SECRET_BACKEND") or self._detect()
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

    # ------------------------------------------------------------------------------------------------------- API
    def get(self, name: str) -> str | None:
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
        if self.backend == "memory":
            self._mem[name] = value
        elif self.backend == "keyring":
            import keyring

            keyring.set_password(SERVICE, name, value)
        else:
            d = self._read_file()
            d[name] = value
            self._write_file(d)

    def delete(self, name: str) -> None:
        if self.backend == "memory":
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
        return bool(self.get(name))

    def hint(self, name: str) -> str | None:
        """Last four characters only, for 'which key is this' without revealing it."""
        v = self.get(name)
        return f"••••{v[-4:]}" if v and len(v) >= 12 else ("set" if v else None)

    def describe(self) -> dict:
        labels = {"keyring": "Operating system keychain", "file": "Encrypted file in the NEXUS folder (Fernet)", "memory": "In memory only (not saved)"}
        return {"backend": self.backend, "label": labels.get(self.backend, self.backend)}

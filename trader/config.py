"""Loads secrets from .env and settings from config/settings.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class AngelCredentials:
    api_key: str
    client_code: str
    mpin: str
    totp_secret: str
    public_ip: str

    def missing(self) -> list[str]:
        names = {
            "ANGEL_API_KEY": self.api_key,
            "ANGEL_CLIENT_CODE": self.client_code,
            "ANGEL_MPIN": self.mpin,
            "ANGEL_TOTP_SECRET": self.totp_secret,
        }
        return [k for k, v in names.items() if not v]


def load_credentials(env_file: Path | None = None) -> AngelCredentials:
    load_dotenv(env_file or ROOT / ".env")
    return AngelCredentials(
        api_key=os.getenv("ANGEL_API_KEY", "").strip(),
        client_code=os.getenv("ANGEL_CLIENT_CODE", "").strip(),
        mpin=os.getenv("ANGEL_MPIN", "").strip(),
        totp_secret=os.getenv("ANGEL_TOTP_SECRET", "").replace(" ", "").strip(),
        public_ip=os.getenv("ANGEL_PUBLIC_IP", "").strip(),
    )


def load_settings(path: Path | None = None) -> dict:
    with open(path or ROOT / "config" / "settings.yaml", encoding="utf-8") as f:
        settings = yaml.safe_load(f) or {}
    if settings.get("mode") != "paper":
        raise ValueError("Only mode: paper is supported until live trading is built and tested.")
    return settings

"""Настройки из переменных окружения (и файла .env, если он есть)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: str = ".env") -> None:
    """Минимальный разбор .env: KEY=value, комментарии #. Окружение важнее файла."""
    file = Path(path)
    if not file.exists():
        return
    for line in file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _bool(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    demo_mode: bool = False
    # Instagram / Meta
    ig_access_token: str = ""
    ig_account_id: str = "me"
    meta_app_secret: str = ""
    webhook_verify_token: str = ""
    graph_api_version: str = "v26.0"
    # Telegram
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_webhook_secret: str = ""
    # Google Sheets
    google_sheet_id: str = ""
    google_credentials_file: str = ""
    leads_csv: str = ""
    # прочее
    admin_token: str = ""
    db_path: str = "data/direct.sqlite3"
    scenarios_file: str = "config/scenarios.toml"
    followup_interval_sec: int = 300

    @classmethod
    def from_env(cls) -> Settings:
        load_dotenv()
        env = os.environ.get
        s = cls(
            demo_mode=_bool(env("DEMO_MODE")),
            ig_access_token=env("IG_ACCESS_TOKEN", ""),
            ig_account_id=env("IG_ACCOUNT_ID", "me"),
            meta_app_secret=env("META_APP_SECRET", ""),
            webhook_verify_token=env("WEBHOOK_VERIFY_TOKEN", ""),
            graph_api_version=env("GRAPH_API_VERSION", "v26.0"),
            telegram_bot_token=env("TELEGRAM_BOT_TOKEN", ""),
            telegram_chat_id=env("TELEGRAM_CHAT_ID", ""),
            telegram_webhook_secret=env("TELEGRAM_WEBHOOK_SECRET", ""),
            google_sheet_id=env("GOOGLE_SHEET_ID", ""),
            google_credentials_file=env("GOOGLE_CREDENTIALS_FILE", ""),
            leads_csv=env("LEADS_CSV", ""),
            admin_token=env("ADMIN_TOKEN", ""),
            db_path=env("DB_PATH", "data/direct.sqlite3"),
            scenarios_file=env("SCENARIOS_FILE", "config/scenarios.toml"),
            followup_interval_sec=int(env("FOLLOWUP_INTERVAL_SEC", "300")),
        )
        s.validate()
        return s

    def validate(self) -> None:
        if self.demo_mode:
            return
        missing = [
            name
            for name, value in [
                ("IG_ACCESS_TOKEN", self.ig_access_token),
                ("META_APP_SECRET", self.meta_app_secret),
                ("WEBHOOK_VERIFY_TOKEN", self.webhook_verify_token),
            ]
            if not value
        ]
        if missing:
            raise ValueError("Не заданы переменные: " + ", ".join(missing) + " (или включите DEMO_MODE=true)")

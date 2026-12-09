import os


def _normalize_db_uri(raw):
    """Railway (and some other hosts) hand out DATABASE_URL as
    postgres:// or postgresql://. Force the psycopg2 driver explicitly
    so SQLAlchemy doesn't pick psycopg (v3), which we don't install."""
    if raw.startswith("postgres://"):
        raw = raw.replace("postgres://", "postgresql://", 1)
    if raw.startswith("postgresql://"):
        raw = raw.replace("postgresql://", "postgresql+psycopg2://", 1)
    return raw


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")
    SQLALCHEMY_DATABASE_URI = _normalize_db_uri(
        os.environ.get("DATABASE_URL", "sqlite:///bms_dev.db")
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    WTF_CSRF_ENABLED = True
    BASE_CURRENCY = os.environ.get("BASE_CURRENCY", "USD")
    ITEMS_PER_PAGE = 25

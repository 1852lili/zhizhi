from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

APP_NAME = os.getenv("APP_NAME", "PatentMind")
DATABASE_URL = os.getenv(
    "PATENTMIND_DATABASE_URL",
    "postgresql+psycopg://patentmind:patentmind_dev@localhost:5434/patentmind",
)
ONTOLOGY_PATH = PROJECT_ROOT / "ontology" / "thermal_management.json"
REAL_DATA_PATH = PROJECT_ROOT / "data" / "cn_battery_thermal_real_full.csv"


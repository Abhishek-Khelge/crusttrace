"""Configuration. Import this module before cognee: it sets Cognee's environment."""
import json
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _flag(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


# --- AIsa (LLM gateway + social data) ---
AISA_API_KEY = os.getenv("AISA_API_KEY", "")
AISA_BASE_URL = os.getenv("AISA_BASE_URL", "https://api.aisa.one/v1")
AISA_DATA_URL = os.getenv("AISA_DATA_URL", "https://api.aisa.one/apis/v1")
AGENT_MODEL = os.getenv("AGENT_MODEL", "qwen3.7-flash")  # lead investigator, verifier
FAST_MODEL = os.getenv("FAST_MODEL", "qwen-flash")  # triage, subagents, summarizer
COGNEE_MODEL = os.getenv("COGNEE_MODEL", FAST_MODEL)  # graph extraction inside Cognee

# Test switches. MOCK_LLM replaces the LLM with rules (offline tests only).
MOCK_LLM = _flag("MOCK_LLM")
# MOCK_MEMORY replaces Cognee with an in-process store. Offline tests only, never in a demo.
MOCK_MEMORY = _flag("MOCK_MEMORY")
# Public replies on X stay drafts unless this is on.
LIVE_POSTING = _flag("LIVE_POSTING")
SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL", "")

STATE_DIR = ROOT / ".crusttrace"
STATE_DIR.mkdir(exist_ok=True)
DB_PATH = STATE_DIR / "state.db"
SETTINGS_PATH = STATE_DIR / "settings.json"
COGNEE_DIR = ROOT / ".cognee_data"
DATA_DIR = ROOT / "data"
ONTOLOGY_PATH = ROOT / "ontology" / "crusttrace.owl"

DATASETS = ["social_posts", "ops_records", "owner_memory", "incidents", "build_history"]

# --- Cognee environment (only defaults: .env values win) ---
os.environ.setdefault("ENABLE_BACKEND_ACCESS_CONTROL", "false")
os.environ.setdefault("LLM_PROVIDER", "custom")
os.environ.setdefault("LLM_ENDPOINT", AISA_BASE_URL)
os.environ.setdefault("LLM_API_KEY", AISA_API_KEY)
os.environ.setdefault("LLM_MODEL", f"openai/{COGNEE_MODEL}")
os.environ.setdefault("EMBEDDING_PROVIDER", "fastembed")
os.environ.setdefault("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
os.environ.setdefault("EMBEDDING_DIMENSIONS", "384")
os.environ.setdefault("EMBEDDING_MAX_COMPLETION_TOKENS", "512")
if ONTOLOGY_PATH.exists():
    os.environ.setdefault("ONTOLOGY_FILE_PATH", str(ONTOLOGY_PATH))
if MOCK_MEMORY:
    os.environ.setdefault("MOCK_EMBEDDING", "true")

DEFAULT_SETTINGS = {"mode": "control_diff", "memory_enabled": True}


def load_settings() -> dict:
    try:
        data = json.loads(SETTINGS_PATH.read_text())
    except Exception:
        data = {}
    merged = {**DEFAULT_SETTINGS, **data}
    merged["llm_model"] = AGENT_MODEL + (" (mock)" if MOCK_LLM else "")
    merged["live_social"] = bool(AISA_API_KEY) and not MOCK_LLM
    return merged


def save_settings(update: dict) -> dict:
    current = load_settings()
    if update.get("mode") in ("control_diff", "llm_only"):
        current["mode"] = update["mode"]
    if "memory_enabled" in update:
        current["memory_enabled"] = bool(update["memory_enabled"])
    SETTINGS_PATH.write_text(json.dumps({k: current[k] for k in DEFAULT_SETTINGS}, indent=2))
    return load_settings()

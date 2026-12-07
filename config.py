import os
import streamlit as st

def secret(name, default=None):
    try:
        return st.secrets[name]
    except Exception:
        return os.getenv(name, default)

DATABASE_URL = secret("DATABASE_URL")
OPENROUTER_KEYS = [k.strip() for k in str(secret("OPENROUTER_API_KEYS", "")).split(",") if k.strip()]
GEMINI_API_KEY = secret("GEMINI_API_KEY")
GEMINI_USE_VERTEX = str(secret("GEMINI_USE_VERTEX", "false")).lower() == "true"
ADMIN_USERNAME = secret("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD_HASH = secret("ADMIN_PASSWORD_HASH", "")
SESSION_EXPIRE_HOURS = int(secret("SESSION_EXPIRE_HOURS", 8))

MODEL_REGISTRY = {
    "OpenRouter": {
        "Nemotron 3.5 Super VL": "nvidia/nemotron-3.5-super-vl:free",
        "Nemotron 3 Nano Omni": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    },
    "Google Gemini": {
        "Gemma 4 26B": "models/gemma-4-26b-a4b-it",
        "Gemini 3.5 Flash Lite": "models/gemini-3.5-flash-lite",
        "Gemini 3.1 Flash Lite": "models/gemini-3.1-flash-lite",
        "Gemini 3.8 Flash": "models/gemini-3.8-flash",
    },
}
PROVIDER_OF = {mid: p for p, d in MODEL_REGISTRY.items() for mid in d.values()}
# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Tests for configuration loading and repo hygiene rules.
# Connections: toolgate.config, .env.example and tracked text files.

from pathlib import Path

from toolgate.config import ENV_KEYS, load_config, load_dotenv

ROOT = Path(__file__).resolve().parents[1]


def test_env_example_keys_empty_and_match_config():
    lines = [line for line in (ROOT / ".env.example").read_text().splitlines() if line.strip()]
    assert [line.split("=")[0] for line in lines] == list(ENV_KEYS)
    assert all(line.endswith("=") for line in lines)


def test_env_is_gitignored():
    assert ".env" in (ROOT / ".gitignore").read_text().splitlines()


def test_load_dotenv_and_defaults(tmp_path, monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("TOOLGATE_DB_PATH=custom.db\n# comment\nGROQ_API_KEY=\n")
    assert load_dotenv(env_file)["TOOLGATE_DB_PATH"] == "custom.db"
    config = load_config(env_file)
    assert config.db_path == "custom.db"
    assert config.model_configured is False


def test_no_em_dash_or_banned_references_in_tracked_text():
    banned = ["\u2014", "Bul" + "wark", "Bas" + "tion", "port" + "folio", "inter" + "view"]
    for path in ROOT.rglob("*"):
        if path.is_file() and ".venv" not in path.parts and ".git" not in path.parts \
                and path.name != Path(__file__).name \
                and path.suffix in {".py", ".md", ".toml", ".yml", ".example", ".dbml"}:
            text = path.read_text(encoding="utf-8", errors="ignore")
            for word in banned:
                assert word.lower() not in text.lower(), f"{word} found in {path}"

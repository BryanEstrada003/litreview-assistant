"""User settings: API keys, model and output folder."""

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

CONFIG_FILE = Path.home() / ".config" / "litreview" / ".env"
TEMPLATE = """# Claves de litreview. Escribe cada clave despues del signo igual.
SCOPUS_API_KEY=
SCOPUS_INSTTOKEN=
OPENALEX_API_KEY=
SEMANTIC_SCHOLAR_API_KEY=

# Modelo de Ollama que lee y redacta
REVLIT_MODEL=glm-4.7-flash:latest
OLLAMA_BASE_URL=http://localhost:11434

# Carpeta de resultados (vacio = Documentos/revisiones)
REVLIT_OUTPUT=
"""
KEY_NAMES = (
    "SCOPUS_API_KEY",
    "SCOPUS_INSTTOKEN",
    "OPENALEX_API_KEY",
    "SEMANTIC_SCHOLAR_API_KEY",
)


@dataclass
class Settings:
    """Values read from the configuration file and the environment."""

    model: str = "glm-4.7-flash:latest"
    ollama_url: str = "http://localhost:11434"
    output: Path = field(default_factory=lambda: documents_folder() / "revisiones")
    keys: dict[str, str] = field(default_factory=dict)


def documents_folder() -> Path:
    """Return the user's documents folder, whatever its localised name is."""
    try:
        out = subprocess.run(
            ["xdg-user-dir", "DOCUMENTS"], capture_output=True, text=True, timeout=5
        ).stdout.strip()
        if out and Path(out) != Path.home():
            return Path(out)
    except (OSError, subprocess.SubprocessError):
        pass
    return Path.home() / "Documentos"


def ensure_config() -> Path:
    """Create the settings file, readable only by its owner, if it is missing."""
    if not CONFIG_FILE.exists():
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(CONFIG_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(TEMPLATE)
    return CONFIG_FILE


def load_settings() -> Settings:
    """Read settings; environment variables win over the file."""
    values = {k: (v or "").strip() for k, v in dotenv_values(ensure_config()).items()}

    def get(name: str) -> str:
        return os.environ.get(name, "").strip() or values.get(name, "")

    settings = Settings(keys={k: get(k) for k in KEY_NAMES if get(k)})
    settings.model = get("REVLIT_MODEL") or settings.model
    settings.ollama_url = (get("OLLAMA_BASE_URL") or settings.ollama_url).rstrip("/")
    if get("REVLIT_OUTPUT"):
        settings.output = Path(get("REVLIT_OUTPUT")).expanduser()
    return settings

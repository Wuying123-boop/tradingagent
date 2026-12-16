"""``python -m web``: start the Flask front end.

The checkout's .env is loaded before ``tradingagents`` is imported, because
``DEFAULT_CONFIG`` is folded from the environment at import time — the same
order the desktop host uses.
"""

from __future__ import annotations

import os
import sys
from contextlib import suppress
from pathlib import Path


def _project_root() -> Path:
    root = Path(__file__).resolve().parent.parent
    return root if (root / "pyproject.toml").is_file() else Path.cwd()


def main() -> None:
    root = _project_root()
    os.environ.setdefault("TRADINGAGENTS_PROJECT_ROOT", str(root))
    # Relative paths typed in settings (results folders, portfolios) read as
    # the checkout's, the same as running the CLI from its root.
    with suppress(OSError):
        os.chdir(root)
    from dotenv import load_dotenv

    for name in (".env", ".env.enterprise"):
        candidate = root / name
        if candidate.is_file():
            load_dotenv(candidate, override=False)

    from web.app import create_app

    host = os.environ.get("TRADINGAGENTS_WEB_HOST", "127.0.0.1")
    port = int(os.environ.get("TRADINGAGENTS_WEB_PORT", "5050"))
    app = create_app()
    print(f"TradingAgents Web: http://{host}:{port}")
    app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    sys.exit(main())

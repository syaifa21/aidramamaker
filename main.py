"""Entry point aplikasi desktop native Windows: Multi-Agent AI Video Series Studio."""

from __future__ import annotations

import sys
from pathlib import Path

# Pastikan direktori root proyek berada pada sys.path saat dijalankan dari mana saja
ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.config import AppConfig
from ui.app_window import StudioApp


def main() -> None:
    config = AppConfig.load(ROOT_DIR)
    app = StudioApp(config=config)
    app.mainloop()


if __name__ == "__main__":
    main()

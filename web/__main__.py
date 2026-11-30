"""Запуск кабинета: .venv/bin/python -m web  →  http://127.0.0.1:8000"""

import logging
import os

import uvicorn

from web.app import create_app

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    uvicorn.run(
        create_app(),
        host=os.getenv("NAVODKA_HOST", "127.0.0.1"),
        port=int(os.getenv("NAVODKA_PORT", "8000")),
        proxy_headers=True,
    )

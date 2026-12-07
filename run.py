"""Convenience launcher.

Usage:
    python run.py
"""
import os

import uvicorn

if __name__ == "__main__":
    port = int(os.environ.get("SPPG_PORT", "8787"))
    uvicorn.run("app:app", host="0.0.0.0", port=port, reload=False)

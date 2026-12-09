"""
Download the Olist Brazilian e-commerce dataset from Kaggle (about 45 MB zipped, 126 MB unpacked).

    python scripts/download_data.py

Needs a Kaggle API token: kaggle.com -> Settings -> API -> Create New Token (kaggle.json).
Put it at ~/.kaggle/kaggle.json, or set KAGGLE_USERNAME and KAGGLE_KEY.
"""
from __future__ import annotations

import base64
import io
import json
import os
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = "https://www.kaggle.com/api/v1/datasets/download/olistbr/brazilian-ecommerce"


def auth_header() -> dict:
    user, key = os.environ.get("KAGGLE_USERNAME"), os.environ.get("KAGGLE_KEY")
    cfg = Path.home() / ".kaggle" / "kaggle.json"
    if not (user and key) and cfg.exists():
        d = json.loads(cfg.read_text())
        user, key = d["username"], d["key"]
    if not (user and key):
        return {}          # e.g. a proxy that injects credentials
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{key}".encode()).decode()}


def main():
    out = ROOT / "data" / "raw"
    out.mkdir(parents=True, exist_ok=True)
    if len(list(out.glob("olist_*.csv"))) >= 8:
        print("already downloaded")
        return
    with urllib.request.urlopen(urllib.request.Request(URL, headers=auth_header())) as r:
        data = r.read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            if name.endswith(".csv") and "/" not in name:      # only the expected flat CSV files
                (out / name).write_bytes(z.read(name))
    print(f"saved {len(list(out.glob('*.csv')))} CSV files to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

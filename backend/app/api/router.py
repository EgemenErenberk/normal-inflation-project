"""Main API router for the Inflation Research backend.
It aggregates sub‑routers and provides versioned endpoints under ``/api/v1``.
"""

from fastapi import APIRouter, HTTPException
import pandas as pd
from pathlib import Path

router = APIRouter()

# COICOP hierarchy reference data
@router.get("/reference/coicop", tags=["reference"]) 
async def get_coicop_hierarchy():
    # Repository root is four levels up from this file (project root)
    repo_root = Path(__file__).resolve().parents[3]
    csv_path = repo_root / "data" / "coicop_hierarchy.csv"
    if not csv_path.is_file():
        raise HTTPException(status_code=500, detail="CSV file not found")
    df = pd.read_csv(csv_path, dtype=str, keep_default_na=False, na_filter=False)
    return df.to_dict(orient="records")

# Weights reference data (2026)
@router.get("/reference/weights", tags=["reference"]) 
async def get_weights():
    repo_root = Path(__file__).resolve().parents[3]
    csv_path = repo_root / "data" / "weights" / "2026_weights.csv"
    if not csv_path.is_file():
        raise HTTPException(status_code=500, detail="CSV file not found")
    df = pd.read_csv(csv_path, dtype=str, keep_default_na=False, na_filter=False)
    return df.to_dict(orient="records")

# Export as ``api_router`` for inclusion in main app
api_router = router
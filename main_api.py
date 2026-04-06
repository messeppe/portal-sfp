"""
SFP Vault â FastAPI Backend
Endpoints:
  POST /upload        Upload .bin/.hex, parse, store
  GET  /modules       List all stored modules (filterable)
  GET  /modules/{id}  Full parsed detail of one module
  GET  /tables        List EEPROM table definitions per variant
  GET  /search        Full-text search across fields
"""

from fastapi import FastAPI, UploadFile, File, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, HTMLResponse
from pydantic import BaseModel
from typing import Optional, List
import os, uuid, json
from pathlib import Path
from datetime import datetime

# Import our parser
import sys
sys.path.append(str(Path(__file__).parent))
from sfp_parser import detect_and_parse

# âââ In-memory store (replace with PostgreSQL via SQLAlchemy) âââââââââ
# For production: use SQLAlchemy + asyncpg
MODULE_STORE: dict = {}

app = FastAPI(
    title="SFP Vault API",
    description="EEPROM catalog and parser for SFP, SFP28, QSFP28, QSFP-DD",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Strip /api prefix so frontend calls /api/upload â /upload etc.
@app.middleware("http")
async def strip_api_prefix(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        scope = request.scope
        new_path = scope["path"][4:]  # remove "/api"
        scope["path"] = new_path
        scope["raw_path"] = new_path.encode()
    return await call_next(request)

# Serve HTML frontend
_HERE = Path(__file__).parent

@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def index():
    return (_HERE / "sfp-vault-v2.html").read_text()

@app.get("/catalog.html", response_class=HTMLResponse, include_in_schema=False)
async def catalog():
    return (_HERE / "sfp-catalog.html").read_text()

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "./uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


# âââ MODELS ââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

class ModuleSummary(BaseModel):
    id: str
    filename: str
    variant: str
    vendor_name: str
    vendor_pn: str
    vendor_sn: str
    date_code: str
    uploaded_at: str
    size_bytes: int


# âââ UPLOAD ENDPOINT âââââââââââââââââââââââââââââââââââââââââââââââââââ

@app.post("/upload", response_model=dict)
async def upload_module(file: UploadFile = File(...)):
    """
    Accept .bin or .hex SFP EEPROM dump.
    Auto-detects variant (SFP/QSFP28/QSFP-DD) from byte 0x00.
    Returns full parsed JSON.
    """
    if not file.filename.endswith(('.bin', '.hex', '.raw')):
        raise HTTPException(400, "Only .bin, .hex, .raw files accepted")

    raw = await file.read()
    module_id = str(uuid.uuid4())[:8]

    # Save raw file
    save_path = UPLOAD_DIR / f"{module_id}_{file.filename}"
    save_path.write_bytes(raw)

    # Parse
    parsed = detect_and_parse(raw, file.filename)
    parsed["id"] = module_id
    parsed["uploaded_at"] = datetime.utcnow().isoformat()

    # Extract key fields for catalog view
    summary = extract_summary(parsed)
    parsed["summary"] = summary

    # Store (in production: INSERT into PostgreSQL)
    MODULE_STORE[module_id] = parsed

    return parsed


def extract_summary(parsed: dict) -> dict:
    """Pull key identification fields from parsed tables."""
    vendor = pn = sn = date = "â"
    for tbl in parsed.get("tables", []):
        fields = tbl.get("fields", {})
        if "vendor_name" in fields:
            vendor = str(fields["vendor_name"].get("val", "â")).strip()
        if "vendor_part_number" in fields:
            pn = str(fields["vendor_part_number"].get("val", "â")).strip()
        if "vendor_serial" in fields:
            sn = str(fields["vendor_serial"].get("val", "â")).strip()
        if "date_code" in fields:
            date = str(fields["date_code"].get("val", "â")).strip()
    return {
        "vendor_name": vendor, "vendor_pn": pn,
        "vendor_sn": sn,      "date_code": date,
    }


# âââ LIST / FILTER âââââââââââââââââââââââââââââââââââââââââââââââââââââ

@app.get("/modules", response_model=List[dict])
def list_modules(
    variant: Optional[str] = Query(None),
    vendor:  Optional[str] = Query(None),
    search:  Optional[str] = Query(None),
    limit:   int = Query(50, le=200),
    offset:  int = Query(0),
):
    """Return list of all stored modules with optional filtering."""
    modules = list(MODULE_STORE.values())

    if variant:
        modules = [m for m in modules if variant.lower() in m.get("detected_variant","").lower()]
    if vendor:
        modules = [m for m in modules
                   if vendor.lower() in m.get("summary",{}).get("vendor_name","").lower()]
    if search:
        q = search.lower()
        modules = [m for m in modules
                   if q in json.dumps(m).lower()]

    # Return summaries only for list view
    result = []
    for m in modules[offset:offset+limit]:
        s = m.get("summary", {})
        result.append({
            "id":            m.get("id"),
            "filename":      m.get("filename"),
            "variant":       m.get("detected_variant"),
            "vendor_name":   s.get("vendor_name"),
            "vendor_pn":     s.get("vendor_pn"),
            "vendor_sn":     s.get("vendor_sn"),
            "date_code":     s.get("date_code"),
            "uploaded_at":   m.get("uploaded_at"),
            "size_bytes":    m.get("size_bytes"),
        })
    return result


# âââ MODULE DETAIL âââââââââââââââââââââââââââââââââââââââââââââââââââââ

@app.get("/modules/{module_id}")
def get_module(module_id: str):
    """Return full parsed detail of one module, all tables."""
    m = MODULE_STORE.get(module_id)
    if not m:
        raise HTTPException(404, f"Module {module_id} not found")
    return m


# âââ TABLE DEFINITIONS (static reference) ââââââââââââââââââââââââââââââ

EEPROM_TABLE_DEFS = {
    "SFP_SFF8472": [
        {"addr": "A0h 0x00â0x0B", "name": "Base ID Fields",           "std": "SFF-8472 Â§6.1"},
        {"addr": "A0h 0x14â0x3F", "name": "Vendor Info",              "std": "SFF-8472 Â§6.1"},
        {"addr": "A0h 0x40â0x5F", "name": "Extended ID & Options",    "std": "SFF-8472 Â§6.1"},
        {"addr": "A2h 0x00â0x27", "name": "Alarm/Warning Thresholds", "std": "SFF-8472 Â§9"},
        {"addr": "A2h 0x60â0x6F", "name": "DOM Real-time Values",     "std": "SFF-8472 Â§9.3"},
        {"addr": "A2h 0x70â0x7D", "name": "Alarm Flags",              "std": "SFF-8472 Â§9.3"},
    ],
    "QSFP28_SFF8636": [
        {"addr": "Lower 0x00â0x7F", "name": "Module Monitors + Status", "std": "SFF-8636"},
        {"addr": "Upper Pg0 0x80â0xFF","name":"Base ID + Vendor",       "std": "SFF-8636 Â§6.3.6"},
        {"addr": "Upper Pg1",       "name": "Enhanced Options",          "std": "SFF-8636"},
        {"addr": "Upper Pg2",       "name": "Thresholds",                "std": "SFF-8636"},
        {"addr": "Upper Pg3",       "name": "Alarm/Warning Thresholds",  "std": "SFF-8636 Â§6.3.7"},
    ],
    "QSFPDD_CMIS": [
        {"addr": "Lower 0x00â0x7F", "name": "Module Global (CMIS)",    "std": "CMIS 5.2 Â§8.2"},
        {"addr": "Pg 0x00",         "name": "Module Base ID",           "std": "CMIS 5.2 Â§8.4"},
        {"addr": "Pg 0x01",         "name": "Adv Module Controls",      "std": "CMIS 5.2 Â§8.5"},
        {"addr": "Pg 0x02",         "name": "Firmware Info",            "std": "CMIS 5.2 Â§8.6"},
        {"addr": "Pg 0x10",         "name": "Lane Configuration",       "std": "CMIS 5.2 Â§8.8"},
        {"addr": "Pg 0x11",         "name": "Lane Monitors (TX/RX)",    "std": "CMIS 5.2 Â§8.9"},
        {"addr": "Pg 0x12",         "name": "Lane Thresholds",          "std": "CMIS 5.2 Â§8.10"},
        {"addr": "Pg 0x20",         "name": "Custom Vendor Pages",      "std": "Vendor-specific"},
        {"addr": "Pg 0x2F",         "name": "VDM (Vendor Diag Monitor)","std": "CMIS 5.2 Â§8.18"},
    ],
}

@app.get("/tables")
def get_table_definitions(variant: Optional[str] = None):
    """Return EEPROM table structure definitions for given variant."""
    if variant:
        key = {
            "sfp": "SFP_SFF8472",
            "qsfp28": "QSFP28_SFF8636",
            "qsfpdd": "QSFPDD_CMIS",
        }.get(variant.lower(), "SFP_SFF8472")
        return {key: EEPROM_TABLE_DEFS.get(key, [])}
    return EEPROM_TABLE_DEFS


# âââ SEARCH ââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

@app.get("/search")
def search_modules(q: str = Query(..., min_length=2)):
    """Full-text search across all parsed fields."""
    results = []
    ql = q.lower()
    for m in MODULE_STORE.values():
        # Search in serialized JSON
        if ql in json.dumps(m).lower():
            results.append({
                "id":       m.get("id"),
                "filename": m.get("filename"),
                "variant":  m.get("detected_variant"),
                "summary":  m.get("summary", {}),
            })
    return {"query": q, "count": len(results), "results": results}


# âââ HEALTH ââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

@app.get("/health")
def health():
    return {"status": "ok", "modules_loaded": len(MODULE_STORE)}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)

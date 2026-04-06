"""
SFP Vault â EEPROM Parser Backend
Supports: SFP/SFP+ (SFF-8472), QSFP+ (SFF-8436), QSFP28 (SFF-8636), QSFP-DD (CMIS 5.x)
Usage:  python sfp_parser.py module.bin
Output: JSON with all parsed fields per table
"""

import struct
import json
import sys
from pathlib import Path
from dataclasses import dataclass, field, asdict
from typing import Optional

# âââ IDENTIFIER MAP ââââââââââââââââââââââââââââââââââââââââââââââââââââ
IDENTIFIER_MAP = {
    0x01: "GBIC",
    0x02: "Module/Connector soldered",
    0x03: "SFP/SFP+/SFP28",
    0x0C: "QSFP",
    0x0D: "QSFP+",
    0x11: "QSFP28",
    0x18: "QSFP-DD",
    0x19: "OSFP",
    0x1E: "QSFP-DD-800G",
    0x1F: "OSFP-800G",
}

CONNECTOR_MAP = {
    0x01: "SC", 0x02: "FC Style 1", 0x07: "LC",
    0x0B: "Optical Pigtail", 0x0C: "MPO 1x12",
    0x23: "MPO-12", 0x38: "Copper pigtail",
    0x3A: "Copper DAC", 0x3D: "SN (75-ohm 1.0/2.3)",
}

ENCODING_MAP_SFF8472 = {
    0x01: "8B/10B", 0x02: "4B/5B", 0x03: "NRZ",
    0x04: "Manchester", 0x05: "SONET Scrambled",
    0x06: "64B/66B", 0x07: "256B/257B", 0x08: "PAM4",
    0x0B: "256B/257B (NRZ 25G)",
}

COMPLIANCE_EXT_MAP = {
    0x01: "100G AOC (BER 5e-5)", 0x02: "100GBASE-SR4",
    0x03: "100GBASE-LR4", 0x04: "100GBASE-ER4",
    0x07: "100G PSM4 SMF", 0x08: "100G CWDM4",
    0x0B: "100GBASE-CLR4", 0x0C: "100G-SWDM4",
    0x18: "25GBASE-AOC", 0x19: "25GBASE-SR",
    0x1A: "25GBASE-LR", 0x1B: "25GBASE-ER",
    0x1C: "25GBASE-CR",
    0x40: "400GBASE-DR4", 0x41: "400GBASE-FR4",
    0x42: "400GBASE-LR4-6", 0x50: "400G-ZR (OIF)",
}

CMIS_MODULE_STATE = {
    0x01: "ModuleLowPwr", 0x02: "ModulePwrUp", 0x03: "ModuleReady",
    0x04: "ModulePwrDn", 0x05: "ModuleFault",
}

# âââ HELPER FUNCTIONS ââââââââââââââââââââââââââââââââââââââââââââââââââ

def read_string(data: bytes, offset: int, length: int) -> str:
    raw = data[offset:offset+length]
    return raw.decode('ascii', errors='replace').strip()

def read_u16_be(data: bytes, offset: int) -> int:
    return struct.unpack_from('>H', data, offset)[0]

def temp_from_u16(raw: int) -> float:
    """Convert SFF-8472 2's complement fixed-point temperature."""
    if raw & 0x8000:
        raw = raw - 0x10000
    return raw / 256.0

def power_mw_to_dbm(mw: float) -> float:
    import math
    if mw <= 0:
        return -40.0
    return 10 * math.log10(mw)

def vcc_from_u16(raw: int) -> float:
    return raw * 0.0001  # V

def power_from_u16(raw: int) -> float:
    """Returns mW, then convert to dBm."""
    mw = raw * 0.0001
    return mw

def bias_from_u16(raw: int) -> float:
    return raw * 0.002  # mA

# âââ PARSERS âââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def parse_sfp_a0(data: bytes) -> dict:
    """Parse SFP/SFP+/SFP28 A0h page (SFF-8472)."""
    if len(data) < 96:
        return {"error": "Insufficient data for A0h"}

    identifier   = data[0x00]
    connector    = data[0x02]
    encoding     = data[0x08]
    br_nominal   = data[0x09] * 100  # Mbps
    link_len_smf = data[0x0E]        # km
    link_len_om3 = data[0x13]        # x 10m

    ext_compliance = data[0x24] if len(data) > 0x24 else 0

    vendor_name  = read_string(data, 0x14, 16)
    vendor_oui   = f"{data[0x25]:02X}:{data[0x26]:02X}:{data[0x27]:02X}" if len(data) > 0x27 else "â"
    vendor_pn    = read_string(data, 0x28, 16)
    vendor_rev   = read_string(data, 0x38, 4)
    wavelength   = read_u16_be(data, 0x3C) if len(data) > 0x3D else 0

    br_max       = data[0x42] if len(data) > 0x42 else 0
    br_min       = data[0x43] if len(data) > 0x43 else 0
    vendor_sn    = read_string(data, 0x44, 16)
    date_code    = read_string(data, 0x54, 8)
    diag_type    = data[0x5C] if len(data) > 0x5C else 0
    sff8472_comp = data[0x5E] if len(data) > 0x5E else 0

    # Checksum validation CC_BASE (0x00-0x3F -> byte 0x3F)
    cc_base_calc = sum(data[0x00:0x3F]) & 0xFF
    cc_base_stored = data[0x3F] if len(data) > 0x3F else 0
    cc_base_ok = cc_base_calc == cc_base_stored

    cc_ext_calc = sum(data[0x40:0x5F]) & 0xFF
    cc_ext_stored = data[0x5F] if len(data) > 0x5F else 0
    cc_ext_ok = cc_ext_calc == cc_ext_stored

    return {
        "table": "A0h â Base ID + Vendor",
        "standard": "SFF-8472",
        "fields": {
            "identifier":          {"val": IDENTIFIER_MAP.get(identifier, f"0x{identifier:02X}"), "raw": f"0x{identifier:02X}", "offset": "0x00"},
            "connector":           {"val": CONNECTOR_MAP.get(connector, f"0x{connector:02X}"), "raw": f"0x{connector:02X}", "offset": "0x02"},
            "encoding":            {"val": ENCODING_MAP_SFF8472.get(encoding, f"0x{encoding:02X}"), "raw": f"0x{encoding:02X}", "offset": "0x08"},
            "br_nominal_mbps":     {"val": br_nominal, "raw": f"0x{data[0x09]:02X}", "offset": "0x09"},
            "link_len_smf_km":     {"val": link_len_smf, "raw": f"0x{link_len_smf:02X}", "offset": "0x0E"},
            "link_len_om3_10m":    {"val": link_len_om3, "raw": f"0x{link_len_om3:02X}", "offset": "0x13"},
            "ext_compliance":      {"val": COMPLIANCE_EXT_MAP.get(ext_compliance, f"0x{ext_compliance:02X}"), "raw": f"0x{ext_compliance:02X}", "offset": "0x24"},
            "vendor_name":         {"val": vendor_name, "raw": data[0x14:0x24].hex(' '), "offset": "0x14"},
            "vendor_oui":          {"val": vendor_oui, "offset": "0x25"},
            "vendor_part_number":  {"val": vendor_pn, "raw": data[0x28:0x38].hex(' '), "offset": "0x28"},
            "vendor_revision":     {"val": vendor_rev, "offset": "0x38"},
            "wavelength_nm":       {"val": wavelength, "raw": f"{wavelength:04X}", "offset": "0x3C"},
            "br_max_gbps":         {"val": br_max * 0.1, "raw": f"0x{br_max:02X}", "offset": "0x42"},
            "br_min_gbps":         {"val": br_min * 0.1, "raw": f"0x{br_min:02X}", "offset": "0x43"},
            "vendor_serial":       {"val": vendor_sn, "raw": data[0x44:0x54].hex(' '), "offset": "0x44"},
            "date_code":           {"val": date_code, "offset": "0x54"},
            "dom_supported":       {"val": bool(diag_type & 0x40), "raw": f"0x{diag_type:02X}", "offset": "0x5C"},
            "sff8472_compliance":  {"val": f"Rev {sff8472_comp}", "raw": f"0x{sff8472_comp:02X}", "offset": "0x5E"},
            "cc_base_checksum":    {"val": "PASS â" if cc_base_ok else f"FAIL â (expected 0x{cc_base_calc:02X}, got 0x{cc_base_stored:02X})", "offset": "0x3F"},
            "cc_ext_checksum":     {"val": "PASS â" if cc_ext_ok else f"FAIL â", "offset": "0x5F"},
        }
    }


def parse_sfp_a2(data: bytes) -> dict:
    """Parse SFP A2h page â DDM/DOM (SFF-8472 Â§9)."""
    if len(data) < 0x70:
        return {"error": "Insufficient data for A2h DOM"}

    temp_raw  = read_u16_be(data, 0x60)
    vcc_raw   = read_u16_be(data, 0x62)
    bias_raw  = read_u16_be(data, 0x64)
    txpwr_raw = read_u16_be(data, 0x66)
    rxpwr_raw = read_u16_be(data, 0x68)

    temp  = temp_from_u16(temp_raw)
    vcc   = vcc_from_u16(vcc_raw)
    bias  = bias_from_u16(bias_raw)
    txpwr_mw = power_from_u16(txpwr_raw)
    rxpwr_mw = power_from_u16(rxpwr_raw)

    return {
        "table": "A2h â DOM Real-time Monitoring",
        "standard": "SFF-8472 Â§9",
        "fields": {
            "temperature_c":     {"val": round(temp, 2),  "raw": f"{temp_raw:04X}", "offset": "0x60"},
            "vcc_v":             {"val": round(vcc, 4),   "raw": f"{vcc_raw:04X}",  "offset": "0x62"},
            "tx_bias_ma":        {"val": round(bias, 3),  "raw": f"{bias_raw:04X}", "offset": "0x64"},
            "tx_power_mw":       {"val": round(txpwr_mw, 4), "raw": f"{txpwr_raw:04X}", "offset": "0x66"},
            "tx_power_dbm":      {"val": round(power_mw_to_dbm(txpwr_mw), 2)},
            "rx_power_mw":       {"val": round(rxpwr_mw, 4), "raw": f"{rxpwr_raw:04X}", "offset": "0x68"},
            "rx_power_dbm":      {"val": round(power_mw_to_dbm(rxpwr_mw), 2)},
            "alarm_flags":       {"val": f"0x{data[0x70]:02X}{data[0x71]:02X}", "offset": "0x70"},
            "warning_flags":     {"val": f"0x{data[0x7A]:02X}{data[0x7B]:02X}", "offset": "0x7A"},
        }
    }


def parse_qsfp28_lower(data: bytes) -> dict:
    """Parse QSFP28 Lower Memory (SFF-8636)."""
    if len(data) < 0x80:
        return {"error": "Insufficient data"}

    identifier  = data[0x00]
    status      = data[0x01]
    temp_raw    = read_u16_be(data, 0x16)
    vcc_raw     = read_u16_be(data, 0x1A)

    temp = temp_from_u16(temp_raw)
    vcc  = vcc_from_u16(vcc_raw)

    channels = {}
    for ch in range(4):
        rx_raw  = read_u16_be(data, 0x22 + ch * 2)
        tx_raw  = read_u16_be(data, 0x32 + ch * 2)
        bias_raw= read_u16_be(data, 0x2A + ch * 2)
        rx_mw   = power_from_u16(rx_raw)
        tx_mw   = power_from_u16(tx_raw)
        channels[f"ch{ch+1}"] = {
            "rx_power_mw":  round(rx_mw, 4),
            "rx_power_dbm": round(power_mw_to_dbm(rx_mw), 2),
            "tx_power_mw":  round(tx_mw, 4),
            "tx_power_dbm": round(power_mw_to_dbm(tx_mw), 2),
            "tx_bias_ma":   round(bias_from_u16(bias_raw), 3),
        }

    return {
        "table": "Lower Memory â Realtime Monitors",
        "standard": "SFF-8636",
        "fields": {
            "identifier":     {"val": IDENTIFIER_MAP.get(identifier, f"0x{identifier:02X}"), "offset": "0x00"},
            "status":         {"val": f"0x{status:02X}", "offset": "0x01"},
            "temperature_c":  {"val": round(temp, 2), "raw": f"{temp_raw:04X}", "offset": "0x16"},
            "vcc_v":          {"val": round(vcc, 4),  "raw": f"{vcc_raw:04X}",  "offset": "0x1A"},
            "channels":       {"val": channels},
        }
    }


def parse_qsfpdd_lower_cmis(data: bytes) -> dict:
    """Parse QSFP-DD Lower Memory â CMIS 5.x."""
    if len(data) < 0x80:
        return {"error": "Insufficient data"}

    identifier   = data[0x00]
    cmis_rev     = data[0x01]
    module_state = (data[0x02] >> 1) & 0x07
    temp_raw     = read_u16_be(data, 0x0E)
    vcc_raw      = read_u16_be(data, 0x10)

    return {
        "table": "Lower Page â CMIS Module Global",
        "standard": f"CMIS Rev {(cmis_rev >> 4) & 0xF}.{cmis_rev & 0xF}",
        "fields": {
            "identifier":     {"val": IDENTIFIER_MAP.get(identifier, f"0x{identifier:02X}"), "raw": f"0x{identifier:02X}", "offset": "0x00"},
            "cmis_revision":  {"val": f"Rev {(cmis_rev >> 4) & 0xF}.{cmis_rev & 0xF}", "raw": f"0x{cmis_rev:02X}", "offset": "0x01"},
            "module_state":   {"val": CMIS_MODULE_STATE.get(module_state, f"0x{module_state:02X}"), "offset": "0x02"},
            "temperature_c":  {"val": round(temp_from_u16(temp_raw), 2), "raw": f"{temp_raw:04X}", "offset": "0x0E"},
            "vcc_v":          {"val": round(vcc_from_u16(vcc_raw), 4), "raw": f"{vcc_raw:04X}", "offset": "0x10"},
        }
    }


# âââ MAIN DISPATCHER âââââââââââââââââââââââââââââââââââââââââââââââââââ

def detect_and_parse(raw: bytes, filename: str = "module") -> dict:
    identifier = raw[0x00] if len(raw) > 0 else 0
    variant = IDENTIFIER_MAP.get(identifier, "Unknown")

    result = {
        "filename": filename,
        "size_bytes": len(raw),
        "identifier_raw": f"0x{identifier:02X}",
        "detected_variant": variant,
        "tables": []
    }

    if identifier == 0x03:  # SFP/SFP+/SFP28
        a0 = raw[:256] if len(raw) >= 256 else raw
        a2 = raw[256:512] if len(raw) >= 512 else b''
        result["tables"].append(parse_sfp_a0(a0))
        if a2:
            result["tables"].append(parse_sfp_a2(a2))

    elif identifier in (0x0C, 0x0D, 0x11):  # QSFP+/QSFP28
        result["tables"].append(parse_qsfp28_lower(raw))

    elif identifier == 0x18:  # QSFP-DD (CMIS)
        result["tables"].append(parse_qsfpdd_lower_cmis(raw))

    else:
        result["tables"].append({"warning": f"Unknown identifier 0x{identifier:02X}, raw dump available"})

    # Always include raw hex
    result["hex_dump"] = {
        "page_lower": raw[:128].hex(' ') if len(raw) >= 128 else raw.hex(' '),
    }

    return result


def main():
    if len(sys.argv) < 2:
        print("Usage: python sfp_parser.py <file.bin> [output.json]")
        sys.exit(1)

    fpath = Path(sys.argv[1])
    if not fpath.exists():
        print(f"File not found: {fpath}")
        sys.exit(1)

    raw = fpath.read_bytes()

    # Handle hex format
    if fpath.suffix.lower() == '.hex':
        try:
            # Try Intel HEX or pure hex string
            hex_str = fpath.read_text().replace('\n','').replace(' ','').replace(':','')
            raw = bytes.fromhex(hex_str)
        except Exception:
            pass  # fallback to raw bytes

    parsed = detect_and_parse(raw, fpath.name)

    if len(sys.argv) >= 3:
        out = Path(sys.argv[2])
        out.write_text(json.dumps(parsed, indent=2))
        print(f"Written to {out}")
    else:
        print(json.dumps(parsed, indent=2))


if __name__ == "__main__":
    main()

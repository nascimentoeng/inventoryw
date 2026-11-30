"""
llm_client.py - OCR Etiquetas v2 - GAW Whitby
PC local por enquanto. Depois via git para VM.

Uso:
    python llm_client.py --text "KF40977 ... MYR4300033A ... 24 EA"
    python llm_client.py --test

Requisitos:
    pip install openai python-dotenv
    .env com:
        LITELLM_BASE_URL=https://lite.nascimentovinicius.dev/v1
        LITELLM_API_KEY=sua-chave
        LITELLM_MODEL=cloudflare/@cf/meta/llama-3.3-70b-instruct-fp8-fast
    catalog_gaw_whitby.json na mesma pasta

Regras travadas no catalogo v1.5 FINAL:
 - Codigo de interesse = Vesuvius, ex: KA57089190, KF40977, KR00603, KR060603
 - KR00603 e KR060603 sao pecas distintas, ambas existem
 - WELL NOZ = INNER NOZZLE, mesma peca KF40977
 - BOX = BATCH no formato Vesuvius. Handling Unit NAO e box.
 - Box validos: MYR, MYS, 1000 (Batch), RJ (Canada). WG e SZ NAO usam neste cliente.
 - QTY: EA = each = pc.
 - Box pode repetir entre itens do mesmo palete (MYS4450072D).
"""

import json
import os
import re
import sys
import time
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

try:
    from openai import OpenAI
except ImportError:
    print("pip install openai python-dotenv")
    sys.exit(1)

BASE_DIR = Path(__file__).parent
CATALOG_PATH = BASE_DIR / "catalog_gaw_whitby.json"

def load_catalog():
    if not CATALOG_PATH.exists():
        return {"items": [], "box_number": {"prefixes": []}}
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))

CATALOG = load_catalog()
ITEMS_BY_CODE = {it["part_number"]: it for it in CATALOG.get("items", [])}

SYSTEM_PROMPT = """You extract label fields. Return ONLY JSON, no markdown, no explanation.
Fields:
- item_number: Vesuvius code, e.g. KA57089190, KF40977, KR00603, KR060603, KA76196050, KK32601050, KF54283, 9F33301, 9P71902, MT00620, XP05783. Uppercase.
- box_number:
  - If pallet label: MY code, e.g. MYR4300033A, MYS4450072D, MYS5240086K
  - If Vesuvius label: Batch = Box, e.g. 1000575323, 1000814781. Handling Unit (3000...) is NOT box.
  - If Canada label: RJ code, e.g. RJ5222039
  - If gasket small label: null, it has only PO#, no box
- quantity: integer only. EA = each = pc.
Examples:
Input: "KF40977 LT-80 WELL NOZ 50 MYR4300033A Qty 24 EA" -> {"item_number":"KF40977","box_number":"MYR4300033A","quantity":24}
Input: "KR06881200 SYS 120 1000575323 108 EA" -> {"item_number":"KR06881200","box_number":"1000575323","quantity":108}
Input: "MT00620 ACCUCONE RJ5222039 24 pc" -> {"item_number":"MT00620","box_number":"RJ5222039","quantity":24}
Input: "XP05783 PO# GAW-XP05783 QTY 100" -> {"item_number":"XP05783","box_number":null,"quantity":100}
"""

def get_client():
    base_url = os.getenv("LITELLM_BASE_URL", "https://lite.nascimentovinicius.dev/v1")
    api_key = os.getenv("LITELLM_API_KEY", "")
    if not api_key:
        raise RuntimeError("LITELLM_API_KEY nao definida no .env")
    return OpenAI(base_url=base_url, api_key=api_key, timeout=LLM_TIMEOUT)

MODEL = os.getenv("LITELLM_MODEL", "cloudflare/@cf/meta/llama-3.3-70b-instruct-fp8-fast")
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "60"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "3"))

def normalize_item(code: str) -> str:
    if not code:
        return ""
    c = str(code).upper().strip()
    c = re.sub(r"[\s\-\.\/]", "", c)
    m = re.match(r"^([A-Z]+)([0-9O]+)$", c)
    if m:
        c = m.group(1) + m.group(2).replace("O", "0")
    return c

def normalize_box(code):
    if code is None:
        return None
    c = str(code).upper().strip()
    c = re.sub(r"[\s\-\.]", "", c)
    if re.match(r"^1000[0-9O]+$", c):
        c = c.replace("O", "0")
    if re.match(r"^MY[RS][0-9O]+[A-Z]$", c):
        prefix = c[:3]
        suffix = c[-1]
        middle = c[3:-1].replace("O", "0")
        c = prefix + middle + suffix
    if re.match(r"^RJ[0-9O]+$", c):
        c = "RJ" + c[2:].replace("O", "0")
    return c

def fuzzy_item(code: str):
    if code in ITEMS_BY_CODE:
        return code, "exact"
    for cand in ITEMS_BY_CODE:
        if len(cand) != len(code):
            continue
        diff = sum(1 for a, b in zip(cand, code) if a != b)
        if diff == 1:
            return cand, f"fuzzy-1-corrigido {code} -> {cand}"
    return code, "not_in_catalog"

def validate_box(box):
    if box is None:
        return True, "gasket-sem-box-ok"
    if box.startswith("MYR") or box.startswith("MYS"):
        return True, "pallet-MY-ok"
    if box.startswith("1000") and len(box) == 10 and box.isdigit():
        return True, "batch-box-ok"
    if box.startswith("RJ") and len(box) == 9:
        return True, "canada-RJ-ok"
    if box.startswith("WG") or box.startswith("SZ"):
        return False, "WG/SZ nao usam neste cliente GAW Whitby"
    return False, f"prefixo-box-desconhecido {box}"

EXPECTED_QTY_DEFAULT = {1, 20, 24, 108}
# Excecoes por item, com evidencia: gasket XP05783 usa QTY 100 via PO (foto12, TESTS).
EXPECTED_QTY_BY_ITEM = {
    "XP05783": {100},
}

def expected_quantities(item_code: str):
    allowed = set(EXPECTED_QTY_DEFAULT)
    allowed |= set(EXPECTED_QTY_BY_ITEM.get(item_code or "", ()))
    info = ITEMS_BY_CODE.get(item_code or "")
    if info and isinstance(info.get("example_quantity"), int):
        allowed.add(info["example_quantity"])
    return allowed

def validate_quantity(qty, item_code: str):
    if qty is None:
        return False, "quantidade-nao-encontrada"
    allowed = expected_quantities(item_code)
    if qty in allowed:
        return True, "qty-ok"
    return False, f"Suspicious Qty {qty} - expected {sorted(allowed)} for {item_code}"

def extract_with_llm(ocr_text: str, client=None):
    client = client or get_client()
    last_err = None
    for attempt in range(1, LLM_MAX_RETRIES + 1):
        try:
            resp = client.chat.completions.create(
                model=MODEL,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": f"Extract from OCR:\n{ocr_text}"},
                ],
                temperature=0,
                max_tokens=300,
                response_format={"type": "json_object"},
            )
            raw = resp.choices[0].message.content.strip()
            break
        except Exception as e:
            last_err = e
            if attempt < LLM_MAX_RETRIES:
                time.sleep(2 ** (attempt - 1))
    else:
        raise RuntimeError(f"LLM falhou apos {LLM_MAX_RETRIES} tentativas: {last_err}")
    raw = re.sub(r"^```json\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        if not m:
            raise ValueError(f"LLM nao retornou JSON: {raw}")
        data = json.loads(m.group(0))
    return data, raw

def process(ocr_text: str):
    data, raw = extract_with_llm(ocr_text)
    item_raw = str(data.get("item_number", "")).strip()
    box_raw = data.get("box_number")
    qty_raw = data.get("quantity")
    item_norm = normalize_item(item_raw)
    item_final, item_status = fuzzy_item(item_norm)
    box_norm = normalize_box(box_raw) if box_raw else None
    box_ok, box_status = validate_box(box_norm)
    try:
        qty = int(float(str(qty_raw).replace(",", "."))) if qty_raw is not None else None
    except Exception:
        qty = None
    item_info = ITEMS_BY_CODE.get(item_final)
    qty_ok, qty_status = validate_quantity(qty, item_final)
    status = "OK"
    warnings = []
    if item_status != "exact":
        status = "REVIEW"
        warnings.append(item_status)
    if not box_ok:
        status = "REVIEW"
        warnings.append(box_status)
    if not qty_ok:
        status = "REVIEW QTY" if qty is not None else "REVIEW"
        warnings.append(qty_status)
    if item_info is None:
        warnings.append("item-nao-no-catalogo - verificar se e novo item")
    return {
        "item_number": item_final,
        "item_raw_llm": item_raw,
        "item_info": item_info,
        "box_number": box_norm,
        "box_raw_llm": box_raw,
        "quantity": qty,
        "quantity_unit": "EA",
        "status": status,
        "warnings": warnings,
        "box_status": box_status,
        "item_status": item_status,
        "qty_status": qty_status,
        "llm_raw": raw,
        "ocr_text": ocr_text,
    }

TESTS = [
    "KF40977 LT-80 WELL NOZ 50 TS03001T MYR4300033A Gerdau Whitby Qty 24 EA Pack 23/07/24",
    "KR06881200 SYS 120 MTNP-D20 3682-3108 Batch 1000575323 108 EA Made in Poland",
    "MT00620 ACCUCONE 460 x 71MM - 6 W / TP VESUVIUS CANADA INC RJ5222039 24 pc 182 kg",
    "XP05783 PART# XP05783 PO# GAW-XP05783 NOV QTY: 100 MFG: 11/15/25",
    "KF54283 LT80T5 Inner Nozzle Handling Unit 3000259252 Batch 1000817288 Quantity 20 EA",
    "9F33301 ACC-CB-IN-SS-SF-SF-3000- Batch 1000814782 QUANTITY 1 EA",
    "KA76196050 LG22 DP D50 3361/3292 MYS4450072D Gerdau Whitby Qty 20 EA Pack 08/11/24",
    "KR060603 SYS 120 UPPER PLATE MYS5240086K Gerdau Whitby Qty 24 EA",
]

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", type=str, help="Texto OCR para extrair")
    ap.add_argument("--test", action="store_true", help="Roda testes com fotos reais")
    args = ap.parse_args()
    if args.test:
        for t in TESTS:
            print("\n---")
            print("OCR:", t)
            try:
                r = process(t)
                print(f"-> {r['item_number']} | box {r['box_number']} | qty {r['quantity']} EA | {r['status']} | {r['warnings']}")
                if r["item_info"]:
                    print(f"   Catalogo: {r['item_info']['description']}")
            except Exception as e:
                print("ERRO:", e)
    elif args.text:
        r = process(args.text)
        print(json.dumps(r, indent=2, ensure_ascii=False))
    else:
        print("Use --text '...' ou --test")

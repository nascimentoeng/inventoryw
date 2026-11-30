"""
app_v2_ui_en_v6.py - Inventory Gerdau Whitby - FULL VESUVIUS + ADMIN
- Aba SCAN: igual v5, chumbo, nenhum botao branco, limpa upload
- Aba ADMIN - DATABASE: nova
  * Lista tudo que ja foi para o database (resultados_gaw.json)
  * Filtro por data longa: Ultimos 7 dias, 30 dias, Tudo, ou data customizada De/Ate
  * Busca por codigo / box / filename
  * Editar codigo/box/qty, Deletar registro
  * Baixar CSV so do periodo filtrado (download, nao cria arquivo no servidor)
  * Cada upload agora salva com uploaded_at (data/hora) para poder filtrar por data
"""

import asyncio, base64, io, os, secrets, sys, json, csv
from pathlib import Path
from datetime import datetime, date, timedelta
from fastapi.responses import PlainTextResponse
from nicegui import app, ui, run

BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))
from llm_client import process as llm_process, CATALOG
from db import load_db, save_db
import pytesseract
from PIL import Image, ImageEnhance
import cv2, numpy as np

queue = asyncio.Queue()
processing = False
results = []
total_queued = 0
CATALOG_CODES = sorted([it["part_number"] for it in CATALOG.get("items", [])])

# ===== AUTH - HTTP Basic em todas as rotas (SCAN + ADMIN) =====
# .env e carregado pelo import do llm_client acima, entao ADMIN_PASSWORD ja esta disponivel.
ADMIN_USER = "admin"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
if not ADMIN_PASSWORD:
    raise SystemExit("ADMIN_PASSWORD nao definida no .env - o app nao sobe sem login. Veja .env.example.")

async def _basic_auth(request, call_next):
    auth = request.headers.get("authorization", "")
    ok = False
    if auth.startswith("Basic "):
        try:
            user, _, pwd = base64.b64decode(auth[6:]).decode("utf-8").partition(":")
            ok = secrets.compare_digest(user, ADMIN_USER) and secrets.compare_digest(pwd, ADMIN_PASSWORD)
        except Exception:
            ok = False
    if not ok:
        return PlainTextResponse("Login required", status_code=401, headers={"WWW-Authenticate": "Basic"})
    return await call_next(request)

# NiceGUI re-executa este script por pagina (script-mode); registrar 1x so,
# senao da "Cannot add middleware after an application has started".
if not any(getattr(m.kwargs.get("dispatch"), "__name__", "") == "_basic_auth"
           for m in app.user_middleware):
    app.middleware("http")(_basic_auth)

# --- PALETA VESUVIUS ---
DARK = "#1E1E1E"
PAGE_BG = "#2B2B2B"
LEAD = "#4A4A4A"
LEAD_LIGHT = "#5C5C5C"
RED = "#E30613"
GRAY_BORDER = "#6E6E6E"
GRAY_TEXT = "#D9D9D9"
WHITE = "#FFFFFF"

upload_input = None
upload_container = None
_clear_task = None
db_records = []

def log(msg: str):
    print(f"[APP] {msg}", flush=True)

# ===== DATABASE - JSON local com escrita atomica + backup (db.py) =====
db_records = load_db()

def check_quality(data: bytes):
    arr = np.frombuffer(data, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if img is None:
        return False, ["Could not open image"], 0
    blur = cv2.Laplacian(img, cv2.CV_64F).var()
    warns = []
    if blur < 80:
        warns.append(f"Blurry (blur {blur:.0f}) - retake photo, focus on Qty")
    mean = float(img.mean())
    if mean > 210:
        warns.append("Too bright / flash glare")
    if mean < 45:
        warns.append("Too dark")
    return len(warns)==0, warns, blur

def ocr_text(data: bytes):
    img = Image.open(io.BytesIO(data))
    if img.mode != "L":
        img = img.convert("L")
    big = img.resize((img.width*2, img.height*2), Image.LANCZOS)
    big = ImageEnhance.Contrast(big).enhance(1.4)
    big = ImageEnhance.Sharpness(big).enhance(1.6)
    t1 = pytesseract.image_to_string(img, lang="eng", config="--psm 6").strip()
    t2 = pytesseract.image_to_string(big, lang="eng", config="--psm 6").strip()
    s1 = t1.upper().count("EA")+t1.upper().count("QTY")
    s2 = t2.upper().count("EA")+t2.upper().count("QTY")
    return t2 if s2>=s1 else t1

def do_one_sync(data: bytes, filename: str):
    ok_q, warn_q, blur = check_quality(data)
    ocr = ocr_text(data)
    if not ocr:
        raise RuntimeError("Empty OCR")
    ocr_llm = "RULES: Qty = number before EA/pc, on Qty line. Never date, never weight. Expected: 1,20,24,108.\n--- OCR ---\n"+ocr
    r = llm_process(ocr_llm)
    r["filename"]=filename
    r["image_b64"]=base64.b64encode(data).decode()
    r["ocr_text"]=ocr
    r["photo_quality"]={"ok":ok_q,"warnings":warn_q,"blur":round(float(blur),1)}
    if not ok_q:
        r["warnings"]=(r.get("warnings") or [])+warn_q
        if r["status"]=="OK":
            r["status"]="OK - POOR PHOTO"
    # Qty ja validada por item no llm_process (validate_quantity); aqui so reflete o status.
    # qty None (nao encontrada) tambem cai em REVIEW QTY, como antes.
    if r.get("qty_status") != "qty-ok":
        r["status"]="REVIEW QTY"
    if r["item_number"] not in CATALOG_CODES:
        r["warnings"]=(r.get("warnings") or [])+[f"Code {r['item_number']} not in catalogue"]
        if r["status"]=="OK":
            r["status"]="REVIEW CODE"
    return r

def update_counters():
    ok = sum(1 for r in results if r["status"].startswith("OK"))
    rev = len(results)-ok
    counter_ok.set_text(f"OK: {ok}")
    counter_rev.set_text(f"REVIEW: {rev}")
    counter_total.set_text(f"Total: {len(results)}/{total_queued}")
    bottom_actions.set_visibility(len(results) > 0)

def clear_form():
    global total_queued
    results.clear()
    total_queued = 0
    while not queue.empty():
        try:
            queue.get_nowait()
        except:
            break
    results_container.clear()
    update_counters()
    progress.set_value(0)
    status_label.set_text("Form cleared - ready for next batch")
    log("Form cleared after upload")

def upload_to_database():
    if not results:
        ui.notify("Nothing to upload - list is empty", type="warning")
        return
    now = datetime.now().isoformat(timespec="seconds")
    new_recs = []
    for r in results:
        rec = {
            "uploaded_at": now,
            "date": now[:10],
            "filename": r["filename"],
            "item_number": r.get("item_number_corrected") or r["item_number"],
            "box_number": r.get("box_number_corrected") or r["box_number"],
            "quantity": int(r.get("quantity_corrected") or r["quantity"] or 0),
            "status": r["status"],
            "ocr_text": r.get("ocr_text","")[:500],
        }
        new_recs.append(rec)
    # APPEND, nao sobrescreve - assim admin consegue ver datas longas
    db_records.extend(new_recs)
    save_db(db_records)
    count = len(new_recs)
    ui.notify(f"Uploaded {count} records to database", type="positive")
    log(f"Upload to database: {count} records at {now} - total DB now {len(db_records)}")
    clear_form()
    refresh_admin()

def download_csv():
    if not results:
        ui.notify("Nothing to download - list is empty", type="warning")
        return
    output = io.StringIO()
    w = csv.DictWriter(output, fieldnames=["filename","item_number","box_number","quantity","quantity_corrected","status"])
    w.writeheader()
    for r in results:
        w.writerow({"filename":r["filename"],"item_number":r.get("item_number_corrected") or r["item_number"],"box_number":r.get("box_number_corrected") or r["box_number"],"quantity":r["quantity"],"quantity_corrected":r.get("quantity_corrected",""),"status":r["status"]})
    csv_bytes = output.getvalue().encode("utf-8")
    ui.download(csv_bytes, "Inventory_Gerdau_Whitby.csv")
    log(f"CSV download: {len(results)} rows")

def delete_one(r, card):
    if r in results:
        results.remove(r)
    try:
        card.delete()
    except:
        pass
    update_counters()
    status_label.set_text(f"Deleted {r['filename']} - {len(results)} left")
    ui.notify(f"Deleted {r['filename']}", type="warning")
    log(f"Deleted {r['filename']}")

# ===== ADMIN =====
def get_filtered_admin():
    """Aplica filtros de data + busca"""
    try:
        df = admin_date_from.value
    except:
        df = None
    try:
        dt = admin_date_to.value
    except:
        dt = None
    try:
        q = (admin_search.value or "").strip().lower()
    except:
        q = ""
    out = []
    for r in db_records:
        d = str(r.get("date") or r.get("uploaded_at","")[:10])
        if df and d < str(df):
            continue
        if dt and d > str(dt):
            continue
        if q:
            hay = f"{r.get('item_number','')} {r.get('box_number','')} {r.get('filename','')}".lower()
            if q not in hay:
                continue
        out.append(r)
    # Mais recente primeiro
    out.sort(key=lambda x: str(x.get("uploaded_at","")), reverse=True)
    return out

def download_admin_csv():
    filtered = get_filtered_admin()
    if not filtered:
        ui.notify("No records in this filter", type="warning")
        return
    output = io.StringIO()
    w = csv.DictWriter(output, fieldnames=["uploaded_at","date","filename","item_number","box_number","quantity","status"])
    w.writeheader()
    for r in filtered:
        w.writerow({k: r.get(k,"") for k in ["uploaded_at","date","filename","item_number","box_number","quantity","status"]})
    ui.download(output.getvalue().encode("utf-8"), "Inventory_Gerdau_Whitby_ADMIN.csv")
    log(f"Admin CSV download: {len(filtered)} rows")

def refresh_admin():
    if admin_container is None:
        return
    filtered = get_filtered_admin()
    total_qty = sum(int(r.get("quantity") or 0) for r in filtered)
    admin_stats.set_text(f"Showing {len(filtered)} / {len(db_records)} records  |  Total Qty: {total_qty} EA")
    admin_container.clear()
    with admin_container:
        if not filtered:
            ui.label("No records in this filter. Upload in SCAN tab or change dates.").classes("text-lg").style(f"color: {GRAY_TEXT}")
            return
        for rec in filtered:
            card = ui.card().classes("w-full p-4 rounded-xl").style(f"background-color: {LEAD}; color: {WHITE}; border: 1px solid {GRAY_BORDER}")
            with card:
                with ui.row().classes("w-full items-center gap-4 flex-wrap"):
                    with ui.column().classes("gap-0 flex-1 min-w-[260px]"):
                        ui.label(f"{rec.get('date','')}  -  {rec.get('uploaded_at','')[:19]}").classes("text-sm").style(f"color: {GRAY_TEXT}")
                        ui.label(f"{rec.get('item_number','')}  |  Box {rec.get('box_number','')}  |  Qty {rec.get('quantity','')} EA").classes("text-lg font-bold").style(f"color: {WHITE}")
                        ui.label(f"{rec.get('filename','')}  |  {rec.get('status','')}").classes("text-sm").style(f"color: {GRAY_TEXT}")
                    # Edit / Delete por registro - admin
                    def make_edit(rec=rec):
                        with ui.dialog() as dlg, ui.card().classes("p-6 gap-3").style(f"background-color: {LEAD}; color: {WHITE}; min-width: 380px"):
                            ui.label(f"Edit record - {rec.get('filename','')}").classes("text-xl font-bold").style(f"color: {WHITE}")
                            e_code = ui.input(label="Item Code", value=str(rec.get("item_number",""))).classes("w-full").props("dark")
                            e_box = ui.input(label="Box / Batch", value=str(rec.get("box_number",""))).classes("w-full").props("dark")
                            e_qty = ui.number(label="Qty EA", value=float(rec.get("quantity") or 0), format="%.0f").classes("w-full").props("dark")
                            with ui.row().classes("gap-3"):
                                def do_save(rec=rec, ec=e_code, eb=e_box, eq=e_qty, dlg=dlg):
                                    rec["item_number"] = ec.value.strip()
                                    rec["box_number"] = eb.value.strip()
                                    rec["quantity"] = int(eq.value or 0)
                                    rec["status"] = "OK - EDITED IN ADMIN"
                                    save_db(db_records)
                                    dlg.close()
                                    refresh_admin()
                                    ui.notify("Record updated", type="positive")
                                ui.button("SAVE", icon="save", on_click=do_save).classes("px-6 py-3 rounded-lg").style(f"background-color: {RED}; color: {WHITE}")
                                ui.button("CANCEL", icon="close", on_click=dlg.close).classes("px-6 py-3 rounded-lg").style(f"background-color: {DARK}; color: {WHITE}; border: 1px solid {GRAY_BORDER}")
                        dlg.open()
                    def make_delete(rec=rec):
                        if rec in db_records:
                            db_records.remove(rec)
                            save_db(db_records)
                            refresh_admin()
                            ui.notify(f"Deleted {rec.get('filename','')}", type="warning")
                    ui.button("EDIT", icon="edit", on_click=make_edit).classes("px-4 py-2 rounded-lg").style(f"background-color: {DARK}; color: {WHITE}; border: 1px solid {GRAY_BORDER}")
                    ui.button("DELETE", icon="delete", on_click=make_delete).classes("px-4 py-2 rounded-lg").style(f"background-color: {DARK}; color: {WHITE}; border: 1px solid {RED}")

def set_preset(days):
    today = date.today()
    if days is None:
        admin_date_from.set_value("")
        admin_date_to.set_value("")
    else:
        admin_date_from.set_value(str(today - timedelta(days=days)))
        admin_date_to.set_value(str(today))
    refresh_admin()

# ===== FIX V5: RECRIA O UPLOAD =====
def build_upload():
    global upload_input
    if upload_container is None:
        return
    upload_container.clear()
    with upload_container:
        upload_input = ui.upload(label="DRAG PHOTOS HERE  or  CLICK TO CHOOSE", on_upload=on_upload, auto_upload=True, multiple=True).classes("w-full text-lg rounded-xl p-6").props("dark").style(f"background-color: {LEAD}; color: {WHITE}; border: 2px dashed {RED}")
    log("Upload area rebuilt - clean")

async def _delayed_clear_upload():
    await asyncio.sleep(1.0)
    try:
        if upload_input is not None:
            upload_input.run_method('reset')
    except Exception as ex:
        log(f"reset() failed, will rebuild: {ex}")
    build_upload()

def schedule_clear_upload():
    global _clear_task
    try:
        if _clear_task is not None and not _clear_task.done():
            _clear_task.cancel()
    except:
        pass
    _clear_task = asyncio.create_task(_delayed_clear_upload())

async def worker():
    global processing
    if processing:
        return
    processing=True
    try:
        while not queue.empty():
            data, filename = await queue.get()
            idx=len(results)+1
            log(f"Processing {idx}/{total_queued} - {filename}")
            status_label.set_text(f"Processing {idx}/{total_queued} - {filename}...")
            progress.set_value(len(results)/max(1,total_queued))
            try:
                r = await run.io_bound(do_one_sync, data, filename)
                results.append(r)
                log(f"OK {filename}: {r['item_number']} / {r['box_number']} / {r['quantity']} - {r['status']}")
                with results_container:
                    is_ok = r["status"].startswith("OK")
                    border = "#2ECC71" if is_ok else "#FFA726"
                    card = ui.card().classes("w-full p-4 rounded-xl").style(f"background-color: {LEAD}; color: {WHITE}; border: 2px solid {border}")
                    with card:
                        with ui.row().classes("w-full items-start gap-4 flex-wrap"):
                            ui.image(f"data:image/jpeg;base64,{r['image_b64']}").classes("w-56 h-56 object-contain bg-white border rounded-lg")
                            with ui.column().classes("flex-1 min-w-[280px] gap-1"):
                                ui.label(f"{filename}").classes("text-sm").style(f"color: {GRAY_TEXT}")
                                status_color = "#7ED957" if is_ok else "#FFA726"
                                ui.label(f"{r['status']}").classes("text-2xl font-bold").style(f"color: {status_color}")
                                ui.label(f"Extracted: {r['item_number']} | Box {r['box_number']} | Qty {r['quantity']} EA").classes("text-lg font-bold").style(f"color: {WHITE}")
                                if r["photo_quality"]["warnings"]:
                                    ui.label(f"Photo: {'; '.join(r['photo_quality']['warnings'])}").classes("text-base font-bold").style("color: #FF6B6B")
                                ui.label("CODE").classes("text-xs font-bold mt-3").style(f"color: {GRAY_TEXT}")
                                code_select = ui.select(CATALOG_CODES, value=r["item_number"] if r["item_number"] in CATALOG_CODES else None, label="Select correct code").classes("w-full text-lg").props("dark")
                                code_input = ui.input(label="Or type new code", value=r["item_number"] if r["item_number"] not in CATALOG_CODES else "").classes("w-full text-lg").props("dark")
                                ui.label("BOX / BATCH").classes("text-xs font-bold mt-3").style(f"color: {GRAY_TEXT}")
                                box_input = ui.input(label="Box", value=str(r["box_number"])).classes("w-full text-lg").props("dark")
                                ui.label("QUANTITY (EA)").classes("text-xs font-bold mt-3").style(f"color: {GRAY_TEXT}")
                                with ui.row().classes("items-center gap-2"):
                                    qty_input = ui.number(label="Qty", value=float(r["quantity"] or 0), format="%.0f").classes("w-32 text-2xl").props("dark")
                                    ui.label("EA").classes("text-2xl font-bold").style(f"color: {WHITE}")
                                with ui.row().classes("gap-3 mt-3"):
                                    def save_corr(r=r, cs=code_select, ci=code_input, bi=box_input, qi=qty_input):
                                        new_code = ci.value.strip() if ci.value and ci.value.strip() else cs.value
                                        r["item_number_corrected"]=new_code
                                        r["box_number_corrected"]=bi.value.strip()
                                        r["quantity_corrected"]=str(int(qi.value)) if qi.value is not None else ""
                                        r["status"]="OK - CORRECTED"
                                        log(f"CORRECTED {r['filename']}: {r['item_number']}->{new_code} box->{bi.value} qty->{qi.value}")
                                        ui.notify(f"{r['filename']} corrected", type="positive")
                                        update_counters()
                                    ui.button("SAVE CORRECTION", icon="save", on_click=save_corr).classes("text-lg px-6 py-3 rounded-lg").style(f"background-color: {RED}; color: {WHITE}")
                                    ui.button("DELETE PHOTO", icon="delete", on_click=lambda r=r, card=card: delete_one(r, card)).classes("text-lg px-6 py-3 rounded-lg").style(f"background-color: {DARK}; color: {WHITE}; border: 1px solid {RED}")
                                if r.get("item_info"):
                                    ui.label(f"{r['item_info']['description']}").classes("text-sm mt-2").style(f"color: {GRAY_TEXT}")
                                if r["warnings"]:
                                    ui.label(f"{', '.join(r['warnings'])}").classes("text-sm mt-1").style("color: #FFA726")
                                with ui.expansion("See what OCR read").classes("mt-2 w-full").style(f"color: {WHITE}"):
                                    ui.label(r["ocr_text"]).classes("text-sm whitespace-pre-wrap p-3 rounded").style(f"background-color: {DARK}; color: {WHITE}")
                update_counters()
                progress.set_value(len(results)/max(1,total_queued))
                status_label.set_text(f"Done {len(results)}/{total_queued}")
            except Exception as ex:
                log(f"ERROR {filename}: {ex}")
                status_label.set_text(f"Error {filename}: {ex}")
            queue.task_done()
    finally:
        processing=False

async def on_upload(e):
    global total_queued
    fobj=getattr(e,"file",None)
    filename=getattr(fobj,"name",None) or getattr(e,"name","photo.jpg")
    data=None
    if fobj is not None:
        for attr in ["content","data"]:
            v=getattr(fobj,attr,None)
            if isinstance(v,(bytes,bytearray)):
                data=bytes(v); break
        if data is None and hasattr(fobj,"read"):
            res=fobj.read()
            import inspect
            if inspect.isawaitable(res):
                res=await res
            data=bytes(res)
        if data is None and hasattr(fobj,"file"):
            res=fobj.file.read()
            import inspect
            if inspect.isawaitable(res):
                res=await res
            data=bytes(res)
    if data is None:
        return
    total_queued+=1
    await queue.put((data,filename))
    status_label.set_text(f"In queue: {total_queued} photos - processing one by one...")
    schedule_clear_upload()
    asyncio.create_task(worker())

# ===== CSS GLOBAL =====
ui.add_head_html(f"""
<style>
  body, .q-page {{ background-color: {PAGE_BG} !important; color: {WHITE} !important; }}
  .q-card {{ background-color: {LEAD} !important; color: {WHITE} !important; }}
  .q-field__native, .q-field__input, .q-field__label {{ color: {WHITE} !important; }}
  .q-field__control {{ background-color: {DARK} !important; }}
  .q-uploader {{ background-color: {LEAD} !important; color: {WHITE} !important; border: 2px dashed {RED} !important; }}
  .q-uploader__header {{ background-color: {DARK} !important; color: {WHITE} !important; }}
  .q-uploader__header .q-btn {{ background-color: {LEAD} !important; color: {WHITE} !important; }}
  .q-linear-progress {{ background-color: {LEAD} !important; }}
  .q-linear-progress__track {{ background-color: {RED} !important; }}
  .q-expansion-item__header {{ color: {WHITE} !important; }}
  .q-tab {{ color: {GRAY_TEXT} !important; }}
  .q-tab--active {{ color: {WHITE} !important; }}
  .q-tabs__indicator {{ background-color: {RED} !important; }}
</style>
""")

LOGO_PATH = BASE_DIR / "vesuvius_logo.jpg"
with ui.header().classes("text-white").style(f"background-color: {DARK}; border-bottom: 4px solid {RED}"):
    with ui.row().classes("w-full items-center gap-4 px-4 py-2"):
        if LOGO_PATH.exists():
            ui.image(str(LOGO_PATH)).classes("h-12 w-12 object-contain bg-white rounded-full p-1")
        else:
            with ui.element("div").classes("h-12 w-12 rounded-full flex items-center justify-center").style(f"background-color: {LEAD}; border: 2px solid {RED}"):
                ui.label("V").classes("text-2xl font-bold text-white")
        with ui.column().classes("gap-0"):
            ui.label("Inventory Gerdau Whitby").classes("text-2xl font-bold leading-none").style(f"color: {WHITE}")
            ui.label("OCR Labels - GAW Whitby  |  Photo Only  |  Catalogue v1.5").classes("text-sm").style(f"color: {GRAY_TEXT}")
        ui.space()
        ui.label("VESUVIUS").classes("text-sm tracking-widest").style(f"color: {GRAY_TEXT}")

with ui.column().classes("w-full max-w-5xl mx-auto px-4 py-4 gap-4").style(f"background-color: {PAGE_BG}; color: {WHITE}"):
    # ===== ABAS =====
    with ui.tabs().classes("w-full").style(f"background-color: {DARK}; color: {WHITE}") as tabs:
        tab_scan = ui.tab("SCAN", icon="photo_camera")
        tab_admin = ui.tab("ADMIN - DATABASE", icon="storage")

    with ui.tab_panels(tabs, value=tab_scan).classes("w-full").style(f"background-color: {PAGE_BG}"):
        # ===== ABA SCAN =====
        with ui.tab_panel(tab_scan).classes("w-full gap-4").style(f"background-color: {PAGE_BG}"):
            ui.label("1. Photograph the label straight on, in focus, without flash.").classes("text-lg").style(f"color: {WHITE}")
            ui.label("2. Drag photos here. The app reads one by one.").classes("text-lg").style(f"color: {WHITE}")
            ui.label("3. Check and correct if needed. Upload at the end.").classes("text-lg").style(f"color: {WHITE}")

            with ui.row().classes("w-full gap-3"):
                with ui.card().classes("flex-1 p-4 text-center").style(f"background-color: {LEAD}; border: 1px solid #2ECC71"):
                    counter_ok = ui.label("OK: 0").classes("text-2xl font-bold").style("color: #7ED957")
                with ui.card().classes("flex-1 p-4 text-center").style(f"background-color: {LEAD}; border: 1px solid #FFA726"):
                    counter_rev = ui.label("REVIEW: 0").classes("text-2xl font-bold").style("color: #FFA726")
                with ui.card().classes("flex-1 p-4 text-center").style(f"background-color: {LEAD}; border: 1px solid {GRAY_BORDER}"):
                    counter_total = ui.label("Total: 0/0").classes("text-2xl font-bold").style(f"color: {WHITE}")

            status_label = ui.label("Waiting for photos...").classes("text-xl font-bold mt-2").style(f"color: {WHITE}")
            progress = ui.linear_progress(value=0).classes("w-full h-3")

            upload_container = ui.column().classes("w-full gap-2")
            build_upload()
            ui.button("CLEAR UPLOAD AREA", icon="clear", on_click=build_upload).classes("text-sm px-4 py-2 rounded-lg self-end").style(f"background-color: {LEAD}; color: {WHITE}; border: 1px solid {GRAY_BORDER}")

            with ui.row().classes("gap-3"):
                ui.button("UPLOAD TO DATABASE", icon="cloud_upload", on_click=upload_to_database).classes("text-lg px-6 py-3 rounded-lg").style(f"background-color: {RED}; color: {WHITE}; min-width: 260px")
                ui.button("DOWNLOAD CSV", icon="download", on_click=download_csv).classes("text-lg px-6 py-3 rounded-lg").style(f"background-color: {LEAD}; color: {WHITE}; border: 1px solid {GRAY_BORDER}; min-width: 220px")

            ui.label("Results - scroll down, correct and click SAVE CORRECTION").classes("text-xl font-bold mt-4").style(f"color: {WHITE}")
            results_container = ui.column().classes("w-full gap-4")

            bottom_actions = ui.row().classes("gap-3 mt-6 pt-4 w-full").style(f"border-top: 2px solid {RED}")
            with bottom_actions:
                ui.label("Done reviewing?").classes("text-lg font-bold self-center").style(f"color: {WHITE}")
                ui.button("UPLOAD TO DATABASE", icon="cloud_upload", on_click=upload_to_database).classes("text-lg px-6 py-3 rounded-lg").style(f"background-color: {RED}; color: {WHITE}; min-width: 260px")
                ui.button("DOWNLOAD CSV", icon="download", on_click=download_csv).classes("text-lg px-6 py-3 rounded-lg").style(f"background-color: {LEAD}; color: {WHITE}; border: 1px solid {GRAY_BORDER}; min-width: 220px")
            bottom_actions.set_visibility(False)

        # ===== ABA ADMIN =====
        with ui.tab_panel(tab_admin).classes("w-full gap-4").style(f"background-color: {PAGE_BG}"):
            ui.label("Database Administration").classes("text-2xl font-bold").style(f"color: {WHITE}")
            ui.label("Edit, delete and extract data from longer periods. Every Upload to Database adds a date stamp.").classes("text-lg").style(f"color: {GRAY_TEXT}")

            # Filtros de data longa
            with ui.card().classes("w-full p-4 gap-3").style(f"background-color: {LEAD}; border: 1px solid {GRAY_BORDER}"):
                ui.label("Filter by date").classes("text-lg font-bold").style(f"color: {WHITE}")
                with ui.row().classes("gap-3 flex-wrap items-end"):
                    admin_date_from = ui.date(value="").classes("").props("dark")
                    admin_date_from.label = "From"
                    admin_date_to = ui.date(value="").classes("").props("dark")
                    admin_date_to.label = "To"
                    admin_search = ui.input(label="Search code / box / filename", placeholder="ex: 9P71902 or 1000999154").classes("flex-1 min-w-[220px]").props("dark")
                    ui.button("FILTER", icon="filter_alt", on_click=refresh_admin).classes("px-6 py-3 rounded-lg").style(f"background-color: {RED}; color: {WHITE}")
                with ui.row().classes("gap-2 flex-wrap"):
                    ui.button("LAST 7 DAYS", icon="date_range", on_click=lambda: set_preset(7)).classes("px-4 py-2 rounded-lg").style(f"background-color: {DARK}; color: {WHITE}; border: 1px solid {GRAY_BORDER}")
                    ui.button("LAST 30 DAYS", icon="date_range", on_click=lambda: set_preset(30)).classes("px-4 py-2 rounded-lg").style(f"background-color: {DARK}; color: {WHITE}; border: 1px solid {GRAY_BORDER}")
                    ui.button("LAST 90 DAYS", icon="date_range", on_click=lambda: set_preset(90)).classes("px-4 py-2 rounded-lg").style(f"background-color: {DARK}; color: {WHITE}; border: 1px solid {GRAY_BORDER}")
                    ui.button("ALL", icon="all_inclusive", on_click=lambda: set_preset(None)).classes("px-4 py-2 rounded-lg").style(f"background-color: {DARK}; color: {WHITE}; border: 1px solid {GRAY_BORDER}")
                    ui.button("DOWNLOAD CSV OF THIS FILTER", icon="download", on_click=download_admin_csv).classes("px-4 py-2 rounded-lg").style(f"background-color: {LEAD}; color: {WHITE}; border: 1px solid {GRAY_BORDER}")

            admin_stats = ui.label(f"Showing {len(db_records)} records").classes("text-xl font-bold").style(f"color: {WHITE}")
            admin_container = ui.column().classes("w-full gap-3")
            # Carrega lista inicial
            refresh_admin()

if __name__ in {"__main__", "__mp_main__"}:
    ui.run(title="Inventory Gerdau Whitby", host=os.getenv("HOST", "0.0.0.0"),
           port=int(os.getenv("PORT", "8080")), reload=False)

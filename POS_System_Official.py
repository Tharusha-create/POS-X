# -*- coding: utf-8 -*-
# Bale Shop POS - Returns + Coupons + Invoice barcode
# (keep the rest of your comments)

import os
import shutil
import sqlite3
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from datetime import datetime, timedelta
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.graphics.barcode import code128 as rl_code128
from reportlab.graphics.shapes import Circle
from reportlab.graphics import renderPDF
from reportlab.lib import colors
import barcode
from barcode.writer import ImageWriter
from barcode.codex import Code128
from PIL import Image, ImageDraw, ImageTk
import json
import sys
import re
import hashlib
import reportlab.pdfbase.pdfdoc as pdfdoc

# --- START: MD5 patch ---
def _md5_compat(data=b""):
    h = hashlib.md5()
    if data:
        h.update(data)
    return h
pdfdoc.md5 = _md5_compat
# --- END: MD5 patch ---

# --- START: PyInstaller-safe path setup ---
# DATA_DIR = read-only bundled assets (_MEIPASS). BASE_DIR = writable (exe folder or script folder).
if hasattr(sys, "_MEIPASS"):
    DATA_DIR = sys._MEIPASS
    BASE_DIR = os.path.dirname(sys.executable)  # where POS-X.exe lives (writable)
    sys.path.append(DATA_DIR)
else:
    DATA_DIR = BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def app_path(*parts):
    return os.path.join(BASE_DIR, *parts)
# --- END: PyInstaller-safe path setup ---

# Paths / globals
DB_FILE = app_path("bale_shop.db")
BILLS_FOLDER = app_path("Bills")
BARCODE_FOLDER = app_path("Barcodes")
LOGO_FOLDER = app_path("Assets")
SPLASH_IMAGE = os.path.join(LOGO_FOLDER, "splash.png")
APP_ICON = os.path.join(LOGO_FOLDER, "app.ico")
CONFIG_FILENAME = "bale_shop_window_state.json"

for folder in (BILLS_FOLDER, BARCODE_FOLDER, LOGO_FOLDER):
    os.makedirs(folder, exist_ok=True)

# escpos availability
try:
    from escpos.printer import Network, Usb
    escpos_available = True
except Exception:
    escpos_available = False

def print_receipt_escpos(settings, job_fn):
    """
    settings: dict from load_printer_settings()
    job_fn: function that receives an escpos printer instance and writes the receipt
    """
    if not escpos_available:
        return False, "python-escpos not installed"

    mode = (settings or {}).get("mode", "none")
    try:
        if mode == "network":
            ip = settings.get("ip") or ""
            port = int(settings.get("port") or 9100)
            if not ip:
                return False, "Printer IP not set"
            p = Network(ip, port=port, timeout=10)
        elif mode == "usb":
            vend = settings.get("usb_vendor")
            prod = settings.get("usb_product")
            if not vend or not prod:
                return False, "USB vendor/product not set"

            def _to_int(val):
                if val is None or val == "":
                    return None
                s = str(val).strip().lower()
                return int(s, 16) if s.startswith("0x") else int(s)

            idVendor = _to_int(vend)
            idProduct = _to_int(prod)
            in_ep = _to_int(settings.get("usb_in_ep"))
            out_ep = _to_int(settings.get("usb_out_ep"))

            usb_args = {"idVendor": idVendor, "idProduct": idProduct}
            if in_ep is not None:
                usb_args["in_ep"] = in_ep
            if out_ep is not None:
                usb_args["out_ep"] = out_ep

            p = Usb(**usb_args)
        else:
            return False, "Printer mode is 'none'"

        try:
            job_fn(p)
            return True, ""
        finally:
            try:
                p.close()
            except Exception:
                pass
    except Exception as e:
        return False, str(e)


try:
    import winsound
    def beep():
        winsound.Beep(1000, 150)
except Exception:
    import os as _os
    def beep():
        try:
            _os.system('echo -n "\a"')
        except:
            pass # Fails in some environments

import customtkinter as ctk
ctk.set_appearance_mode("System")
ctk.set_default_color_theme("green")

def get_config_path():
    if sys.platform == "win32":
        base = os.getenv("APPDATA", os.path.expanduser("~"))
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.getenv("XDG_CONFIG_HOME", os.path.join(os.path.expanduser("~"), ".config"))
    folder = os.path.join(base, "BaleShopPOS")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, CONFIG_FILENAME)

def load_all_window_states():
    try:
        with open(get_config_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {}

def save_all_window_states(states):
    try:
        with open(get_config_path(), "w", encoding="utf-8") as f:
            json.dump(states, f, indent=2)
    except Exception:
        pass

class WindowStateManager:
    def __init__(self):
        self.states = load_all_window_states()
        self._debounce_timers = {}

    def _clamp_geometry(self, x, y, w, h):
        try:
            sw = tk._default_root.winfo_screenwidth()
            sh = tk._default_root.winfo_screenheight()
        except Exception:
            sw, sh = 1920, 1080
        w = max(200, min(w, sw))
        h = max(100, min(h, sh))
        x = max(0, min(x, max(0, sw - 50)))
        y = max(0, min(y, max(0, sh - 50)))
        return x, y, w, h

    def attach(self, win, window_key, notebook=None):
        if not win or not window_key:
            return
        state = self.states.get(window_key, {})
        try:
            default_w, default_h = 900, 600
            if state.get("state") == "zoomed":
                try:
                    win.geometry(f"{default_w}x{default_h}")
                    win.update_idletasks()
                    win.state("zoomed")
                except Exception:
                    try:
                        sw = win.winfo_screenwidth()
                        sh = win.winfo_screenheight()
                        win.geometry(f"{sw}x{sh}+0+0")
                    except Exception:
                        pass
            else:
                x = int(state.get("x", 50))
                y = int(state.get("y", 50))
                w = int(state.get("width", default_w))
                h = int(state.get("height", default_h))
                x, y, w, h = self._clamp_geometry(x, y, w, h)
                try:
                    win.geometry(f"{w}x{h}+{x}+{y}")
                except Exception:
                    try:
                        win.geometry(f"{w}x{h}")
                    except Exception:
                        pass
        except Exception:
            pass

        if notebook and isinstance(notebook, ttk.Notebook):
            try:
                lt = int(state.get("last_tab", 0))
                lt = max(0, min(lt, notebook.index("end") - 1))
                notebook.select(lt)
            except Exception:
                pass

            def on_tab_changed(event=None, w=win, key=window_key):
                try:
                    self.states.setdefault(key, {})["last_tab"] = notebook.index(notebook.select())
                    save_all_window_states(self.states)
                except Exception:
                    pass

            try:
                notebook.bind("<<NotebookTabChanged>>", on_tab_changed)
            except Exception:
                pass

        def _on_configure(event=None, w=win, key=window_key):
            try:
                try:
                    if w.state() == "iconic":
                        return
                except Exception:
                    pass
                st = "normal"
                try:
                    st = "zoomed" if w.state() == "zoomed" else "normal"
                except Exception:
                    st = "normal"
                if st == "zoomed":
                    self.states.setdefault(key, {})["state"] = "zoomed"
                else:
                    geom = w.geometry().split("+")
                    if len(geom) >= 3:
                        wh = geom[0]
                        x = int(geom[1])
                        y = int(geom[2])
                        try:
                            ww, hh = map(int, wh.split("x"))
                        except Exception:
                            ww, hh = (w.winfo_width(), w.winfo_height())
                        x, y, ww, hh = self._clamp_geometry(x, y, ww, hh)
                        s = self.states.setdefault(key, {})
                        s.update({"x": x, "y": y, "width": ww, "height": hh, "state": "normal"})
                if w in self._debounce_timers and self._debounce_timers[w]:
                    try:
                        w.after_cancel(self._debounce_timers[w])
                    except Exception:
                        pass
                try:
                    self._debounce_timers[w] = w.after(400, lambda: save_all_window_states(self.states))
                except Exception:
                    save_all_window_states(self.states)
            except Exception:
                pass

        try:
            win.bind("<Configure>", _on_configure)
        except Exception:
            pass

        try:
            orig_close = win.protocol("WM_DELETE_WINDOW")
        except Exception:
            orig_close = None

        def _on_close(w=win, key=window_key):
            try:
                try:
                    if w.state() == "zoomed":
                        self.states.setdefault(key, {})["state"] = "zoomed"
                    else:
                        geom = w.geometry().split("+")
                        if len(geom) >= 3:
                            wh = geom[0]
                            x = int(geom[1])
                            y = int(geom[2])
                            try:
                                ww, hh = map(int, wh.split("x"))
                            except Exception:
                                ww, hh = (w.winfo_width(), w.winfo_height())
                            x, y, ww, hh = self._clamp_geometry(x, y, ww, hh)
                            s = self.states.setdefault(key, {})
                            s.update({"x": x, "y": y, "width": ww, "height": hh, "state": "normal"})
                except Exception:
                    pass
                try:
                    if notebook and isinstance(notebook, ttk.Notebook):
                        self.states.setdefault(key, {})["last_tab"] = notebook.index(notebook.select())
                except Exception:
                    pass
                save_all_window_states(self.states)
            except Exception:
                pass
            try:
                if orig_close and callable(orig_close):
                    orig_close()
                else:
                    try:
                        w.destroy()
                    except Exception:
                        pass
            except Exception:
                try:
                    w.destroy()
                except Exception:
                    pass

        try:
            win.protocol("WM_DELETE_WINDOW", _on_close)
        except Exception:
            try:
                win.bind("<Destroy>", lambda e: save_all_window_states(self.states))
            except Exception:
                pass

window_state_mgr = None

conn = sqlite3.connect(DB_FILE)
db = conn.cursor()

def ensure_column(table, col, coldef):
    db.execute(f"PRAGMA table_info({table})")
    cols = [r[1] for r in db.fetchall()]
    if col not in cols:
        try:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {coldef}")
            conn.commit()
        except Exception:
            pass

db.execute('''
CREATE TABLE IF NOT EXISTS items (
    code TEXT PRIMARY KEY,
    description TEXT,
    cost REAL,
    sell_price REAL,
    stock INTEGER
)
''')
db.execute('''
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    parent_id INTEGER,
    UNIQUE(name, parent_id),
    FOREIGN KEY(parent_id) REFERENCES categories(id) ON DELETE CASCADE
)
''')
ensure_column("items", "category_id", "INTEGER")

db.execute('''
CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT,
    code TEXT,
    description TEXT,
    quantity INTEGER,
    sell_price REAL,
    cost REAL,
    discount REAL,
    total REAL,
    profit REAL
)
''')
ensure_column("sales", "applied_offer_id", "INTEGER")
ensure_column("sales", "additional_fee", "REAL")
ensure_column("sales", "additional_info", "TEXT")
ensure_column("sales", "invoice_no", "TEXT")
ensure_column("sales", "coupon_code", "TEXT")
ensure_column("sales", "coupon_discount", "REAL")
# --- START: අලුතින් එකතු කරන්න ---
ensure_column("bill_settings", "show_shop_name_on_bill", "INTEGER DEFAULT 1")
# --- END: අලුතින් එකතු කරන්න ---

db.execute('''
CREATE TABLE IF NOT EXISTS special_offers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    description TEXT,
    start_date TEXT,
    end_date TEXT,
    min_quantity INTEGER DEFAULT 1,
    discount_type TEXT,
    discount_value REAL,
    status TEXT DEFAULT 'active',
    created_by TEXT,
    created_at TEXT
)
''')

db.execute('''
CREATE TABLE IF NOT EXISTS special_offer_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    offer_id INTEGER,
    item_code TEXT,
    item_name TEXT,
    original_price REAL,
    FOREIGN KEY (offer_id) REFERENCES special_offers(id) ON DELETE CASCADE
)
''')

db.execute('''
CREATE TABLE IF NOT EXISTS returns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_date TEXT,
    processed_by TEXT,
    reason TEXT,
    total_refund REAL,
    status TEXT,
    created_at TEXT
)
''')
db.execute('''
CREATE TABLE IF NOT EXISTS return_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    return_id INTEGER,
    sale_id INTEGER,
    product_code TEXT,
    description TEXT,
    qty_returned INTEGER,
    unit_price REAL,
    refund_amount REAL,
    FOREIGN KEY(return_id) REFERENCES returns(id) ON DELETE CASCADE
)
''')
db.execute('''
CREATE TABLE IF NOT EXISTS stock_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_code TEXT,
    qty_change INTEGER,
    type TEXT,
    ref_id INTEGER,
    date TEXT
)
''')

db.execute('''
CREATE TABLE IF NOT EXISTS coupons (
    code TEXT PRIMARY KEY,
    type TEXT DEFAULT 'fixed',
    value REAL,
    created_at TEXT,
    expires_at TEXT,
    used INTEGER DEFAULT 0,
    used_at TEXT,
    used_invoice_no TEXT,
    printed_info TEXT,
    note TEXT,
    cancelled INTEGER DEFAULT 0
)
''')

db.execute('''
CREATE TABLE IF NOT EXISTS refunds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_no TEXT,
    amount REAL,
    method TEXT,
    created_at TEXT,
    note TEXT
)
''')

db.execute('''
CREATE TABLE IF NOT EXISTS bill_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    logo_path TEXT,
    shop_name TEXT,
    address TEXT,
    phone TEXT,
    updated_at TEXT
)
''')
db.execute("SELECT COUNT(*) FROM bill_settings")
if db.fetchone()[0] == 0:
    db.execute("INSERT INTO bill_settings (id, logo_path, shop_name, address, phone, updated_at) VALUES (1, '', 'THE BALE SHOP', 'No 27, Mathale road, Galewela', '0778878220', ?)",
               (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),))
conn.commit()

db.execute('''
CREATE TABLE IF NOT EXISTS printer_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    mode TEXT DEFAULT 'none',
    ip TEXT,
    port INTEGER,
    usb_vendor TEXT,
    usb_product TEXT,
    usb_in_ep TEXT,
    usb_out_ep TEXT
)
''')
db.execute("SELECT COUNT(*) FROM printer_settings")
if db.fetchone()[0] == 0:
    db.execute("INSERT INTO printer_settings (id, mode) VALUES (1, 'none')")
conn.commit()

for folder in (BILLS_FOLDER, BARCODE_FOLDER, LOGO_FOLDER):
    if not os.path.exists(folder):
        os.makedirs(folder)

def format_currency(x):
    try:
        return f"{float(x):.2f}"
    except Exception:
        return str(x)

def generate_barcode_image(code, save_path_without_ext, barcode_type="code128"):
    try:
        BAR = barcode.get_barcode_class("code128")
        my_code = BAR(code, writer=ImageWriter(), add_checksum=False)
        filename = my_code.save(save_path_without_ext)
        return filename
    except Exception:
        return None

def parse_datetime_input(txt):
    txt = txt.strip()
    if not txt:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y-%m-%dT%H:%M"):
        try:
            dt = datetime.strptime(txt, fmt)
            if fmt == "%Y-%m-%d":
                dt = datetime(dt.year, dt.month, dt.day, 0, 0, 0)
            return dt
        except Exception:
            continue
    return None

def now_iso():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def time_based_invoice_no():
    return datetime.now().strftime("INV%Y%m%d%H%M%S")

def get_matching_codes(prefix):
    pl = f"{prefix}%"
    try:
        db.execute("""
            SELECT items.code, items.description, items.sell_price, items.stock
            FROM items
            LEFT JOIN categories ON items.category_id = categories.id
            WHERE items.code LIKE ? OR items.description LIKE ? OR categories.name LIKE ?
            LIMIT 10
        """, (pl, pl, pl))
        return db.fetchall()
    except Exception:
        db.execute(
            "SELECT code, description, sell_price, stock FROM items WHERE code LIKE ? OR description LIKE ? LIMIT 10",
            (pl, pl),
        )
        return db.fetchall()

def insert_category(name, parent_id=None):
    name = name.strip()
    if not name:
        return None
    try:
        db.execute("INSERT INTO categories (name, parent_id) VALUES (?, ?)", (name, parent_id))
        conn.commit()
        return db.lastrowid
    except sqlite3.IntegrityError:
        db.execute("SELECT id FROM categories WHERE name=? AND (parent_id IS ? OR parent_id = ?)", (name, parent_id, parent_id))
        r = db.fetchone()
        return r[0] if r else None
    except Exception:
        return None

def load_all_categories():
    db.execute("SELECT id, name, parent_id FROM categories")
    return db.fetchall()

def get_category_path(cat_id, cat_map=None):
    if cat_id is None:
        return "Uncategorized"
    if cat_map is None:
        cats = load_all_categories()
        cat_map = {c[0]: {"name": c[1], "parent": c[2]} for c in cats}
    parts = []
    cur = cat_id
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        info = cat_map.get(cur)
        if not info:
            break
        parts.append(info["name"])
        cur = info["parent"]
    return " > ".join(reversed(parts)) if parts else "Uncategorized"

def get_category_choices_for_combobox():
    cats = load_all_categories()
    cat_map = {c[0]: {"name": c[1], "parent": c[2]} for c in cats}
    choices = [("Uncategorized", None)]
    for cid in cat_map.keys():
        choices.append((get_category_path(cid, cat_map), cid))
    return sorted(choices, key=lambda x: x[0].lower())

def load_bill_settings():
    db.execute("SELECT logo_path, shop_name, address, phone, show_shop_name_on_bill FROM bill_settings WHERE id = 1")
    r = db.fetchone()
    if r:
        return {
            "logo_path": r[0] or "",
            "shop_name": r[1] or "THE BALE SHOP",
            "address": r[2] or "",
            "phone": r[3] or "",
            "show_shop_name_on_bill": bool(r[4]) if r[4] is not None else True
        }
    return {"logo_path":"", "shop_name":"THE BALE SHOP", "address":"", "phone":"", "show_shop_name_on_bill": True}

def save_bill_settings(lp, sn, ad, ph, show_name):
    db.execute("UPDATE bill_settings SET logo_path=?, shop_name=?, address=?, phone=?, show_shop_name_on_bill=?, updated_at=? WHERE id = 1",
               (lp, sn, ad, ph, 1 if show_name else 0, now_iso()))
    conn.commit()

def load_printer_settings():
    db.execute("SELECT mode, ip, port, usb_vendor, usb_product, usb_in_ep, usb_out_ep FROM printer_settings WHERE id = 1")
    r = db.fetchone()
    if r:
        return {
            "mode": r[0] or "none",
            "ip": r[1] or "",
            "port": r[2] or 9100,
            "usb_vendor": r[3] or "",
            "usb_product": r[4] or "",
            "usb_in_ep": r[5] or "",
            "usb_out_ep": r[6] or ""
        }
    return {"mode":"none","ip":"","port":9100,"usb_vendor":"","usb_product":"","usb_in_ep":"","usb_out_ep":""}

def save_printer_settings(mode, ip, port, usb_vendor, usb_product, usb_in_ep, usb_out_ep):
    db.execute("""
        UPDATE printer_settings SET mode=?, ip=?, port=?, usb_vendor=?, usb_product=?, usb_in_ep=?, usb_out_ep=? WHERE id = 1
    """, (mode, ip, port, usb_vendor, usb_product, usb_in_ep, usb_out_ep))
    conn.commit()

def auto_update_expired_offers():
    try:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db.execute("""
            UPDATE special_offers
            SET status = 'expired'
            WHERE status = 'active' AND end_date < ?
        """, (now,))
        conn.commit()
    except Exception:
        pass

auto_update_expired_offers()

def get_active_offers_for_item(code, qty):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("""
        SELECT so.id, so.name, so.start_date, so.end_date, so.min_quantity, so.discount_type, so.discount_value
        FROM special_offers so
        JOIN special_offer_items soi ON soi.offer_id = so.id
        WHERE soi.item_code = ?
          AND so.status = 'active'
          AND so.start_date <= ?
          AND so.end_date >= ?
          AND so.min_quantity <= ?
    """, (code, now, now, qty))
    rows = db.fetchall()
    offers = []
    for r in rows:
        offers.append({
            "id": r[0],
            "name": r[1],
            "start_date": r[2],
            "end_date": r[3],
            "min_quantity": r[4],
            "discount_type": r[5],
            "discount_value": r[6]
        })
    return offers

def choose_best_offer_for_item(code, sell_price, qty, manual_disc_per_piece=0.0):
    offers = get_active_offers_for_item(code, qty)
    best_offer_id = None
    best_discount = 0.0
    for o in offers:
        if o["discount_type"] == "percentage":
            d = float(sell_price) * float(o["discount_value"]) / 100.0
        else: # fixed_price
            # The discount value *is* the new price. The discount is the difference.
            d = max(0.0, float(sell_price) - float(o["discount_value"]))
        if d > best_discount:
            best_discount = d
            best_offer_id = o["id"]

    if manual_disc_per_piece and manual_disc_per_piece > best_discount:
        return (None, float(manual_disc_per_piece))

    return (best_offer_id, float(best_discount))

def validate_coupon(code):
    code = (code or "").strip()
    if not code:
        return False, "No coupon code", None
    db.execute("SELECT code, type, value, expires_at, used, cancelled FROM coupons WHERE code=?", (code,))
    r = db.fetchone()
    if not r:
        return False, "Coupon not found", None
    _, ctype, val, exp, used, cancel = r
    if cancel:
        return False, "Coupon cancelled", None
    if used:
        return False, "Coupon already used", None
    if exp:
        dt = parse_datetime_input(exp)
        if dt and datetime.now() > dt:
            return False, "Coupon expired", None
    if ctype not in ("fixed",):
        return False, "Coupon type not supported", None
    return True, "", {"code": code, "type": ctype, "value": float(val or 0.0)}

def mark_coupon_used(code, inv):
    db.execute("UPDATE coupons SET used=1, used_at=?, used_invoice_no=? WHERE code=?", (now_iso(), inv, code))
    conn.commit()

def create_coupon_fixed(amount, note="Store credit"):
    code = datetime.now().strftime("CPN%Y%m%d%H%M%S")
    created_at = now_iso()
    exp = (datetime.now() + timedelta(days=180)).strftime("%Y-%m-%d %H:%M:%S")
    db.execute("""
        INSERT INTO coupons (code, type, value, created_at, expires_at, used, cancelled, note)
        VALUES (?, 'fixed', ?, ?, ?, 0, 0, ?)
    """, (code, amount, created_at, exp, note))
    conn.commit()
    return code, exp

def record_refund(inv, amount, method="cash", note=""):
    db.execute("INSERT INTO refunds (invoice_no, amount, method, created_at, note) VALUES (?, ?, ?, ?, ?)",
               (inv, amount, method, now_iso(), note))
    conn.commit()

FONT_LARGE = ("Helvetica", 18)
FONT_LARGE_BOLD = ("Helvetica", 20, "bold")
FONT_MED = ("Helvetica", 14)
FONT_MED_BOLD = ("Helvetica", 14, "bold")
FONT_SMALL = ("Helvetica", 12)
BTN_FONT = ("Helvetica", 15, "bold")
ENTRY_FONT = ("Helvetica", 14)
TREE_FONT = ("Helvetica", 13)
TREE_HEADING_FONT = ("Helvetica", 14)
ROW_HEIGHT = 34

def bring_window_front(win, parent=None, delay_ms=150):
    try:
        if parent:
            try:
                win.transient(parent)
            except Exception:
                pass
        try:
            win.deiconify()
        except Exception:
            pass
        try:
            win.lift()
        except Exception:
            pass
        try:
            win.focus_force()
        except Exception:
            pass
        try:
            win.attributes("-topmost", True)
            win.after(delay_ms, lambda: win.attributes("-topmost", False))
        except Exception:
            try:
                win.after(delay_ms, lambda: win.lift())
            except:
                pass
    except Exception:
        pass

def show_splash(root, image_path=SPLASH_IMAGE, duration_ms=3500):
    splash = ctk.CTkToplevel(root)
    splash.overrideredirect(True)

    w, h = 900, 500
    splash.configure(fg_color="black")

    sw = splash.winfo_screenwidth()
    sh = splash.winfo_screenheight()
    splash.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//2}")

    frame = ctk.CTkFrame(splash, fg_color="black", corner_radius=0)
    frame.pack(fill="both", expand=True)

    if image_path and os.path.exists(image_path):
        try:
            img = ctk.CTkImage(
                light_image=Image.open(image_path),
                dark_image=Image.open(image_path),
                size=(w, h)
            )
            lbl = ctk.CTkLabel(frame, image=img, text="", fg_color="transparent")
            lbl.pack(fill="both", expand=True)
        except Exception:
            ctk.CTkLabel(frame, text="Loading...", font=("Helvetica", 18, "bold")).pack(expand=True)
    else:
        ctk.CTkLabel(frame, text="Loading...", font=("Helvetica", 18, "bold")).pack(expand=True)

    splash.after(duration_ms, splash.destroy)
    splash.lift()
    splash.focus_force()
    return splash

def toggle_maximize(win):
    try:
        if getattr(win, "_is_maximized", False):
            win._is_maximized = False
            try:
                win.state('normal')
            except:
                win.geometry("900x600")
        else:
            win._is_maximized = True
            try:
                win.state('zoomed')
            except:
                sw = win.winfo_screenwidth()
                sh = win.winfo_screenheight()
                win.geometry(f"{sw}x{sh}+0+0")
    except Exception:
        pass

def add_window_controls(win):
    def _place():
        try:
            f = ctk.CTkFrame(win, fg_color="transparent")
            try:
                f.place(relx=1.0, rely=0.0, anchor="ne", x=-10, y=6)
            except Exception:
                try:
                    f.place(relx=1.0, rely=0.0, anchor="ne")
                except Exception:
                    try:
                        f.pack(side="top", anchor="ne", pady=4, padx=4)
                    except Exception:
                        pass

            btn_min = ctk.CTkButton(
                f, text="_", width=30, height=24, corner_radius=4,
                fg_color="#d1d5db", hover_color="#9ca3af", text_color="#111827",
                command=lambda: win.iconify()
            )
            btn_max = ctk.CTkButton(
                f, text="◻", width=30, height=24, corner_radius=4,
                fg_color="#d1d5db", hover_color="#9ca3af", text_color="#111827",
                command=lambda: toggle_maximize(win)
            )
            btn_min.pack(side="left", padx=2)
            btn_max.pack(side="left", padx=2)
        except Exception:
            pass

    try:
        win.update_idletasks()
    except Exception:
        pass
    win.after(50, _place)

class BaleShop:
    def __init__(self, root):
        self.root = root
        self.root.title("POS-X Point Of Sale System")
        self.root.geometry("1150x720")
        global window_state_mgr
        try:
            if window_state_mgr:
                window_state_mgr.attach(self.root, "MainWindow")
        except Exception:
            pass

        self.print_width_mm = ctk.IntVar(value=80)
        self.bill_items = []
        self.total_price = 0.0
        self.total_discount = 0.0
        self.net_total_lines = 0.0
        self.net_total = 0.0
        self.sales_summary_win = None
        self.adjust_quantity_mode = False

        self.bill_settings = load_bill_settings()
        self.logo_preview_img = None

        style = ttk.Style()
        style.configure("Treeview", font=TREE_FONT, rowheight=ROW_HEIGHT)
        style.configure("Treeview.Heading", font=TREE_HEADING_FONT)

        self.root.grid_rowconfigure(1, weight=1)
        self.root.grid_columnconfigure(0, weight=1)

        self.additional_fee_var = tk.DoubleVar(value=0.0)
        self.additional_info_var = tk.StringVar(value="")
        self.coupon_code_var = tk.StringVar(value="")
        self.applied_coupons = [] 
        self.coupon_discount = 0.0

        self.create_widgets()
        try:
            self.root.bind_all('<KeyPress-plus>', self._on_plus_key)
            self.root.bind_all('<KeyPress-KP_Add>', self._on_plus_key)
            self.root.bind_all('<F2>', self._on_f2)
            self.root.bind_all('<F3>', self._on_f3)
            self.root.bind_all('<Control-d>', self._on_ctrl_d)
            self.root.bind_all('<F10>', self._on_f10)
            self.root.bind_all('<F12>', self._on_f12)
            self.root.bind_all('<F9>', self._on_f9)
            self.root.bind_all('<F11>', self._on_f11)
            self.root.bind_all('<Up>', self._on_arrow_up)
            self.root.bind_all('<Down>', self._on_arrow_down)
            self.root.bind_all('<Control-c>', self._on_ctrl_c)
            self.root.bind_all('<Control-r>', self._on_ctrl_r)
            self.root.bind_all('<Control-a>', self._on_ctrl_a)
        except Exception:
            pass

        self.load_items_for_suggestion()
        self.update_totals_labels()

    def create_widgets(self):
        top = ctk.CTkFrame(self.root, fg_color="#f7f9fc")
        top.grid(row=0, column=0, sticky="ew", padx=14, pady=12)
        top.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(top, text="Item Code / Desc:", anchor="w", font=FONT_MED).grid(row=0, column=0, sticky="w", padx=(6,6))
        self.code_var = tk.StringVar()
        self.code_entry = ctk.CTkEntry(top, textvariable=self.code_var, width=420, font=ENTRY_FONT)
        self.code_entry.grid(row=0, column=1, sticky="ew", padx=(0,8))
        self.code_entry.bind("<KeyRelease>", self.on_code_type)
        self.code_entry.bind("<Return>", self.on_code_enter)
        self.code_entry.focus_set()

        self.suggest_box = tk.Listbox(top, height=6, font=FONT_SMALL, bg="#FFFFFF", selectbackground="#a7f3d0")
        self.suggest_box.grid(row=1, column=1, sticky="ew", pady=(8,0), padx=(0,8))
        self.suggest_box.bind("<<ListboxSelect>>", self.on_suggest_select)
        self.suggest_box.bind("<Return>", self.on_suggest_enter)
        self.suggest_box.bind("<Up>", self._suggest_up)
        self.suggest_box.bind("<Down>", self._suggest_down)

        ctk.CTkLabel(top, text="Quantity:", anchor="w", font=FONT_MED).grid(row=0, column=2, sticky="w", padx=(10,6))
        self.qty_var = tk.IntVar(value=1)
        self.qty_entry = ctk.CTkEntry(top, textvariable=self.qty_var, width=100, font=ENTRY_FONT)
        self.qty_entry.grid(row=0, column=3, sticky="w")
        try:
            self.qty_entry.bind("<Up>", self._qty_up)
            self.qty_entry.bind("<Down>", self._qty_down)
            self.qty_entry.bind("<Return>", lambda e: self.add_item_to_bill())
        except Exception:
            pass

        ctk.CTkLabel(top, text="Discount (per piece):", anchor="w", font=FONT_MED).grid(row=0, column=4, sticky="w", padx=(10,6))
        self.disc_var = tk.DoubleVar(value=0.0)
        self.disc_entry = ctk.CTkEntry(top, textvariable=self.disc_var, width=140, font=ENTRY_FONT)
        self.disc_entry.grid(row=0, column=5, sticky="w")
        try:
            self.disc_entry.bind("<Return>", lambda e: self.add_item_to_bill())
        except Exception:
            pass

        self.preview_var = tk.StringVar()
        ctk.CTkLabel(top, textvariable=self.preview_var, text_color="#0b7285", font=FONT_MED).grid(row=0, column=6, sticky="w", padx=(12,0))

        ctk.CTkButton(top, text="Add to Bill", command=self.add_item_to_bill, width=200, height=44,
                      fg_color="#0ea5a4", hover_color="#0891b2", font=BTN_FONT).grid(row=0, column=7, padx=14)

        actions_frame = ctk.CTkFrame(top, fg_color="#ffffff")
        actions_frame.grid(row=2, column=0, columnspan=8, sticky="ew", pady=(10, 0))
        actions_frame.grid_columnconfigure((0,1,2,3,4), weight=1)

        btn_w = 220
        btn_h = 48
        ctk.CTkButton(actions_frame, text="Add / Remove Item", command=self.manage_items,
                      width=btn_w, height=btn_h, fg_color="#059669", hover_color="#047857", font=BTN_FONT).grid(row=0, column=0, padx=8, pady=6, sticky="ew")
        ctk.CTkButton(actions_frame, text="Sales Summary / Item Overview", command=self.sales_summary_window,
                      width=btn_w, height=btn_h, fg_color="#2563eb", hover_color="#1e40af", font=BTN_FONT).grid(row=0, column=1, padx=8, pady=6, sticky="ew")
        ctk.CTkButton(actions_frame, text="Barcodes", command=self.barcode_settings,
                      width=btn_w, height=btn_h, fg_color="#06b6d4", hover_color="#0891b2", font=BTN_FONT).grid(row=0, column=2, padx=8, pady=6, sticky="ew")
        ctk.CTkButton(actions_frame, text="Special Offer", command=self.special_offer_window,
                      width=btn_w, height=btn_h, fg_color="#f59e0b", hover_color="#d97706", font=BTN_FONT).grid(row=0, column=3, padx=8, pady=6, sticky="ew")
        ctk.CTkButton(actions_frame, text="Return", command=self.open_return_window,
                      width=btn_w, height=btn_h, fg_color="#ef4444", hover_color="#dc2626", font=BTN_FONT).grid(row=0, column=4, padx=8, pady=6, sticky="ew")

        tree_frame = ctk.CTkFrame(self.root, fg_color="#fff")
        tree_frame.grid(row=1, column=0, sticky="nsew", padx=14, pady=(6,6))
        tree_frame.grid_rowconfigure(0, weight=1)
        tree_frame.grid_columnconfigure(0, weight=1)

        columns = ("code", "desc", "sell", "qty", "discount", "total")
        self.tree = ttk.Treeview(tree_frame, columns=columns, show="headings")
        for col, heading in zip(columns, ("Code", "Description", "Sell Price", "Qty", "Discount", "Total")):
            self.tree.heading(col, text=heading)
            if col == "desc":
                self.tree.column(col, width=520)
            elif col in ("sell", "total"):
                self.tree.column(col, width=140, anchor="e")
            else:
                self.tree.column(col, width=100, anchor="center")
        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscroll=vsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<Button-3>", self.on_right_click)
        self.tree.bind("<Double-1>", self.on_item_double_click)

        bottom = ctk.CTkFrame(self.root, fg_color="#eef2ff")
        bottom.grid(row=2, column=0, sticky="ew", padx=14, pady=12)
        bottom.grid_columnconfigure(0, weight=1)
        bottom.grid_columnconfigure(1, weight=1)
        bottom.grid_columnconfigure(2, weight=1)
        bottom.grid_columnconfigure(3, weight=0)

        totals_left = ctk.CTkFrame(bottom, fg_color="#eef2ff")
        totals_left.grid(row=0, column=0, sticky="w", padx=(6,12))
        totals_left.grid_columnconfigure(0, weight=0)
        totals_left.grid_columnconfigure(1, weight=0)

        ctk.CTkLabel(totals_left, text="Sub Total :", font=FONT_LARGE_BOLD).grid(row=0, column=0, sticky="w", padx=(0,4))
        self.total_label = ctk.CTkLabel(totals_left, text="0.00", font=FONT_LARGE_BOLD, text_color="#065f46")
        self.total_label.grid(row=0, column=1, sticky="w", padx=(6,30))

        ctk.CTkLabel(totals_left, text="Total Discount :", font=FONT_LARGE_BOLD).grid(row=1, column=0, sticky="w", padx=(0,4))
        self.discount_label = ctk.CTkLabel(totals_left, text="0.00", font=FONT_LARGE_BOLD, text_color="#b91c1c")
        self.discount_label.grid(row=1, column=1, sticky="w", padx=(6,30))

        ctk.CTkLabel(totals_left, text="Net Total :", font=FONT_LARGE_BOLD).grid(row=2, column=0, sticky="w", padx=(0,4))
        self.net_label = ctk.CTkLabel(totals_left, text="0.00", font=FONT_LARGE_BOLD, text_color="#0b5b3a")
        self.net_label.grid(row=2, column=1, sticky="w", padx=(6,30))

        cash_frame = ctk.CTkFrame(bottom, fg_color="#eef2ff")
        cash_frame.grid(row=0, column=1, sticky="w", padx=(12,12))
        ctk.CTkLabel(cash_frame, text="Cash:", font=FONT_MED).grid(row=0, column=0, sticky="w")
        self.cash_var = tk.DoubleVar(value=0.0)
        self.cash_entry = ctk.CTkEntry(cash_frame, textvariable=self.cash_var, width=160, font=ENTRY_FONT)
        self.cash_entry.grid(row=0, column=1, sticky="w")
        try:
            self.cash_entry.bind("<Return>", lambda e: self.calc_balance())
        except Exception:
            pass
        ctk.CTkLabel(cash_frame, text="Balance:", font=FONT_MED).grid(row=1, column=0, sticky="w", pady=(6,0))
        self.balance_var = tk.StringVar(value="0.00")
        self.balance_label = ctk.CTkLabel(cash_frame, textvariable=self.balance_var, font=FONT_MED, text_color="#0f172a")
        self.balance_label.grid(row=1, column=1, sticky="w", padx=(6,30), pady=(6,0))

        add_fee_frame = ctk.CTkFrame(bottom, fg_color="#eef2ff")
        add_fee_frame.grid(row=0, column=2, sticky="w", padx=(12,12))
        ctk.CTkLabel(add_fee_frame, text="Additional Charges:", font=FONT_MED).grid(row=0, column=0, sticky="w")
        self.add_fee_entry = ctk.CTkEntry(add_fee_frame, textvariable=self.additional_fee_var, width=120, font=ENTRY_FONT)
        self.add_fee_entry.grid(row=0, column=1, sticky="w", padx=(6,0))
        ctk.CTkLabel(add_fee_frame, text="info:", font=FONT_MED).grid(row=1, column=0, sticky="w", pady=(6,0))
        self.add_info_entry = ctk.CTkEntry(add_fee_frame, textvariable=self.additional_info_var, width=220, font=ENTRY_FONT)
        self.add_info_entry.grid(row=1, column=1, sticky="w", padx=(6,0), pady=(6,0))

        coupon_frame = ctk.CTkFrame(bottom, fg_color="#eef2ff")
        coupon_frame.grid(row=0, column=3, sticky="w", padx=(6,6))
        ctk.CTkLabel(coupon_frame, text="Coupon :", font=FONT_MED).grid(row=0, column=0, sticky="w")
        self.coupon_entry = ctk.CTkEntry(coupon_frame, textvariable=self.coupon_code_var, width=160, font=ENTRY_FONT)
        self.coupon_entry.grid(row=0, column=1, sticky="w", padx=(6,0))
        self.coupon_entry.bind("<Return>", lambda e: self.apply_coupon())
        ctk.CTkButton(coupon_frame, text="Apply", command=self.apply_coupon, width=100, height=32,
                      fg_color="#0ea5a4", hover_color="#0891b2").grid(row=0, column=2, padx=6)
        ctk.CTkLabel(coupon_frame, text="Discount :", font=FONT_MED).grid(row=1, column=0, sticky="w", pady=(6,0))
        self.coupon_discount_var = tk.StringVar(value="0.00")
        ctk.CTkLabel(coupon_frame, textvariable=self.coupon_discount_var, font=FONT_MED, text_color="#b91c1c").grid(row=1, column=1, sticky="w", padx=(6,0), pady=(6,0))

        action_buttons_frame = ctk.CTkFrame(bottom, fg_color="#eef2ff")
        action_buttons_frame.grid(row=0, column=4, sticky="e", padx=(6,6))
        ctk.CTkButton(action_buttons_frame, text="Calculate Balance", command=self.calc_balance, width=200, height=44,
                      fg_color="#f59e0b", hover_color="#d97706", font=BTN_FONT).grid(row=0, column=0, padx=6, pady=(0,8))
        ctk.CTkButton(action_buttons_frame, text="Print Bill & Save", command=self.print_bill, width=200, height=48,
                      fg_color="#10b981", hover_color="#059669", font=BTN_FONT).grid(row=1, column=0, padx=6, pady=(0,8))
        ctk.CTkButton(action_buttons_frame, text="Clear Bill", command=self.clear_bill, width=200, height=44,
                      fg_color="#ef4444", hover_color="#dc2626", font=BTN_FONT).grid(row=2, column=0, padx=6, pady=(0,0))

        menu = tk.Menu(self.root, font=("Helvetica", 13))
        self.root.config(menu=menu)
        settings_menu = tk.Menu(menu, tearoff=0, font=("Helvetica", 13))
        menu.add_cascade(label="Settings", menu=settings_menu)
        settings_menu.add_command(label="Bill Customization", command=self.bill_customization_window)
        settings_menu.add_command(label="Printer Settings", command=self.printer_settings_window)

        self.status_var = tk.StringVar(value="Ready")
        ctk.CTkLabel(self.root, textvariable=self.status_var, anchor="w", font=FONT_SMALL, fg_color="#e6fffa").grid(row=3, column=0, sticky="ew")

        self.root.bind('<Return>', self.on_barcode_scan)

    def load_items_for_suggestion(self):
        db.execute("SELECT code, description FROM items")
        self.all_items = db.fetchall()

    def on_code_type(self, event=None):
        txt = self.code_var.get().strip()
        if txt == "":
            self.suggest_box.delete(0, tk.END)
            self.preview_var.set("")
            return
        matches = get_matching_codes(txt)
        self.suggest_box.delete(0, tk.END)
        for m in matches:
            code, desc, price, stock = m
            self.suggest_box.insert(tk.END, f"{code} | {desc} | {format_currency(price)} | stk:{stock}")
        if matches:
            code, desc, price, stock = matches[0]
            self.preview_var.set(f"Price: {format_currency(price)}  Stock: {stock}")
            try:
                self.suggest_box.selection_clear(0, tk.END)
                self.suggest_box.selection_set(0)
                self.suggest_box.activate(0)
                self.suggest_box.see(0)
                self.suggest_box.lift()
            except Exception:
                pass
        else:
            self.preview_var.set("")

    def on_suggest_select(self, event=None):
        sel = self.suggest_box.curselection()
        if not sel:
            return
        text = self.suggest_box.get(sel[0])
        code = text.split("|")[0].strip()
        self.code_var.set(code)
        db.execute("SELECT description, sell_price, stock FROM items WHERE code=?", (code,))
        r = db.fetchone()
        if r:
            desc, price, stock = r
            self.preview_var.set(f"{desc} - Price: {format_currency(price)}  Stock: {stock}")

    def on_suggest_enter(self, event=None):
        sel = self.suggest_box.curselection()
        if not sel:
            return "break"
        text = self.suggest_box.get(sel[0])
        code = text.split("|")[0].strip()
        self.code_var.set(code)
        self.qty_entry.focus_set()
        self.add_item_to_bill()
        return "break"

    def on_code_enter(self, event=None):
        sel = self.suggest_box.curselection()
        if sel:
            text = self.suggest_box.get(sel[0])
            code = text.split("|")[0].strip()
            self.code_var.set(code)
        self.add_item_to_bill()
        return "break"

    def on_right_click(self, event):
        iid = self.tree.identify_row(event.y)
        if iid:
            self.tree.selection_set(iid)
            menu = tk.Menu(self.root, tearoff=0)
            menu.add_command(label="Remove Item", command=lambda: self.remove_selected_item(iid))
            menu.post(event.x_root, event.y_root)

    def on_item_double_click(self, event):
        """Handle double-click on a bill item to modify its discount."""
        selected_iid = self.tree.focus()
        if not selected_iid:
            return

        # Get current values from the tree
        values = self.tree.item(selected_iid, "values")
        item_code = values[0]
        item_desc = values[1]
        current_discount_per_piece = float(values[4])

        # Open the dialog to get the new discount
        dialog = DiscountDialog(self.root, item_desc, current_discount_per_piece)
        self.root.wait_window(dialog)
        
        new_discount = dialog.result
        if new_discount is None: # User cancelled
            return

        # Find the item in the backend list (self.bill_items)
        found_index = -1
        for i, item_data in enumerate(self.bill_items):
            if item_data[0] == item_code:
                found_index = i
                break
        
        if found_index == -1:
            messagebox.showerror("Error", "Could not find the item to update. Please try again.")
            return

        # Update the item data with the new discount
        code, desc, cost, sell_price, qty, _, _, _, _ = self.bill_items[found_index]
        
        total = (sell_price - new_discount) * qty
        profit = ((sell_price - cost) - new_discount) * qty
        
        # We assume manual discount overrides any special offer
        applied_offer_id = None 
        
        self.bill_items[found_index] = (code, desc, cost, sell_price, qty, new_discount, total, profit, applied_offer_id)

        # Update the Treeview with new values
        self.tree.item(selected_iid, values=(code, desc, format_currency(sell_price), qty,
                                             format_currency(new_discount), format_currency(total)))

        # Recalculate all totals for the bill
        self.recalculate_totals()
        self.status_var.set(f"Discount for '{item_desc}' updated to {format_currency(new_discount)}")

    def remove_selected_item(self, iid):
        code = self.tree.item(iid, "values")[0]
        self.tree.delete(iid)
        self.bill_items = [b for b in self.bill_items if b[0] != code]
        self.recalculate_totals()

    def add_item_to_bill(self):
        code = self.code_var.get().strip()
        if not code:
            messagebox.showerror("Error", "Enter or select an item code")
            return
        try:
            qty = int(self.qty_var.get())
        except Exception:
            messagebox.showerror("Error", "Quantity must be integer")
            return
        try:
            manual_disc = float(self.disc_var.get())
        except Exception:
            messagebox.showerror("Error", "Discount must be numeric")
            return

        db.execute("SELECT description, cost, sell_price, stock FROM items WHERE code=?", (code,))
        row = db.fetchone()
        if not row:
            messagebox.showerror("Error", "Item not found")
            return
        desc, cost, sell_price, stock = row
        if qty <= 0:
            messagebox.showerror("Error", "Quantity must be at least 1")
            return
        if qty > stock:
            messagebox.showerror("Error", f"Not enough stock. Available: {stock}")
            return

        applied_offer_id, off_disc = choose_best_offer_for_item(code, sell_price, qty, manual_disc_per_piece=manual_disc)
        disc_to_apply = off_disc if off_disc else 0.0

        found_index = None
        for i, it in enumerate(self.bill_items):
            if it[0] == code:
                found_index = i
                break
        if found_index is not None:
            old = self.bill_items[found_index]
            new_qty = old[4] + qty
            applied_offer_id, off_disc = choose_best_offer_for_item(code, sell_price, new_qty, manual_disc_per_piece=manual_disc)
            disc_to_apply = off_disc if off_disc else 0.0
            total = (sell_price - disc_to_apply) * new_qty
            profit = ((sell_price - cost) - disc_to_apply) * new_qty
            self.bill_items[found_index] = (code, desc, cost, sell_price, new_qty, disc_to_apply, total, profit, applied_offer_id)
            for row_id in self.tree.get_children():
                vals = self.tree.item(row_id, "values")
                if vals[0] == code:
                    self.tree.item(row_id, values=(code, desc, format_currency(sell_price), new_qty,
                                                   format_currency(disc_to_apply), format_currency(total)))
                    break
        else:
            total = (sell_price - disc_to_apply) * qty
            profit = ((sell_price - cost) - disc_to_apply) * qty
            self.bill_items.append((code, desc, cost, sell_price, qty, disc_to_apply, total, profit, applied_offer_id))
            self.tree.insert("", tk.END,
                             values=(code, desc, format_currency(sell_price), qty, format_currency(disc_to_apply),
                                     format_currency(total)))

        self.recalculate_totals()
        self.code_var.set("")
        self.qty_var.set(1)
        self.disc_var.set(0.0)
        self.preview_var.set("")
        self.code_entry.focus_set()

    def recalculate_totals(self):
        self.total_price = sum((b[3] * b[4]) for b in self.bill_items)
        self.total_discount = sum((float(str(b[5]) or "0.0") * b[4]) for b in self.bill_items)
        self.net_total_lines = sum((b[6]) for b in self.bill_items)
        try:
            add_fee = float(self.additional_fee_var.get() or 0.0)
        except Exception:
            add_fee = 0.0
        self.net_total = self.net_total_lines + add_fee - float(self.coupon_discount or 0.0)
        self.update_totals_labels()

    def update_totals_labels(self):
        self.total_label.configure(text=format_currency(self.total_price))
        self.discount_label.configure(text=format_currency(self.total_discount + (self.coupon_discount or 0.0)))
        self.net_label.configure(text=format_currency(self.net_total))
        self.coupon_discount_var.set(format_currency(self.coupon_discount or 0.0))

    def calc_balance(self):
        try:
            cash = float(self.cash_var.get())
        except Exception:
            messagebox.showerror("Error", "Invalid cash amount")
            return
        balance = cash - self.net_total
        self.balance_var.set(format_currency(balance))

    def clear_bill(self):
        if messagebox.askyesno("Confirm", "Clear current bill?"):
            for iid in self.tree.get_children():
                self.tree.delete(iid)
            self.bill_items.clear()
            
            # --- START: වෙනස් කළ කොටස ---
            self.applied_coupons.clear() # Apply කළ කූපන් ලැයිස්තුව clear කිරීම
            self.coupon_code_var.set("")
            self.coupon_discount = 0.0
            self.coupon_discount_var.set("0.00")
            # --- END: වෙනස් කළ කොටස ---

            self.additional_fee_var.set(0.0)
            self.additional_info_var.set("")
            self.recalculate_totals()
            self.cash_var.set(0.0)
            self.balance_var.set("0.00")
            self.status_var.set("Bill cleared")

# language: python
    def apply_coupon(self):
        code = (self.coupon_code_var.get() or "").strip()
        
        # Coupon code එකක් ඇතුළත් කර නොමැති නම්, function එකෙන් ඉවත් වන්න
        if not code:
            return

        # --- START: අලුතින් වෙනස් කළ යුතු කොටස ---

        # 1. කූපන් එක දැනටමත් මෙම බිලට ඇතුළත් කර ඇත්දැයි පරීක්ෂා කිරීම
        if any(c['code'] == code for c in self.applied_coupons):
            messagebox.showwarning("Coupon Exists", f"Coupon '{code}' has already been applied to this bill.")
            self.coupon_code_var.set("") # Input field එක clear කිරීම
            return

        # 2. කූපන් එක database එකේ තිබේදැයි සහ වලංගුදැයි පරීක්ෂා කිරීම
        is_valid, message, coupon_info = validate_coupon(code)
        
        # Input field එක හැමවිටම clear කිරීම
        self.coupon_code_var.set("")

        if not is_valid:
            messagebox.showerror("Coupon Error", message)
            return

        # 3. පරිශීලකයාගෙන් තහවුරු කිරීම ලබාගැනීම
        # askyesno dialog box එක මඟින් "Yes" සහ "No" button දෙකක් පෙන්වයි.
        # default=messagebox.YES නිසා Enter press කළ විට "Yes" තෝරාගනී.
        confirmation = messagebox.askyesno(
            "Confirm Coupon",
            f"Do you want to apply coupon '{coupon_info['code']}' with a discount of Rs. {format_currency(coupon_info['value'])}?",
            default=messagebox.YES
        )

        # 4. පරිශීලකයා "Yes" (Confirm) තෝරාගත්තේ නම් පමණක් කූපන් එක apply කිරීම
        if confirmation:
            self.applied_coupons.append(coupon_info)
            # මුළු කූපන් වට්ටම නැවත ගණනය කිරීම
            self.coupon_discount = sum(c['value'] for c in self.applied_coupons)
            self.status_var.set(f"Coupon '{code}' applied successfully!")
        else:
            # "No" තෝරාගත්තේ නම්, status bar එකේ පණිවිඩයක් පෙන්වීම
            self.status_var.set(f"Coupon '{code}' was not applied.")
        
        # 5. UI එකේ මුළු ගණන් update කිරීම
        self.recalculate_totals()
        self.calc_balance()
        # --- END: අලුතින් වෙනස් කළ යුතු කොටස ---

    def _generate_invoice_barcode(self, invoice_no):
        return generate_barcode_image(invoice_no, os.path.join(BARCODE_FOLDER, f"{invoice_no}"), barcode_type="code128")

    def _draw_invoice_items_block(self, c, items, page_width, start_y):
        y = start_y
        c.line(30, y, page_width - 30, y)
        y -= 14
        for b in items:
            code, desc, cost, sell_price, qty, disc, total, profit, applied_offer_id = b
            c.setFont("Helvetica-Bold", 10)
            c.drawString(40, y, desc.upper())
            c.setFont("Helvetica", 9)
            c.drawString(40, y - 12, f"Code: {code}")
            c.setFont("Helvetica-Bold", 10)
            c.drawRightString(page_width - 40, y,
                              f"{qty} x {format_currency(sell_price)}   -{format_currency(disc)}   = {format_currency(total)}")
            y -= 36
            if y < 200:
                c.line(30, y+20, page_width - 30, y+20)
                c.showPage()
                page_width, page_height = A4
                y = page_height - 80
                c.line(30, y, page_width - 30, y)
                y -= 14
        c.line(30, y+12, page_width - 30, y+12)
        return y-12

    def print_bill(self):
        if not self.bill_items:
            messagebox.showwarning("No items", "No items in bill to print")
            return

        invoice_no = time_based_invoice_no()
        barcode_path = self._generate_invoice_barcode(invoice_no)

        now = datetime.now()
        filename = f"Bill_{invoice_no}.pdf"
        filepath = os.path.join(BILLS_FOLDER, filename)

        page_width, page_height = A4
        c_pdf = canvas.Canvas(filepath, pagesize=A4)
        y = page_height - 40

        settings = load_bill_settings()
        logo_path = settings.get("logo_path", "")
# ... (around line 1500)
        shop_name = settings.get("shop_name", "THE BALE SHOP")
        address = settings.get("address", "")
        phone = settings.get("phone", "")
        show_shop_name_on_bill = settings.get("show_shop_name_on_bill", True)

        if logo_path and os.path.exists(logo_path):
            try:
                img = Image.open(logo_path)
                max_w = 200
                w, h = img.size
                scale = min(1.0, max_w / w)
                draw_w = int(w * scale)
                draw_h = int(h * scale)
                tmp_path = os.path.join(LOGO_FOLDER, "tmp_logo_preview.png")
                img.thumbnail((draw_w, draw_h))
                img.save(tmp_path)
                c_pdf.drawInlineImage(tmp_path, (page_width - draw_w) / 2, y - draw_h, draw_w, draw_h)
                y -= draw_h + 6
            except Exception:
                pass

        # --- START: නිවැරදි කළ යුතු කොටස මෙතනයි ---
        # Shop name එක print කරනවද නැද්ද කියලා check කරනවා
        if show_shop_name_on_bill:
            c_pdf.setFont("Helvetica-Bold", 16)
            c_pdf.drawCentredString(page_width / 2, y, shop_name.upper())
            y -= 18
        # --- END: නිවැරදි කළ යුතු කොටස ---

        # අනිත් code එක සාමාන්‍ය පරිදි
        c_pdf.setFont("Helvetica", 11)
        if address:
            c_pdf.drawCentredString(page_width / 2, y, address)
            y -= 14
        if phone:
            c_pdf.drawCentredString(page_width / 2, y, f"Phone: {phone}")
            y -= 14

        y -= 8
#...
        c_pdf.setFont("Helvetica-Bold", 11)
        c_pdf.drawString(40, y, f"Invoice: {invoice_no}")
        c_pdf.setFont("Helvetica", 9)
        c_pdf.drawString(40, y-12, f"Date: {now.strftime('%Y-%m-%d')}    Time: {now.strftime('%H:%M:%S')}")
        y -= 22

        y = self._draw_invoice_items_block(c_pdf, self.bill_items, page_width, y)

        c_pdf.setFont("Helvetica-Bold", 11)
        c_pdf.drawString(40, y, f"Sub Total: {format_currency(self.total_price)}")
        y -= 16
        if self.coupon_discount:
            c_pdf.drawString(40, y, f"Coupon Discount: {format_currency(self.coupon_discount)}")
            y -= 16
            c_pdf.drawString(40, y, f"Coupon Code: {(self.coupon_code_var.get() or '').strip()}")
            y -= 16
        c_pdf.drawString(40, y, f"Total Discount: {format_currency(self.total_discount + (self.coupon_discount or 0.0))}")
        y -= 16
        try:
            add_fee = float(self.additional_fee_var.get() or 0.0)
        except Exception:
            add_fee = 0.0
        if add_fee:
            c_pdf.drawString(40, y, f"Additional Charges: {format_currency(add_fee)}")
            y -= 16
            add_info = (self.additional_info_var.get() or "").strip()
            if add_info:
                c_pdf.setFont("Helvetica", 9)
                c_pdf.drawString(40, y, f"Info: {add_info}")
                y -= 14
                c_pdf.setFont("Helvetica-Bold", 11)
        c_pdf.drawString(40, y, f"NET TOTAL: {format_currency(self.net_total)}")
        y -= 20

        try:
            cash = float(self.cash_var.get())
        except:
            cash = 0.0
        balance = cash - self.net_total
        c_pdf.setFont("Helvetica", 10)
        c_pdf.drawString(40, y, f"Cash: {format_currency(cash)}")
        y -= 14
        c_pdf.drawString(40, y, f"Balance (Change): {format_currency(balance)}")
        y -= 26

        c_pdf.setFont("Helvetica-Oblique", 12)
        c_pdf.drawCentredString(page_width / 2, y, "Thank you, Come again!")
        y -= 30

        if barcode_path and os.path.exists(barcode_path):
            try:
                c_pdf.drawInlineImage(barcode_path, (page_width-240)/2, max(40, y-80), 240, 60)
            except Exception:
                pass

        c_pdf.save()

        now_str = now.strftime("%Y-%m-%d %H:%M:%S")
        add_info_val = (self.additional_info_var.get() or "").strip()
        
        # --- START: මෙන්න මේ කොටස වෙනස් කරන්න ---
        # කූපන් කීපයක් handle කිරීම
        all_coupon_codes = [c['code'] for c in self.applied_coupons]
        coupon_code_val = ", ".join(all_coupon_codes) # කේත සියල්ල එකතු කර string එකක් සෑදීම
        coupon_discount_val = float(self.coupon_discount or 0.0) # මුළු වට්ටම
        # --- END: වෙනස් කළ යුතු කොටස ---

        for b in self.bill_items:
            code, desc, cost, sp, qty, disc, total, prof, applied_offer_id = b
            db.execute('''
                INSERT INTO sales (date, code, description, quantity, sell_price, cost, discount, total, profit,
                                   applied_offer_id, additional_fee, additional_info, invoice_no, coupon_code, coupon_discount)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (now_str, code, desc, qty, sp, cost, disc, total, prof,
                  applied_offer_id, add_fee, add_info_val, invoice_no, coupon_code_val, coupon_discount_val))
            db.execute('UPDATE items SET stock = stock - ? WHERE code = ?', (qty, code))
        conn.commit()

        # --- START: මෙන්න මේ කොටස වෙනස් කරන්න ---
        # Apply කළ සියලුම කූපන් "used" ලෙස mark කිරීම
        if all_coupon_codes:
            for code in all_coupon_codes:
                try:
                    mark_coupon_used(code, invoice_no)
                except Exception as e:
                    print(f"Could not mark coupon {code} as used: {e}")
        # --- END: වෙනස් කළ යුතු කොටස ---

        p_settings = load_printer_settings()
        if p_settings.get("mode", "none") != "none":
            def _print_lines(p):
                
                # --- START: New Helper Function for Solid Line ---
                # --- START: Updated Helper Function for Solid Line ---
                def print_solid_line(printer):
                    """Creates and prints a solid horizontal line with adjustable thickness."""
                    
                    # --- මෙතනින් ඝනකම වෙනස් කරන්න ---
                    # 1 = ඉතා සිහින්, 2 = සාමාන්‍ය, 3 = තරමක් ඝනකම්
                    THICKNESS_PX = 2  # Default is 2 pixels
                    
                    # රූපයේ පළල සහ උස සැකසීම
                    IMAGE_WIDTH = 540  # 80mm මුද්‍රණ යන්ත්‍ර සඳහා සම්මත පළල
                    IMAGE_HEIGHT = THICKNESS_PX + 2 # ඝනකමට දෙපැත්තෙන් ඉඩ තැබීමට
                    
                    # රූපය නිර්මාණය කිරීම (සුදු පසුබිම)
                    line_image = Image.new("1", (IMAGE_WIDTH, IMAGE_HEIGHT), color=1)
                    draw = ImageDraw.Draw(line_image)
                    
                    # ඝනකම් රේඛාව ඇඳීම (කළු පැහැති සෘජුකෝණාස්‍රයක් ලෙස)
                    # (x0, y0, x1, y1) -> (වම්, ඉහළ, දකුණ, පහළ)
                    draw.rectangle((0, 1, IMAGE_WIDTH, 1 + THICKNESS_PX), fill=0)
                    
                    printer.set(align='left')
                    printer.image(line_image, impl='bitImageRaster')
                # --- END: Updated Helper Function for Solid Line ---

                # 1. Logo
                if settings.get("logo_path") and os.path.exists(settings.get("logo_path")):
                    try:
                        img = Image.open(settings.get("logo_path")).convert('L')
                        max_w = 400
                        w, h = img.size
                        if w > max_w:
                            ratio = max_w / float(w)
                            img = img.resize((int(w*ratio), int(h*ratio)), Image.LANCZOS)
                        p.set(align='center')
                        p.image(img, impl='bitImageRaster')
                    except Exception:
                        pass

                # 2. Header
                p.text("\n") # Add a blank line
# --- START: අලුතින් එකතු කරන්න ---
                # Show shop name only if the setting is enabled
                if settings.get("show_shop_name_on_bill", True):
                    p.set(align='center', bold=True, width=3, height=3)
                    p.text(f"""{shop_name.upper()}
""")
# --- END: අලුතින් එකතු කරන්න ---

                p.set(align='center', bold=False, width=1, height=1)
                if address:
                    p.text(f"""{address}
""")
                if phone:
                    p.text(f"""Phone: {phone}
""")
                p.text("""
""")

                # 3. Invoice Info
                p.set(align='left', bold=True)
                p.text(f"""Invoice: {invoice_no}
""")
                p.set(align='left', bold=False)
                p.text(f"""Date: {now.strftime('%Y-%m-%d')}  Time: {now.strftime('%H:%M:%S')}
""")

                # 4. Separator Line
                print_solid_line(p)
                p.text("\n") # Add a blank line

                # 5. Items
                LINE_WIDTH = 45 # ඔබ විසින් සොයාගත් නිවැරදි අගය
                for b in self.bill_items:
                    code, desc, cost, sell_price, qty, disc_per_piece, total_line, profit, applied_offer_id = b

                    # භාණ්ඩයේ නම සහ කේතය මුද්‍රණය කිරීම
                    p.set(align='left', bold=True)
                    p.text(f"{desc.upper()}\n")
                    p.set(align='left', bold=False)
                    p.text(f"Code: {code}\n")

                    # --- මිල ගණන් පේළිය අතින් සකස් කිරීම ---
                    # ගණනය කිරීමේ string එක නිර්මාණය කිරීම
                    calc_str = f"{qty} x {format_currency(sell_price)}  -{format_currency(disc_per_piece*qty)}  = {format_currency(total_line)}"
                    
                    # string එකේ දකුණු පැත්තට align කිරීම
                    aligned_calc_str = calc_str.rjust(LINE_WIDTH)

                    # align='left' ලෙස තබා, අප විසින් සකස් කළ පේළිය මුද්‍රණය කිරීම
                    p.set(align='left', bold=True)
                    p.text(aligned_calc_str + "\n")
                    
                    p.text("\n") # Add a blank line for spacing after each item

                # 6. Separator Line
                LINE_WIDTH = 45  # ඔබ විසින් සොයාගත් නිවැරදි අගය
                print_solid_line(p)
                p.text("\n") # Add a blank line

                # 7. Totals (Left-Right Aligned using Manual String Formatting)
                
                # Helper function to create a perfectly aligned line
                def create_aligned_line(label, value_str):
                    """Creates a left-justified label and a right-justified value."""
                    return label.ljust(LINE_WIDTH - len(value_str)) + value_str

                p.set(align='left', bold=True) # Set alignment to left once
                
                # --- Sub Total ---
                sub_total_label = "Sub Total:"
                sub_total_value = format_currency(self.total_price)
                p.text(create_aligned_line(sub_total_label, sub_total_value) + "\n")
                
                # --- START: මෙන්න මේ කොටස වෙනස් කරන්න ---
                # --- Coupon Discounts (Multiple) ---
                if self.applied_coupons:
                    p.set(bold=False) # Coupon lines are not bold
                    for coupon in self.applied_coupons:
                        coupon_label = f"Coupon ({coupon['code']}):"
                        coupon_value = f"-{format_currency(coupon['value'])}"
                        p.text(create_aligned_line(coupon_label, coupon_value) + "\n")
                    p.set(bold=True) # Return to bold for other totals
                # --- END: වෙනස් කළ යුතු කොටස ---
                
                # --- Total Discount ---
                total_disc_val = self.total_discount + coupon_discount_val
                discount_label = "Total Discount:"
                discount_value = format_currency(total_disc_val)
                p.text(create_aligned_line(discount_label, discount_value) + "\n")

                # --- Additional Charges ---
                if add_fee:
                    p.set(bold=False) # Additional charges line is not bold
                    charges_label = "Additional Charges:"
                    charges_value = format_currency(add_fee)
                    p.text(create_aligned_line(charges_label, charges_value) + "\n")
                    p.set(bold=True) # Return to bold

                # --- NET TOTAL ---
                p.set(width=1, height=1) # Use slightly larger font for Net Total
                net_label = "NET TOTAL:"
                net_value = format_currency(self.net_total)
                p.text(create_aligned_line(net_label, net_value) + "\n")
                p.set(width=1, height=1) # Reset font size
                
                p.text("\n") # Add a blank line for spacing

                # --- Cash & Balance ---
                p.set(bold=False) # Not bold
                cash_label = "Cash:"
                cash_value = format_currency(cash)
                p.text(create_aligned_line(cash_label, cash_value) + "\n")
                
                balance_label = "Balance (Change):"
                balance_value = format_currency(balance)
                p.text(create_aligned_line(balance_label, balance_value) + "\n")
                
                if add_info_val:
                    p.text(f"Info: {add_info_val}\n")
                
                p.text("\n")

                # 8. Footer Message
                p.set(align='center', bold=False)
                p.text("Thank you, Come again!\n")
                p.text("\n")

                # 9. Barcode
                try:
                    # FIX: Added {B prefix for CODE128 B-type compatibility
                    p.barcode(f'{{B{invoice_no}', 'CODE128', function_type='B', width=2, height=64, pos='BELOW')
                except Exception as e:
                    print(f"Main bill barcode failed: {e}")
                    p.text(f"""{invoice_no}
""")


                # 10. Software Credit
                p.text("\n") # Add a blank line
                print_solid_line(p)
                p.text("\n") # Add a blank line
                
                # company name and number
                p.set(align='center', bold=False, width=1, height=1)
                p.text("Powered by Viyapara Digital\n")
                p.text("Support : 076 301 9965\n")
                p.text("\n")

                p.cut()

            ok, msg = print_receipt_escpos(p_settings, _print_lines)
            if ok:
                self.status_var.set(f"Printed to thermal printer and saved {filename}")
            else:
                messagebox.showwarning("Thermal print failed", f"Thermal printing failed: {msg}")
                self.status_var.set(f"Saved PDF {filename} (thermal print failed)")
        else:
            self.status_var.set(f"Saved PDF {filename} (thermal not configured)")

        messagebox.showinfo("Bill saved", f"Bill saved as {os.path.abspath(filepath)}")
        try:
            if self.sales_summary_win is not None and self.sales_summary_win.root.winfo_exists():
                self.sales_summary_win.refresh()
        except Exception:
            pass

        self.clear_bill()

    def manage_items(self):
        im = ItemManager(self.root, refresh_callback=self.load_items_for_suggestion)
        bring_window_front(im.root, self.root)

    def sales_summary_window(self):
        ss = SalesSummaryWindow(self.root)
        self.sales_summary_win = ss
        bring_window_front(ss.root, self.root)

    def barcode_settings(self):
        bm = BarcodeManager(self.root)
        bring_window_front(bm.root, self.root)

    def special_offer_window(self):
        so = SpecialOfferManager(self.root, refresh_callback=self.load_items_for_suggestion)
        bring_window_front(so.root, self.root)

    def bill_customization_window(self):
        bc = BillCustomization(self.root, parent_app=self)
        bring_window_front(bc.win, self.root)

    def printer_settings_window(self):
        ps = PrinterSettings(self.root)
        bring_window_front(ps.win, self.root)

    def open_return_window(self):
        rm = ReturnManager(self.root)
        bring_window_front(rm.win, self.root)

    def on_barcode_scan(self, event=None):
        code = self.code_var.get().strip()
        if code:
            self.add_item_to_bill()
            beep()

    def _focus_and_select(self, widget):
        try:
            widget.focus_set()
        except Exception:
            try:
                widget.focus()
            except:
                pass
        try:
            widget.selection_range(0, tk.END)
        except Exception:
            try:
                widget.select_range(0, 'end')
            except Exception:
                try:
                    widget.icursor(tk.END)
                except Exception:
                    pass

    def _on_plus_key(self, event=None):
        try:
            self._focus_and_select(self.code_entry)
        except Exception:
            try:
                self.code_entry.focus_set()
            except:
                pass
        return "break"

    def _on_f2(self, event=None):
        if self.suggest_box.size() > 0:
            try:
                self.suggest_box.focus_set()
                self.suggest_box.selection_clear(0, tk.END)
                self.suggest_box.selection_set(0)
                self.suggest_box.activate(0)
                self.suggest_box.see(0)
            except Exception:
                pass
        else:
            try:
                self._focus_and_select(self.code_entry)
            except:
                pass
        return "break"

    def _on_f3(self, event=None):
        self.adjust_quantity_mode = True
        try:
            self._focus_and_select(self.qty_entry)
        except Exception:
            try:
                self.qty_entry.focus_set()
            except:
                pass
        return "break"

    def _on_ctrl_d(self, event=None):
        try:
            self._focus_and_select(self.disc_entry)
        except Exception:
            try:
                self.disc_entry.focus_set()
            except:
                pass
        return "break"

    def _on_f10(self, event=None):
        try:
            self.calc_balance()
        except Exception:
            pass
        return "break"

    def _on_f12(self, event=None):
        try:
            self.print_bill()
        except Exception:
            pass
        return "break"

    def _on_f9(self, event=None):
        try:
            self.clear_bill()
        except Exception:
            pass
        return "break"
    # --- START: අලුතින් එකතු කළ යුතු කොටස ---

    def _on_ctrl_c(self, event=None):
        """Focuses the coupon entry field."""
        try:
            self._focus_and_select(self.coupon_entry)
        except Exception:
            pass
        return "break"

    def _on_ctrl_r(self, event=None):
        """Opens the return window and focuses the invoice entry."""
        try:
            # ReturnManager එකට focus කරන්න කියල command එකක් එක්ක window එක open කරනවා
            rm = ReturnManager(self.root, focus_invoice_entry=True)
            bring_window_front(rm.win, self.root)
        except Exception:
            pass
        return "break"

    def _on_ctrl_a(self, event=None):
        """Focuses the additional charges entry field."""
        try:
            self._focus_and_select(self.add_fee_entry)
        except Exception:
            pass
        return "break"
    
    # --- END: අලුතින් එකතු කළ යුතු කොටස ---
    def _on_f11(self, event=None):
        try:
            self.cash_entry.delete(0, tk.END)
        except Exception:
            try:
                self.cash_var.set(0.0)
            except:
                pass
        try:
            self._focus_and_select(self.cash_entry)
        except Exception:
            try:
                self.cash_entry.focus_set()
            except:
                pass
        return "break"

    def _on_arrow_up(self, event=None):
        focused = self.root.focus_get()
        try:
            if focused == self.suggest_box:
                self._move_suggestion(-1)
                return "break"
            if focused == self.qty_entry or self.adjust_quantity_mode:
                self._change_qty(1)
                return "break"
        except Exception:
            pass
        return None

    def _on_arrow_down(self, event=None):
        focused = self.root.focus_get()
        try:
            if focused == self.suggest_box:
                self._move_suggestion(1)
                return "break"
            if focused == self.qty_entry or self.adjust_quantity_mode:
                self._change_qty(-1)
                return "break"
        except Exception:
            pass
        return None

    def _move_suggestion(self, delta):
        try:
            size = self.suggest_box.size()
            if size == 0:
                return
            cur = self.suggest_box.curselection()
            idx = cur[0] if cur else 0
            idx = max(0, min(size - 1, idx + delta))
            self.suggest_box.selection_clear(0, tk.END)
            self.suggest_box.selection_set(idx)
            self.suggest_box.activate(idx)
            self.suggest_box.see(idx)
        except Exception:
            pass

    def _change_qty(self, delta):
        try:
            cur = int(self.qty_var.get() or 0)
        except Exception:
            cur = 1
        cur += delta
        if cur < 1:
            cur = 1
        try:
            self.qty_var.set(cur)
        except Exception:
            try:
                self.qty_entry.delete(0, tk.END)
                self.qty_entry.insert(0, str(cur))
            except:
                pass

    def _suggest_up(self, event=None):
        self._move_suggestion(-1)
        return "break"

    def _suggest_down(self, event=None):
        self._move_suggestion(1)
        return "break"

    def _qty_up(self, event=None):
        self._change_qty(1)
        return "break"

    def _qty_down(self, event=None):
        self._change_qty(-1)
        return "break"

class ReturnManager:
    def __init__(self, root, focus_invoice_entry=False):
        self.root_parent = root
        self.win = ctk.CTkToplevel(root)
        self.win.title("Returns")
        self.win.geometry("980x640")
        add_window_controls(self.win)
        bring_window_front(self.win, root)
        self.last_selected_iid = None
        self.create_widgets()
        self.load_invoices()
        global window_state_mgr
        try:
            if window_state_mgr:
                window_state_mgr.attach(self.win, "ReturnManager")
        except Exception:
            pass
        # --- START: අලුතින් එකතු කළ යුතු කොටස ---
        # shortcut එකෙන් ආවොත් invoice entry එක focus කරන්න
        if focus_invoice_entry:
            # widget එක නිර්මාණය වී තහවුරු වූ පසු focus කිරීමට 'after' භාවිතා කරයි
            self.win.after(100, lambda: self._focus_and_select_in_return())
    
    def _focus_and_select_in_return(self):
        """Helper to focus and select text in the invoice entry of the return window."""
        try:
            self.invoice_entry.focus_set()
            self.invoice_entry.selection_range(0, tk.END)
        except Exception:
            pass
    # --- END: අලුතින් එකතු කළ යුතු කොටස ---        

    def create_widgets(self):
        self.win.grid_rowconfigure(3, weight=1)
        self.win.grid_columnconfigure(0, weight=1)

        header = ctk.CTkFrame(self.win, fg_color="#d9d9d9")
        header.grid(row=0, column=0, sticky="ew", padx=8, pady=6)
        header.grid_columnconfigure((0,1,2), weight=1)

        ctk.CTkLabel(header, text="Invoice Number :", font=FONT_MED_BOLD).grid(row=0, column=0, sticky="w", padx=6, pady=(6,2))
        self.invoice_var = tk.StringVar()
        self.invoice_entry = ctk.CTkEntry(header, textvariable=self.invoice_var, width=260, font=ENTRY_FONT)
        self.invoice_entry.grid(row=1, column=0, sticky="w", padx=6)
        self.invoice_entry.bind("<Return>", lambda e: self.load_invoice_by_number())
        self.invoice_entry.bind("<KeyRelease>", lambda e: self._update_invoice_suggest())

        ctk.CTkLabel(header, text="Invoice Date :", font=FONT_MED_BOLD).grid(row=0, column=1, sticky="w", padx=6, pady=(6,2))
        self.invoice_date_var = tk.StringVar()
        self.invoice_date_entry = ctk.CTkEntry(header, textvariable=self.invoice_date_var, width=260, font=ENTRY_FONT)
        self.invoice_date_entry.grid(row=1, column=1, sticky="w", padx=6)
        self.invoice_date_entry.bind("<Return>", lambda e: self.open_date_browser())

        ctk.CTkButton(header, text="Open Date Browser", command=self.open_date_browser, width=180, height=36,
                      fg_color="#16a34a", hover_color="#15803d").grid(row=1, column=2, sticky="w", padx=6)

        self.invoice_suggest = tk.Listbox(self.win, height=5, font=FONT_SMALL, bg="#ffffff", selectbackground="#a7f3d0")
        self.invoice_suggest.grid(row=1, column=0, sticky="ew", padx=12, pady=(0,4))
        self.invoice_suggest.bind("<<ListboxSelect>>", self._on_invoice_suggest_select)
        self.invoice_suggest.bind("<Return>", self._on_invoice_suggest_enter)

        btn_row = ctk.CTkFrame(self.win)
        btn_row.grid(row=2, column=0, sticky="ew", padx=8, pady=(2,6))
        ctk.CTkButton(btn_row, text="Refresh Invoices", command=self.load_invoices, width=160,
                      fg_color="#16a34a", hover_color="#15803d").pack(side="left", padx=4)
        ctk.CTkButton(btn_row, text="Refresh Items", command=self.reload_items, width=160,
                      fg_color="#16a34a", hover_color="#15803d").pack(side="left", padx=4)

        tree_frame = ctk.CTkFrame(self.win)
        tree_frame.grid(row=3, column=0, sticky="nsew", padx=8, pady=6)
        columns = ("sale_id", "code", "desc", "sell", "qty", "discount", "total")
        self.items_tree = ttk.Treeview(tree_frame, columns=columns, show="headings")
        for col, heading in zip(columns, ("SaleRowID", "Code", "Description", "Sell Price", "Qty", "Discount (per pc)", "Total")):
            self.items_tree.heading(col, text=heading)
            if col == "desc":
                self.items_tree.column(col, width=380, anchor="w")
            elif col in ("sell", "discount", "total"):
                self.items_tree.column(col, width=110, anchor="e")
            else:
                self.items_tree.column(col, width=90, anchor="center")
        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.items_tree.yview)
        self.items_tree.configure(yscroll=vsb.set)
        self.items_tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.items_tree.bind("<<TreeviewSelect>>", lambda e: self.on_item_select())

        bottom = ctk.CTkFrame(self.win, fg_color="#e5e7eb")
        bottom.grid(row=4, column=0, sticky="ew", padx=8, pady=6)
        bottom.grid_columnconfigure(2, weight=1)

        ctk.CTkLabel(bottom, text="Return Qty:", font=FONT_MED).grid(row=0, column=0, sticky="w", padx=6, pady=(6,2))
        self.return_qty_var = tk.IntVar(value=1)
        ctk.CTkEntry(bottom, textvariable=self.return_qty_var, width=120, font=ENTRY_FONT).grid(row=0, column=1, sticky="w", padx=6, pady=(6,2))
        ctk.CTkLabel(bottom, text="Reason:", font=FONT_MED).grid(row=1, column=0, sticky="w", padx=6, pady=(2,6))
        self.return_reason_var = tk.StringVar()
        ctk.CTkEntry(bottom, textvariable=self.return_reason_var, width=420, font=ENTRY_FONT).grid(row=1, column=1, sticky="w", padx=6, pady=(2,6))

        btns = ctk.CTkFrame(bottom, fg_color="#e5e7eb")
        btns.grid(row=0, column=2, rowspan=2, sticky="se", padx=6, pady=4)
        ctk.CTkButton(btns, text="Process Return & Refund", command=lambda: self.process_return(refund_only=True),
                      fg_color="#ef4444", hover_color="#dc2626", width=200, height=40).grid(row=0, column=0, padx=4, pady=4, sticky="se")
        ctk.CTkButton(btns, text="Process Return & Print", command=lambda: self.process_return(refund_only=False),
                      fg_color="#10b981", hover_color="#059669", width=200, height=40).grid(row=1, column=0, padx=4, pady=4, sticky="se")

        self.status_var = tk.StringVar(value="Loaded 0 invoices")
        ctk.CTkLabel(self.win, textvariable=self.status_var, font=FONT_SMALL).grid(row=5, column=0, sticky="ew", padx=8, pady=(0,6))

    def _update_invoice_suggest(self):
        p = (self.invoice_var.get() or "").strip()
        self.invoice_suggest.delete(0, tk.END)
        if not p:
            return
        db.execute("SELECT DISTINCT invoice_no FROM sales WHERE invoice_no LIKE ? ORDER BY invoice_no DESC LIMIT 10", (f"{p}%",))
        rows = db.fetchall()
        for r in rows:
            self.invoice_suggest.insert(tk.END, r[0])
        try:
            if rows:
                self.invoice_suggest.selection_set(0)
                self.invoice_suggest.activate(0)
        except Exception:
            pass

    def _on_invoice_suggest_select(self, event=None):
        sel = self.invoice_suggest.curselection()
        if not sel:
            return
        inv = self.invoice_suggest.get(sel[0])
        self.invoice_var.set(inv)

    def _on_invoice_suggest_enter(self, event=None):
        sel = self.invoice_suggest.curselection()
        if not sel:
            return "break"
        inv = self.invoice_suggest.get(sel[0])
        self.invoice_var.set(inv)
        self.load_invoice_by_number()
        return "break"

    def load_invoices(self):
        try:
            db.execute("SELECT DISTINCT invoice_no, date FROM sales WHERE invoice_no IS NOT NULL ORDER BY date DESC LIMIT 300")
            self.invoices = db.fetchall()
            self.status_var.set(f"Loaded {len(self.invoices)} invoices")
        except Exception as e:
            self.status_var.set(f"Error loading invoices: {e}")

    def load_invoice_by_number(self):
        inv = (self.invoice_var.get() or "").strip()
        if not inv:
            return
        for iid in self.items_tree.get_children():
            self.items_tree.delete(iid)
        try:
            db.execute("SELECT id, code, description, sell_price, quantity, discount, total FROM sales WHERE invoice_no=?", (inv,))
            rows = db.fetchall()
            for r in rows:
                self.items_tree.insert("", tk.END, values=(r[0], r[1], r[2], format_currency(r[3]), r[4], format_currency(r[5]), format_currency(r[6])))
            self.status_var.set(f"Loaded {len(rows)} items for invoice {inv}")
        except Exception as e:
            self.status_var.set(f"Error loading invoice: {e}")

    def open_date_browser(self):
        dtxt = (self.invoice_date_var.get() or "").strip()
        if not dtxt:
            messagebox.showinfo("Date required", "Please type a date (YYYY-MM-DD) then press Enter")
            return
        dt = parse_datetime_input(dtxt)
        if not dt:
            messagebox.showerror("Invalid", "Invalid date format. Use YYYY-MM-DD")
            return
        ds = dt.strftime("%Y-%m-%d 00:00:00")
        de = dt.strftime("%Y-%m-%d 23:59:59")
        db.execute("""
            SELECT invoice_no, date FROM sales
            WHERE date >= ? AND date <= ? AND invoice_no IS NOT NULL
            GROUP BY invoice_no
            ORDER BY date
        """, (ds, de))
        rows = db.fetchall()
        if not rows:
            messagebox.showinfo("No invoices", "No invoices found for that date")
            return
        w = ctk.CTkToplevel(self.win)
        w.title(f"Invoices on {dtxt}")
        w.geometry("520x420")
        add_window_controls(w)
        bring_window_front(w, self.win)

        t = ttk.Treeview(w, columns=("inv", "dt"), show="headings")
        t.heading("inv", text="Invoice No")
        t.heading("dt", text="Date/Time")
        t.column("inv", width=180)
        t.column("dt", width=280)
        t.pack(fill="both", expand=True, padx=8, pady=8)
        for r in rows:
            t.insert("", tk.END, values=r)

        def preview():
            sel = t.selection()
            if not sel:
                return
            inv = t.item(sel[0], "values")[0]
            db.execute("SELECT code, description, quantity, sell_price, discount, total FROM sales WHERE invoice_no=?", (inv,))
            its = db.fetchall()
            txt = f"Invoice {inv}\n"
            for it in its:
                txt += f"{it[0]} | {it[1]} | {it[2]} x {format_currency(it[3])} disc {format_currency(it[4])} = {format_currency(it[5])}\n"
            messagebox.showinfo("Preview", txt, parent=w)

        def select_invoice():
            sel = t.selection()
            if not sel:
                return
            inv = t.item(sel[0], "values")[0]
            self.invoice_var.set(inv)
            self.load_invoice_by_number()
            try:
                w.destroy()
            except Exception:
                pass

        bf = ctk.CTkFrame(w)
        bf.pack(fill="x", pady=6)
        ctk.CTkButton(bf, text="Preview", command=preview, width=120).pack(side="left", padx=6)
        ctk.CTkButton(bf, text="Select", command=select_invoice, width=120, fg_color="#16a34a").pack(side="left", padx=6)
        ctk.CTkButton(bf, text="Close", command=w.destroy, width=120).pack(side="right", padx=6)

    def reload_items(self):
        self.load_invoice_by_number()

    def on_item_select(self, event=None):
        sel = self.items_tree.selection()
        if sel:
            self.last_selected_iid = sel[0]
        try:
            v = self.items_tree.item(sel[0], "values")
            q = int(v[4])
            self.return_qty_var.set(1 if q >= 1 else 0)
        except Exception:
            self.return_qty_var.set(1)

    def _generate_coupon_barcode(self, coupon_code):
        return generate_barcode_image(coupon_code, os.path.join(BARCODE_FOLDER, f"{coupon_code}"), barcode_type="code128")

    def _print_thermal_receipt_lines(self, p, lines, barcode_data=None):
        LINE_WIDTH = 45 # නිවැරදි අක්ෂර පළල

        # --- START: Helper Function for Solid Line ---
        def print_solid_line(printer):
            """Creates and prints a solid horizontal line image."""
            THICKNESS_PX = 2
            IMAGE_WIDTH = 540 # 45 chars * 12px/char
            IMAGE_HEIGHT = THICKNESS_PX + 2
            line_image = Image.new("1", (IMAGE_WIDTH, IMAGE_HEIGHT), color=1)
            draw = ImageDraw.Draw(line_image)
            draw.rectangle((0, 1, IMAGE_WIDTH, 1 + THICKNESS_PX), fill=0)
            printer.set(align='left')
            printer.image(line_image, impl='bitImageRaster')
        # --- END: Helper Function for Solid Line ---

        for line_info in lines:
            line_type = line_info.get("type", "text")

            if line_type == "text":
                p.set(
                    align=line_info.get("align", "left"),
                    bold=line_info.get("bold", False),
                    width=line_info.get("width", 1),
                    height=line_info.get("height", 1),
                )
                p.text(line_info.get("content", "") + "\n")
            
            elif line_type == "lr_text": # Left-Right text (Manual Alignment)
                label = line_info.get("left", "")
                value = line_info.get("right", "")
                aligned_line = label.ljust(LINE_WIDTH - len(value)) + value
                
                p.set(align='left', bold=line_info.get("bold", False))
                p.text(aligned_line + "\n")

            elif line_type == "sep":
                print_solid_line(p)
                p.text("\n") # Add a small gap after the line

        if barcode_data:
            try:
                p.set(align='center')
                # FIX: Added {B prefix for CODE128 B-type compatibility
                p.barcode(f'{{B{barcode_data}', 'CODE128', function_type='B', width=2, height=64, pos='BELOW')
            except Exception as e:
                print(f"Coupon barcode failed: {e}")
                p.text(f"{barcode_data}\n")


        
        p.cut()

    def _estimate_height(self, lines, barcode_data):
        h = 10 * mm  # top margin
        for line in lines:
            t = line.get("type", "text")
            if t == "text":
                wh = line.get("width", 1)
                h += 20 if wh == 2 else 12
            elif t == "lr_text":
                h += 12
            elif t == "sep":
                h += 12
        if barcode_data:
            h += 25 * mm
        h += 10 * mm
        return h

    def _save_thermal_style_pdf(self, lines, filename, barcode_data=None):
        filepath = os.path.join(BILLS_FOLDER, filename)
        PAGE_WIDTH = 80 * mm

        content_h = self._estimate_height(lines, barcode_data)
        PAGE_HEIGHT = max(90 * mm, content_h)

        c = canvas.Canvas(filepath, pagesize=(PAGE_WIDTH, PAGE_HEIGHT))
        y = PAGE_HEIGHT - (10 * mm)

        line_height_map = {1: 12, 2: 20}
        font_size_map = {1: 9, 2: 14}

        for line in lines:
            line_type = line.get("type", "text")

            if line_type == "text":
                align = line.get("align", "left")
                is_bold = line.get("bold", False)
                font_name = "Helvetica-Bold" if is_bold else "Helvetica"
                wh = line.get("width", 1)
                c.setFont(font_name, font_size_map.get(wh, 9))

                content = line.get("content", "")
                if align == 'center':
                    c.drawCentredString(PAGE_WIDTH / 2, y, content)
                elif align == 'right':
                    c.drawRightString(PAGE_WIDTH - (5*mm), y, content)
                else:
                    c.drawString(5 * mm, y, content)
                y -= line_height_map.get(wh, 12)

            elif line_type == "lr_text":
                is_bold = line.get("bold", False)
                font_name = "Helvetica-Bold" if is_bold else "Helvetica"
                c.setFont(font_name, 9)
                c.drawString(5 * mm, y, line.get("left", ""))
                c.drawRightString(PAGE_WIDTH - (5*mm), y, line.get("right", ""))
                y -= 12

            elif line_type == "sep":
                y -= 4
                c.line(5 * mm, y, PAGE_WIDTH - (5*mm), y)
                y -= 8

        if barcode_data:
            try:
                barcode_obj = rl_code128.Code128(
                    barcode_data,
                    barHeight=15 * mm,
                    barWidth=0.32 * mm,
                    humanReadable=False
                )
                barcode_width = barcode_obj.width
                x_centered = (PAGE_WIDTH - barcode_width) / 2.0
                barcode_obj.drawOn(c, x_centered, y - (22 * mm))
                c.setFont("Helvetica", 8)
                c.drawCentredString(PAGE_WIDTH / 2, y - (27 * mm), barcode_data)
            except Exception as e:
                print(f"PDF Barcode Error: {e}")

        c.save()
        return filepath

    def _prepare_cash_refund_receipt(self, inv, items, total_refund):
        lines = []
        settings = load_bill_settings()
        now = datetime.now()

        lines.append({"type":"text", "content":settings.get('shop_name', '').upper(), "align":"center", "bold":True, "width":2})
        lines.append({"type":"text", "content":settings.get('address', ''), "align":"center"})
        lines.append({"type":"text", "content":f"Phone: {settings.get('phone', '')}", "align":"center"})
        lines.append({"type":"text", "content":""})

        lines.append({"type":"text", "content":"REFUND RECEIPT", "align":"center", "bold":True})
        lines.append({"type":"text", "content":f"Invoice: {inv}", "align":"left"})
        lines.append({"type":"text", "content":f"Date: {now.strftime('%Y-%m-%d')} Time: {now.strftime('%H:%M:%S')}", "align":"left"})
        lines.append({"type":"sep"})

        lines.append({"type":"lr_text", "left":"Item / Qty", "right":"Price / Refund"})

        LINE_WIDTH = 45 # නිවැරදි අක්ෂර පළල
        for it in items:
            # භාණ්ඩයේ නම
            lines.append({"type":"text", "content":f"{it['desc']}", "bold":True})

            # --- නිවැරදි කිරීම මෙතන ---
            # භාණ්ඩයක් සඳහා ගෙවූ නියම මිල ගණනය කිරීම
            price_paid_per_item = it['price'] - it['disc']

            # වම් සහ දකුණු කොටස් නිර්මාණය කිරීම
            left_part = f"  (code) {it['code']}"
            # ගෙවූ මිල (price_paid_per_item) මෙතන භාවිතා කිරීම
            right_part = f"{it['qty']} x {format_currency(price_paid_per_item)} = {format_currency(it['refund'])}"
            
            # කොටස් දෙක ljust සහ rjust වලින් එකතු කර, සම්පූර්ණ පේළියක් සෑදීම
            full_line = left_part.ljust(LINE_WIDTH - len(right_part)) + right_part
            
            lines.append({"type": "text", "content": full_line})

        lines.append({"type":"sep"})
        lines.append({"type":"lr_text", "left":"Total Refund :", "right":format_currency(total_refund), "bold":True})
        lines.append({"type":"text", "content":""})
        lines.append({"type":"text", "content":"Thank you", "align":"center"})

        return lines

    def _prepare_store_credit_refund_receipt(self, inv, items, total_refund, coupon_code, coupon_exp):
        lines = self._prepare_cash_refund_receipt(inv, items, total_refund)
        lines.pop()
        lines.pop()
        lines.append({"type":"sep"})
        lines.append({"type":"text", "content":f"Store Credit Coupon: {coupon_code}", "align":"left"})
        lines.append({"type":"text", "content":f"Expires: {parse_datetime_input(coupon_exp).strftime('%Y-%m-%d %H:%M') if coupon_exp else ''}", "align":"left"})
        lines.append({"type":"text", "content":""})
        lines.append({"type":"text", "content":"Thank you", "align":"center"})
        return lines

    def _prepare_coupon_slip(self, coupon_code, coupon_exp, items, total_refund):
        lines = []
        settings = load_bill_settings()

        lines.append({"type":"text", "content":settings.get('shop_name', '').upper(), "align":"center", "bold":True, "width":2})
        lines.append({"type":"text", "content":settings.get('address', ''), "align":"center"})
        lines.append({"type":"text", "content":f"Phone: {settings.get('phone', '')}", "align":"center"})
        lines.append({"type":"text", "content":""})

        lines.append({"type":"sep"})
        lines.append({"type":"text", "content":f"Store Credit Coupon: {coupon_code}", "align":"center", "bold":True})
        lines.append({"type":"text", "content":f"Expires: {parse_datetime_input(coupon_exp).strftime('%Y-%m-%d %H:%M') if coupon_exp else ''}", "align":"center"})
        lines.append({"type":"sep"})

        LINE_WIDTH = 45 # නිවැරදි අක්ෂර පළල
        
        # Headings පේළිය
        header_left = "Returned item"
        header_right = "Qty x Price Paid = Refund"
        lines.append({"type":"text", "content": header_left.ljust(LINE_WIDTH - len(header_right)) + header_right, "bold":True})
        
        for it in items:
            # භාණ්ඩයේ නම
            lines.append({"type":"text", "content":f"{it['desc']}"})

            # --- නිවැරදි කිරීම මෙතන ---
            # භාණ්ඩයක් සඳහා ගෙවූ නියම මිල ගණනය කිරීම
            price_paid_per_item = it['price'] - it['disc']

            # වම් සහ දකුණු කොටස් නිර්මාණය කිරීම
            left_part = f"  (code) {it['code']}"
            # ගෙවූ මිල (price_paid_per_item) මෙතන භාවිතා කිරීම
            right_part = f"{it['qty']} x {format_currency(price_paid_per_item)} = {format_currency(it['refund'])}"

            # කොටස් දෙක ljust සහ rjust වලින් එකතු කර, සම්පූර්ණ පේළියක් සෑදීම
            full_line = left_part.ljust(LINE_WIDTH - len(right_part)) + right_part

            lines.append({"type": "text", "content": full_line})

        lines.append({"type":"sep"})
        lines.append({"type":"lr_text", "left":"Total Refund Amount :", "right":format_currency(total_refund), "bold":True, "width":2})
        lines.append({"type":"text", "content":""})

        return lines

    def _collect_quantities_dialog(self, selections):
        dialog = ctk.CTkToplevel(self.win)
        dialog.title("Return quantities")
        dialog.geometry("540x360")
        add_window_controls(dialog)
        bring_window_front(dialog, self.win)

        frm = ctk.CTkFrame(dialog)
        frm.pack(fill="both", expand=True, padx=10, pady=10)

        for col in range(6):
            frm.grid_columnconfigure(col, weight=1)

        ctk.CTkLabel(frm, text="", height=6, fg_color="transparent").grid(row=0, column=0, columnspan=6, sticky="nsew")

        headers = ["Code", "Description", "Sold", "Already returned", "Max", "Return Qty"]
        for i, h in enumerate(headers):
            ctk.CTkLabel(frm, text=h, font=FONT_MED_BOLD).grid(row=1, column=i, sticky="nsew", padx=4, pady=4)

        qty_vars = []
        rows_data = []

        for r_idx, iid in enumerate(selections, start=2):
            vals = self.items_tree.item(iid, "values")
            sale_id = vals[0]
            code = vals[1]
            desc = vals[2]
            sell_price = float(vals[3])
            qty_sold = int(vals[4])
            disc_per = float(str(vals[5]) or 0.0)
            
            actual_unit_price = sell_price - disc_per

            db.execute("SELECT SUM(qty_returned) FROM return_items WHERE sale_id=?", (sale_id,))
            already_ret = db.fetchone()[0] or 0
            max_ret = max(0, qty_sold - already_ret)

            qv = tk.IntVar(value=min(1, max_ret) if max_ret else 0)
            qty_vars.append(qv)
            rows_data.append((sale_id, code, desc, actual_unit_price, qty_sold, disc_per, already_ret, max_ret))

            ctk.CTkLabel(frm, text=code, font=FONT_MED).grid(row=r_idx, column=0, sticky="nsew", padx=4, pady=2)
            ctk.CTkLabel(frm, text=desc[:18], font=FONT_MED).grid(row=r_idx, column=1, sticky="nsew", padx=4, pady=2)
            ctk.CTkLabel(frm, text=str(qty_sold), font=FONT_MED).grid(row=r_idx, column=2, sticky="nsew", padx=4, pady=2)
            ctk.CTkLabel(frm, text=str(already_ret), font=FONT_MED).grid(row=r_idx, column=3, sticky="nsew", padx=4, pady=2)
            ctk.CTkLabel(frm, text=str(max_ret), font=FONT_MED).grid(row=r_idx, column=4, sticky="nsew", padx=4, pady=2)
            ctk.CTkEntry(frm, textvariable=qv, width=80, font=ENTRY_FONT).grid(row=r_idx, column=5, sticky="nsew", padx=4, pady=2)

        result = {"ok": False}

        def on_ok():
            for qv, rd in zip(qty_vars, rows_data):
                max_ret = rd[7]
                try:
                    q = int(qv.get())
                except Exception:
                    messagebox.showerror("Error", "Quantities must be integers", parent=dialog)
                    return
                if q < 0 or q > max_ret:
                    messagebox.showerror("Error", f"Invalid qty (0-{max_ret}) for {rd[1]}", parent=dialog)
                    return
            result["ok"] = True
            dialog.destroy()

        def on_cancel():
            result["ok"] = False
            dialog.destroy()

        btnf = ctk.CTkFrame(dialog)
        btnf.pack(fill="x", padx=10, pady=8)
        ctk.CTkButton(btnf, text="OK", command=on_ok, width=120, fg_color="#059669").pack(side="left", padx=6)
        ctk.CTkButton(btnf, text="Cancel", command=on_cancel, width=120, fg_color="#ef4444").pack(side="right", padx=6)

        dialog.grab_set()
        self.win.wait_window(dialog)
        if not result["ok"]:
            return None

        merged = []
        for qv, rd in zip(qty_vars, rows_data):
            q = int(qv.get())
            if q > 0:
                merged.append({
                    "sale_id": rd[0], "code": rd[1], "desc": rd[2], "price": rd[3],
                    "qty_sold": rd[4], "disc": rd[5], "already_ret": rd[6],
                    "max_ret": rd[7], "qty": q
                })
        return merged

    def process_return(self, refund_only=True):
        sel = self.items_tree.selection()
        if not sel and self.last_selected_iid:
            try:
                sel = (self.last_selected_iid,)
                self.items_tree.selection_set(self.last_selected_iid)
            except Exception:
                sel = ()
        if not sel:
            messagebox.showerror("Error", "Select item(s) to return", parent=self.win)
            return

        inv = (self.invoice_var.get() or "").strip()
        if not inv:
            messagebox.showerror("Error", "Invoice number required", parent=self.win)
            return

        rows = self._collect_quantities_dialog(sel)
        if rows is None or len(rows) == 0:
            return

        reason = (self.return_reason_var.get() or "").strip()
        if not reason:
            if not messagebox.askyesno("No reason", "No reason provided. Continue?"):
                return

        now_str = now_iso()
        payload = []
        total_refund = 0.0

        for rd in rows:
            refund_amount = rd["price"] * rd["qty"]
            total_refund += refund_amount
            payload.append({
            "sale_id": rd["sale_id"], "code": rd["code"], "desc": rd["desc"],
            "qty": rd["qty"], "price": rd["price"], "disc": rd["disc"], "refund": refund_amount
        })

        try:
            try:
                processed_by = os.getlogin()
            except Exception:
                processed_by = ""
            db.execute('''
                INSERT INTO returns (sale_date, processed_by, reason, total_refund, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (inv, processed_by, reason, total_refund, 'processed', now_str))
            return_id = db.lastrowid

            for it in payload:
                db.execute('''
                    INSERT INTO return_items (return_id, sale_id, product_code, description, qty_returned, unit_price, refund_amount)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                ''', (return_id, it["sale_id"], it["code"], it["desc"], it["qty"], it["price"], it["refund"]))
                db.execute('UPDATE items SET stock = COALESCE(stock,0)+? WHERE code = ?', (it["qty"], it["code"]))
                db.execute('''
                    INSERT INTO stock_transactions (product_code, qty_change, type, ref_id, date)
                    VALUES (?, ?, ?, ?, ?)
                ''', (it["code"], it["qty"], 'RETURN', return_id, now_str))
            conn.commit()

            p_settings = load_printer_settings()

            if refund_only:
                record_refund(inv, total_refund, method="cash", note=reason)
                lines = self._prepare_cash_refund_receipt(inv, payload, total_refund)
                pdf_path = self._save_thermal_style_pdf(lines, f"Refund_Cash_{inv}_{return_id}.pdf")
                if p_settings.get("mode", "none") != "none":
                    print_receipt_escpos(p_settings, lambda p: self._print_thermal_receipt_lines(p, lines))
                self.status_var.set(f"Cash refund processed. PDF: {os.path.basename(pdf_path)}")
                messagebox.showinfo("Return done", f"Cash refund processed successfully.\nPDF saved to: {pdf_path}", parent=self.win)
            else:
                coupon_code, exp = create_coupon_fixed(total_refund, note=f"Store credit for return {inv}")
                refund_lines = self._prepare_store_credit_refund_receipt(inv, payload, total_refund, coupon_code, exp)
                pdf1_path = self._save_thermal_style_pdf(refund_lines, f"Refund_StoreCredit_{inv}_{return_id}.pdf")
                if p_settings.get("mode", "none") != "none":
                    print_receipt_escpos(p_settings, lambda p: self._print_thermal_receipt_lines(p, refund_lines))
                messagebox.showinfo("Step 1/2: Refund Receipt",
                                    f"Store Credit Refund receipt has been printed/saved as {os.path.basename(pdf1_path)}.\n\n"
                                    "Click OK to print the Customer Coupon Slip.", parent=self.win)

                coupon_lines = self._prepare_coupon_slip(coupon_code, exp, payload, total_refund)
                pdf2_path = self._save_thermal_style_pdf(coupon_lines, f"Coupon_{coupon_code}.pdf", barcode_data=coupon_code)
                if p_settings.get("mode", "none") != "none":
                    print_receipt_escpos(p_settings, lambda p: self._print_thermal_receipt_lines(p, coupon_lines, barcode_data=coupon_code))
                self.status_var.set(f"Store credit coupon {coupon_code} issued.")
                messagebox.showinfo("Step 2/2: Coupon Slip", f"Customer Coupon Slip for {coupon_code} has been printed/saved as {os.path.basename(pdf2_path)}.", parent=self.win)

            self.reload_items()
        except Exception as e:
            conn.rollback()
            messagebox.showerror("Error", f"Failed to process return: {e}", parent=self.win)
            self.status_var.set(f"Return failed: {e}")

class PrinterSettings:
    def __init__(self, root):
        self.win = ctk.CTkToplevel(root)
        self.win.title("Printer Settings")
        self.win.geometry("520x340")
        add_window_controls(self.win)
        bring_window_front(self.win, root)
        self.create_widgets()
        self.load_settings()
        global window_state_mgr
        try:
            if window_state_mgr:
                window_state_mgr.attach(self.win, "PrinterSettings")
        except Exception:
            pass

    def create_widgets(self):
        frm = ctk.CTkFrame(self.win)
        frm.pack(fill="both", expand=True, padx=12, pady=12)

        ctk.CTkLabel(frm, text="Mode:", font=FONT_MED).grid(row=0, column=0, sticky="w")
        self.mode_var = tk.StringVar(value="none")
        self.mode_cb = ctk.CTkComboBox(frm, variable=self.mode_var, values=["none", "network", "usb"], width=160,
                                       font=ENTRY_FONT, dropdown_font=ENTRY_FONT,
                                       fg_color="#f1f5f9", text_color="#111827",
                                       button_color="#16a34a", button_hover_color="#15803d")
        self.mode_cb.grid(row=0, column=1, sticky="w")

        ctk.CTkLabel(frm, text="Printer IP:", font=FONT_SMALL).grid(row=1, column=0, sticky="w", pady=(8,0))
        self.ip_var = tk.StringVar()
        ctk.CTkEntry(frm, textvariable=self.ip_var, width=220, font=ENTRY_FONT).grid(row=1, column=1, sticky="w", pady=(8,0))

        ctk.CTkLabel(frm, text="Port:", font=FONT_SMALL).grid(row=1, column=2, sticky="w", pady=(8,0))
        self.port_var = tk.IntVar(value=9100)
        ctk.CTkEntry(frm, textvariable=self.port_var, width=80, font=ENTRY_FONT).grid(row=1, column=3, sticky="w", pady=(8,0))

        ctk.CTkLabel(frm, text="USB Vendor (hex/dec):", font=FONT_SMALL).grid(row=2, column=0, sticky="w", pady=(8,0))
        self.usb_vendor_var = tk.StringVar()
        ctk.CTkEntry(frm, textvariable=self.usb_vendor_var, width=160, font=ENTRY_FONT).grid(row=2, column=1, sticky="w", pady=(8,0))

        ctk.CTkLabel(frm, text="USB Product (hex/dec):", font=FONT_SMALL).grid(row=2, column=2, sticky="w", pady=(8,0))
        self.usb_product_var = tk.StringVar()
        ctk.CTkEntry(frm, textvariable=self.usb_product_var, width=160, font=ENTRY_FONT).grid(row=2, column=3, sticky="w", pady=(8,0))

        ctk.CTkLabel(frm, text="USB in_ep (optional):", font=FONT_SMALL).grid(row=3, column=0, sticky="w", pady=(8,0))
        self.usb_in_ep_var = tk.StringVar()
        ctk.CTkEntry(frm, textvariable=self.usb_in_ep_var, width=120, font=ENTRY_FONT).grid(row=3, column=1, sticky="w", pady=(8,0))

        ctk.CTkLabel(frm, text="USB out_ep (optional):", font=FONT_SMALL).grid(row=3, column=2, sticky="w", pady=(8,0))
        self.usb_out_ep_var = tk.StringVar()
        ctk.CTkEntry(frm, textvariable=self.usb_out_ep_var, width=120, font=ENTRY_FONT).grid(row=3, column=3, sticky="w", pady=(8,0))

        btn_fr = ctk.CTkFrame(self.win)
        btn_fr.pack(fill="x", padx=12, pady=12)
        ctk.CTkButton(btn_fr, text="Save", command=self.save, width=120).pack(side="left", padx=6)
        ctk.CTkButton(btn_fr, text="Test Print", command=self.test_print, width=140).pack(side="left", padx=6)
        ctk.CTkButton(btn_fr, text="Close", command=self.win.destroy, width=120).pack(side="right", padx=6)

    def load_settings(self):
        s = load_printer_settings()
        self.mode_var.set(s.get("mode","none"))
        self.ip_var.set(s.get("ip",""))
        self.port_var.set(s.get("port",9100))
        self.usb_vendor_var.set(s.get("usb_vendor",""))
        self.usb_product_var.set(s.get("usb_product",""))
        self.usb_in_ep_var.set(s.get("usb_in_ep",""))
        self.usb_out_ep_var.set(s.get("usb_out_ep",""))

    def save(self):
        save_printer_settings(self.mode_var.get(), self.ip_var.get(), int(self.port_var.get() or 9100),
                              self.usb_vendor_var.get(), self.usb_product_var.get(),
                              self.usb_in_ep_var.get(), self.usb_out_ep_var.get())
        messagebox.showinfo("Saved", "Printer settings saved")

    def test_print(self):
        if not escpos_available:
            messagebox.showwarning("Missing library", "Install python-escpos to enable test printing: pip install python-escpos")
            return
        s = {
            "mode": self.mode_var.get(),
            "ip": self.ip_var.get(),
            "port": int(self.port_var.get() or 9100),
            "usb_vendor": self.usb_vendor_var.get(),
            "usb_product": self.usb_product_var.get(),
            "usb_in_ep": self.usb_in_ep_var.get(),
            "usb_out_ep": self.usb_out_ep_var.get()
        }

        settings = load_bill_settings()
        now = datetime.now()
        sample_items = [
            ("DENIM", "a1234", 2, 3800.00, 380.00, (2 * (3800-380))),
            ("SHIRT001", "test0001", 1, 2200.00, 100.00, (1 * (2200-100)))
        ]
        sub_total = sum(q * sp for _, _, q, sp, _, _ in sample_items)
        total_disc = sum(d*q for _, _, q, _, d, _ in sample_items)
        net_total = sum(tl for _, _, _, _, _, tl in sample_items)

        def _lines(p):
            p.set(align='center', bold=True, width=2, height=2)
            p.text(settings.get("shop_name", "THE BALE SHOP").upper() + "\n")
            p.set(align='center', bold=False, width=1, height=1)
            if settings.get("address"): p.text(settings["address"] + "\n")
            if settings.get("phone"):   p.text(f"Phone: {settings['phone']}\n")
            p.text("\n")

            inv = "TESTPRINT"
            p.set(align='left', bold=True);  p.text(f"Invoice: {inv}\n")
            p.set(align='left', bold=False); p.text(f"Date: {now.strftime('%Y-%m-%d')}  Time: {now.strftime('%H:%M:%S')}\n")
            p.text("-"*48 + "\n")

            for name, code, qty, price, disc, total_line in sample_items:
                p.set(align='left', bold=True);  p.text(name + "\n")
                p.set(align='left', bold=False); p.text(f"Code: {code}\n")
                calc = f"{qty} x {format_currency(price)}  -{format_currency(disc*qty)}  = {format_currency(total_line)}"
                p.set(align='right', bold=True); p.text(calc + "\n\n")

            p.set(align='center'); p.text("-"*48 + "\n")

            p.set(align='left', bold=True);  p.text("Sub Total:");      p.set(align='right', bold=True); p.text(format_currency(sub_total)+"\n")
            p.set(align='left', bold=True);  p.text("Total Discount:"); p.set(align='right', bold=True); p.text(format_currency(total_disc)+"\n")
            p.set(align='left', bold=True);  p.text("NET TOTAL:");      p.set(align='right', bold=True); p.text(format_currency(net_total)+"\n")
            p.text("\nThank you, Come again!\n\n")
            try:
                # FIX: Added {B prefix for CODE128 B-type compatibility
                p.barcode(f'{{B{inv}', 'CODE128', function_type='B', width=2, height=64, pos='BELOW')
            except Exception as e:
                print(f"Test print barcode failed: {e}")
                p.text(inv + "\n")
            p.cut()

        ok, msg = print_receipt_escpos(s, _lines)
        if ok:
            messagebox.showinfo("Test print", "Test print sent to printer")
        else:
            messagebox.showerror("Test print failed", str(msg))

class BillCustomization:
    def __init__(self, root, parent_app=None):
        self.parent_app = parent_app
        self.win = ctk.CTkToplevel(root)
        self.win.title("Bill Customization")
        self.win.geometry("720x420")
        add_window_controls(self.win)
        bring_window_front(self.win, root)
        self.logo_path = ""
        self.logo_imgtk = None
        self.create_widgets()
        self.load_settings()
        global window_state_mgr
        try:
            if window_state_mgr:
                window_state_mgr.attach(self.win, "BillCustomization")
        except Exception:
            pass

    def create_widgets(self):
        frm = ctk.CTkFrame(self.win)
        frm.pack(fill="both", expand=True, padx=12, pady=12)

        ctk.CTkLabel(frm, text="Shop Logo:", font=FONT_MED).grid(row=0, column=0, sticky="nw")
        self.logo_label = ctk.CTkLabel(frm, text="No Logo", width=220, height=120, fg_color="#ffffff", corner_radius=6)
        self.logo_label.grid(row=0, column=1, rowspan=3, padx=8, pady=4)

        ctk.CTkButton(frm, text="Upload Logo", command=self.upload_logo, width=140).grid(row=0, column=2, padx=6, pady=4)
        ctk.CTkButton(frm, text="Remove Logo", command=self.remove_logo, width=140).grid(row=1, column=2, padx=6, pady=4)

        ctk.CTkLabel(frm, text="Shop Name:", font=FONT_MED).grid(row=3, column=0, sticky="w", pady=(12,0))
        self.shop_name_var = tk.StringVar()
        ctk.CTkEntry(frm, textvariable=self.shop_name_var, width=480, font=ENTRY_FONT).grid(row=3, column=1, columnspan=2, sticky="w")

        ctk.CTkLabel(frm, text="Address:", font=FONT_MED).grid(row=4, column=0, sticky="w", pady=(8,0))
        self.address_var = tk.StringVar()
        ctk.CTkEntry(frm, textvariable=self.address_var, width=480, font=ENTRY_FONT).grid(row=4, column=1, columnspan=2, sticky="w")

        ctk.CTkLabel(frm, text="Phone:", font=FONT_MED).grid(row=5, column=0, sticky="w", pady=(8,0))
        self.phone_var = tk.StringVar()
        ctk.CTkEntry(frm, textvariable=self.phone_var, width=480, font=ENTRY_FONT).grid(row=5, column=1, columnspan=2, sticky="w")
# --- START: අලුතින් එකතු කරන්න ---
        self.show_name_var = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(frm, text="Show Shop Name on Bills", variable=self.show_name_var, onvalue=True, offvalue=False).grid(row=6, column=1, columnspan=2, sticky="w", pady=(12,0), padx=8)
# --- END: අලුතින් එකතු කරන්න ---

        btn_frame = ctk.CTkFrame(self.win)
        btn_frame.pack(fill="x", padx=12, pady=12)
        ctk.CTkButton(btn_frame, text="Confirm (Save)", command=self.confirm_save, fg_color="#059669", width=160).pack(side="left", padx=6)
        ctk.CTkButton(btn_frame, text="Preview", command=self.show_preview, width=140).pack(side="left", padx=6)
        ctk.CTkButton(btn_frame, text="Close", command=self.win.destroy, width=120).pack(side="right", padx=6)

    def load_settings(self):
        settings = load_bill_settings()
        self.logo_path = settings.get("logo_path", "")
        self.shop_name_var.set(settings.get("shop_name", "THE BALE SHOP"))
        self.address_var.set(settings.get("address", ""))
        self.phone_var.set(settings.get("phone", ""))
# --- START: අලුතින් එකතු කරන්න ---
        self.show_name_var.set(settings.get("show_shop_name_on_bill", True))
# --- END: අලුතින් එකතු කරන්න ---
        self.refresh_logo_preview()

    def refresh_logo_preview(self):
        if self.logo_path and os.path.exists(self.logo_path):
            try:
                img = Image.open(self.logo_path)
                img.thumbnail((200, 120))
                self.logo_imgtk = ImageTk.PhotoImage(img)
                self.logo_label.configure(text="", image=self.logo_imgtk)
            except Exception:
                self.logo_label.configure(text="Logo (invalid)", image=None)
                self.logo_imgtk = None
        else:
            self.logo_label.configure(text="No Logo", image=None)
            self.logo_imgtk = None

    def upload_logo(self):
        fp = filedialog.askopenfilename(filetypes=[("Image files", "*.png;*.jpg;*.jpeg;*.bmp;*.gif")])
        if not fp:
            return
        ext = os.path.splitext(fp)[1]
        dest = os.path.join(LOGO_FOLDER, f"shop_logo{ext}")
        try:
            shutil.copy(fp, dest)
            self.logo_path = dest
            self.refresh_logo_preview()
        except Exception as e:
            messagebox.showerror("Error", f"Failed to copy logo: {e}")

    def remove_logo(self):
        if self.logo_path and os.path.exists(self.logo_path):
            try:
                os.remove(self.logo_path)
            except:
                pass
        self.logo_path = ""
        self.refresh_logo_preview()

    def confirm_save(self):
        shop_name = self.shop_name_var.get().strip()
        address = self.address_var.get().strip()
        phone = self.phone_var.get().strip()
        show_name = self.show_name_var.get()
        save_bill_settings(self.logo_path, shop_name, address, phone, show_name)
        messagebox.showinfo("Saved", "Bill settings saved")
        if self.parent_app:
            self.parent_app.bill_settings = load_bill_settings()
        self.win.after(100, self.win.lift)

    def show_preview(self):
        pv = ctk.CTkToplevel(self.win)
        pv.title("Thermal Receipt Preview")
        w_px, h_px = 420, 680
        pv.geometry(f"{w_px}x{h_px}")
        add_window_controls(pv)
        bring_window_front(pv, self.win)

        cnv = tk.Canvas(pv, width=w_px, height=h_px, bg="white", highlightthickness=0)
        cnv.pack(fill="both", expand=True)

        cx, y = w_px // 2, 30

        if self.logo_path and os.path.exists(self.logo_path):
            try:
                img = Image.open(self.logo_path)
                max_w = 240
                i_w, i_h = img.size
                if i_w > max_w:
                    ratio = max_w / float(i_w)
                    img = img.resize((int(i_w * ratio), int(i_h * ratio)), Image.LANCZOS)
                self.preview_imgtk = ImageTk.PhotoImage(img)
                cnv.create_image(cx, y + (img.size[1]//2), image=self.preview_imgtk)
                y += img.size[1] + 15
            except Exception:
                pass

        shop_name = self.shop_name_var.get().upper()
        cnv.create_text(cx, y, text=shop_name, font=("Arial", 16, "bold"), fill="black"); y += 24
        address = self.address_var.get().strip()
        if address: cnv.create_text(cx, y, text=address, font=("Arial", 10), fill="black"); y += 18
        phone = self.phone_var.get().strip()
        if phone: cnv.create_text(cx, y, text=f"Phone: {phone}", font=("Arial", 10), fill="black"); y += 24
        y += 6

        dummy_inv, dummy_date, dummy_time = "INV20251231184052", "2025-12-31", "18:40:52"
        left_margin, right_margin = 25, w_px - 25

        cnv.create_text(left_margin, y, text=f"Invoice: {dummy_inv}", anchor="w", font=("Arial", 10, "bold"), fill="black"); y += 16
        cnv.create_text(left_margin, y, text=f"Date: {dummy_date}   Time: {dummy_time}", anchor="w", font=("Arial", 9), fill="black"); y += 12
        cnv.create_line(left_margin, y+8, right_margin, y+8, fill="black", width=1.5); y += 20

        items = [("DENIM", "a1234", "2 x 3800.00 -760.00 = 6840.00"), ("SHIRT001", "test0001", "1 x 2200.00 -100.00 = 2100.00")]
        for name, code, calc in items:
            cnv.create_text(left_margin, y, text=name, anchor="w", font=("Arial", 10, "bold"), fill="black"); y += 15
            cnv.create_text(left_margin, y, text=f"Code: {code}", anchor="w", font=("Arial", 9), fill="black")
            cnv.create_text(right_margin, y, text=calc, anchor="e", font=("Arial", 10, "bold"), fill="black"); y += 26

        cnv.create_line(left_margin, y, right_margin, y, fill="black", width=1.5); y += 16

        cnv.create_text(left_margin, y, text="Sub Total:", anchor="w", font=("Arial", 11, "bold"), fill="black")
        cnv.create_text(right_margin, y, text="9800.00", anchor="e", font=("Arial", 11, "bold"), fill="black"); y += 20
        cnv.create_text(left_margin, y, text="Total Discount:", anchor="w", font=("Arial", 11, "bold"), fill="black")
        cnv.create_text(right_margin, y, text="860.00", anchor="e", font=("Arial", 11, "bold"), fill="black"); y += 20
        cnv.create_text(left_margin, y, text="NET TOTAL:", anchor="w", font=("Arial", 12, "bold"), fill="black")
        cnv.create_text(right_margin, y, text="8940.00", anchor="e", font=("Arial", 12, "bold"), fill="black"); y += 24

        cnv.create_text(left_margin, y, text="Cash: 0.00", anchor="w", font=("Arial", 10), fill="black"); y += 16
        cnv.create_text(left_margin, y, text="Balance (Change): -8940.00", anchor="w", font=("Arial", 10), fill="black"); y += 30
        cnv.create_text(cx, y, text="Thank you, Come again!", font=("Arial", 11, "italic"), fill="black"); y += 40

        bc_h, bc_w, bc_x = 50, 260, cx - 130
        import random; random.seed(42)
        x_pos = bc_x
        while x_pos < bc_x + bc_w:
            w_line = random.randint(1, 3)
            if x_pos + w_line > bc_x + bc_w: break
            cnv.create_rectangle(x_pos, y, x_pos + w_line, y + bc_h, fill="black", outline="")
            x_pos += w_line + random.randint(1, 3)
        y += bc_h + 5
        cnv.create_text(cx, y, text=dummy_inv, font=("Courier", 10), fill="black")

class ItemManager:
    def __init__(self, root, refresh_callback=None):
        self.root = ctk.CTkToplevel(root)
        self.root.title("Item Manager")
        self.root.geometry("1020x600")
        self.root.grid_rowconfigure(0, weight=1)
        self.root.grid_rowconfigure(1, weight=0)
        self.root.grid_rowconfigure(2, weight=0)
        self.root.grid_rowconfigure(3, weight=0)
        self.root.grid_columnconfigure(0, weight=1)
        add_window_controls(self.root)
        bring_window_front(self.root, root)
        self.refresh_callback = refresh_callback
        self.create_widgets()
        self.load_categories_into_combobox()
        self.load_items()
        global window_state_mgr
        try:
            if window_state_mgr:
                window_state_mgr.attach(self.root, "ItemManager")
        except Exception:
            pass

    def create_widgets(self):
        frame = ctk.CTkFrame(self.root)
        frame.grid(row=0, column=0, sticky="nsew", padx=12, pady=(12,8))
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        columns = ("code", "desc", "cost", "sell", "stock", "category")
        self.tree = ttk.Treeview(frame, columns=columns, show="headings", height=12)
        for col, heading in zip(columns, ("Code", "Description", "Cost", "Sell Price", "Stock", "Category")):
            self.tree.heading(col, text=heading)
            if col == "desc":
                self.tree.column(col, width=420, anchor="w")
            elif col == "category":
                self.tree.column(col, width=300, anchor="w")
            else:
                self.tree.column(col, width=120, anchor="center")
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(0,8), pady=0)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscroll=scrollbar.set)
        scrollbar.grid(row=0, column=1, sticky="ns")

        form = ctk.CTkFrame(self.root)
        form.grid(row=1, column=0, sticky="ew", padx=12, pady=8)
        form.grid_columnconfigure(3, weight=1)

        lbl_font = ("Helvetica", 15, "bold")
        entry_font = ("Helvetica", 15)

        ctk.CTkLabel(form, text="Code:", font=lbl_font).grid(row=0, column=0, sticky="w", pady=(6,6))
        self.code_var = tk.StringVar()
        ctk.CTkEntry(form, textvariable=self.code_var, width=220, font=entry_font).grid(row=0, column=1, padx=6, pady=6, sticky="w")

        ctk.CTkLabel(form, text="Description:", font=lbl_font).grid(row=0, column=2, sticky="w", pady=(6,6))
        self.desc_var = tk.StringVar()
        ctk.CTkEntry(form, textvariable=self.desc_var, width=520, font=entry_font).grid(row=0, column=3, padx=6, pady=6, sticky="ew")

        ctk.CTkLabel(form, text="Cost:", font=lbl_font).grid(row=1, column=0, sticky="w", pady=(6,6))
        self.cost_var = tk.DoubleVar()
        ctk.CTkEntry(form, textvariable=self.cost_var, width=220, font=entry_font).grid(row=1, column=1, padx=6, pady=6, sticky="w")

        ctk.CTkLabel(form, text="Sell Price:", font=lbl_font).grid(row=1, column=2, sticky="w", pady=(6,6))
        self.sell_var = tk.DoubleVar()
        ctk.CTkEntry(form, textvariable=self.sell_var, width=220, font=entry_font).grid(row=1, column=3, padx=6, pady=6, sticky="w")

        ctk.CTkLabel(form, text="Stock:", font=lbl_font).grid(row=2, column=0, sticky="w", pady=(6,6))
        self.stock_var = tk.IntVar()
        ctk.CTkEntry(form, textvariable=self.stock_var, width=220, font=entry_font).grid(row=2, column=1, padx=6, pady=6, sticky="w")

        ctk.CTkLabel(form, text="Category:", font=lbl_font).grid(row=2, column=2, sticky="w", pady=(6,6))
        self.category_cb_var = tk.StringVar()
        self.cat_display_map = {}
        try:
            self.category_menu = ctk.CTkOptionMenu(form, values=[], variable=self.category_cb_var, width=380, height=38)
            self.category_menu.grid(row=2, column=3, padx=6, pady=6, sticky="w")
            self._use_ctk_optionmenu = True
        except Exception:
            style = ttk.Style(); style.configure("Category.TCombobox", font=("Helvetica", 14), padding=6)
            self.category_cb = ttk.Combobox(form, textvariable=self.category_cb_var, values=[], state="readonly", width=60, style="Category.TCombobox")
            self.category_cb.grid(row=2, column=3, padx=6, pady=6, sticky="w")
            self._use_ctk_optionmenu = False

        btn_frame = ctk.CTkFrame(self.root)
        btn_frame.grid(row=2, column=0, sticky="ew", padx=12, pady=10)
        btn_frame.grid_columnconfigure((0,1,2), weight=1)
        ctk.CTkButton(btn_frame, text="New Main Category", command=self.create_new_main_category,
                      width=260, height=44, font=("Helvetica", 13, "bold"), fg_color="#2563eb").grid(row=0, column=0, padx=8, pady=4, sticky="ew")
        ctk.CTkButton(btn_frame, text="New Sub Category", command=self.create_new_subcategory,
                      width=260, height=44, font=("Helvetica", 13, "bold"), fg_color="#06b6d4").grid(row=0, column=1, padx=8, pady=4, sticky="ew")
        ctk.CTkButton(btn_frame, text="Refresh Categories", command=self.load_categories_into_combobox,
                      width=220, height=44, font=("Helvetica", 13), fg_color="#10b981").grid(row=0, column=2, padx=8, pady=4, sticky="ew")

        action_row = ctk.CTkFrame(self.root)
        action_row.grid(row=3, column=0, sticky="ew", padx=12, pady=8)
        action_row.grid_columnconfigure((0,1), weight=1)
        ctk.CTkButton(action_row, text="Add / Update Item", command=self.add_update_item, width=260, height=48, fg_color="#059669", font=("Helvetica", 14, "bold")).grid(row=0, column=0, padx=8, pady=6, sticky="ew")
        ctk.CTkButton(action_row, text="Delete Item", command=self.delete_item, width=220, height=48, fg_color="#ef4444", font=("Helvetica", 14, "bold")).grid(row=0, column=1, padx=8, pady=6, sticky="ew")

    def load_categories_into_combobox(self):
        choices = get_category_choices_for_combobox()
        self.cat_display_map = {disp: cid for disp, cid in choices}
        display_list = [disp for disp, cid in choices]
        if getattr(self, "_use_ctk_optionmenu", False):
            try:
                self.category_menu.configure(values=display_list)
                if display_list: self.category_menu.set(display_list[0]); self.category_cb_var.set(display_list[0])
            except Exception:
                try: self.category_menu.destroy()
                except: pass
                style = ttk.Style(); style.configure("Category.TCombobox", font=("Helvetica", 14), padding=6)
                self.category_cb = ttk.Combobox(self.root, textvariable=self.category_cb_var, values=display_list, state="readonly", width=60, style="Category.TCombobox")
                try: self.category_cb.grid(row=2, column=3, padx=6, pady=6, sticky="w")
                except: pass
                if display_list: self.category_cb_var.set(display_list[0])
                self._use_ctk_optionmenu = False
        else:
            try:
                self.category_cb['values'] = display_list
                if display_list: self.category_cb_var.set(display_list[0])
            except: pass

    def load_items(self):
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        db.execute("SELECT code, description, cost, sell_price, stock, category_id FROM items")
        rows = db.fetchall()
        for row in rows:
            code, desc, cost, sell, stock, cat_id = row
            cat_name = get_category_path(cat_id)
            self.tree.insert("", tk.END, values=(code, desc, cost, sell, stock, cat_name))

    def on_select(self, event=None):
        sel = self.tree.selection()
        if sel:
            vals = self.tree.item(sel[0], "values")
            self.code_var.set(vals[0])
            self.desc_var.set(vals[1])
            self.cost_var.set(vals[2])
            self.sell_var.set(vals[3])
            self.stock_var.set(vals[4])
            display = vals[5] if len(vals) > 5 else "Uncategorized"
            if display in self.cat_display_map:
                try:
                    if getattr(self, "_use_ctk_optionmenu", False): self.category_menu.set(display)
                    else: self.category_cb_var.set(display)
                except:
                    try: self.category_cb_var.set(display)
                    except: pass
            else:
                self.load_categories_into_combobox()
                if display in self.cat_display_map:
                    try:
                        if getattr(self, "_use_ctk_optionmenu", False): self.category_menu.set(display)
                        else: self.category_cb_var.set(display)
                    except: pass

    def create_new_main_category(self):
        dlg = CategoryDialog(self.root, title="New Main Category", prompt="Enter main category name:")
        self.root.wait_window(dlg)
        name = dlg.result
        if not name: return
        cid = insert_category(name.strip(), None)
        if cid: messagebox.showinfo("Created", f"Category '{name}' created", parent=self.root)
        else: messagebox.showwarning("Info", f"Category '{name}' not created or already exists", parent=self.root)
        self.load_categories_into_combobox()

    def create_new_subcategory(self):
        sel_display = self.category_cb_var.get()
        parent_id = self.cat_display_map.get(sel_display)
        if parent_id is None:
            messagebox.showerror("Select parent", "Select a parent category (not 'Uncategorized') to add subcategory under", parent=self.root)
            return
        prompt = f"Enter subcategory name under:\n{sel_display}"
        dlg = CategoryDialog(self.root, title="New Sub Category", prompt=prompt)
        self.root.wait_window(dlg)
        name = dlg.result
        if not name: return
        cid = insert_category(name.strip(), parent_id)
        if cid: messagebox.showinfo("Created", f"Subcategory '{name}' created under '{sel_display}'", parent=self.root)
        else: messagebox.showwarning("Info", f"Subcategory '{name}' not created or already exists", parent=self.root)
        self.load_categories_into_combobox()

    def add_update_item(self):
        code = self.code_var.get().strip()
        desc = self.desc_var.get().strip()
        try:
            cost = float(self.cost_var.get()); sell = float(self.sell_var.get()); stock = int(self.stock_var.get())
        except Exception:
            messagebox.showerror("Error", "Invalid numeric values"); return
        if not code or not desc:
            messagebox.showerror("Error", "Code and Description required"); return
        sel_display = self.category_cb_var.get()
        cat_id = self.cat_display_map.get(sel_display)
        if cat_id is None and sel_display != "Uncategorized": cat_id = None

        db.execute("SELECT code FROM items WHERE code=?", (code,))
        if db.fetchone():
            db.execute("UPDATE items SET description=?, cost=?, sell_price=?, stock=?, category_id=? WHERE code=?",
                       (desc, cost, sell, stock, cat_id, code))
        else:
            db.execute("INSERT INTO items (code, description, cost, sell_price, stock, category_id) VALUES (?, ?, ?, ?, ?, ?)",
                       (code, desc, cost, sell, stock, cat_id))
        conn.commit()
        self.load_items()
        if self.refresh_callback: self.refresh_callback()
        messagebox.showinfo("Success", f"Item {code} saved")

    def delete_item(self):
        sel = self.tree.selection()
        if not sel: messagebox.showerror("Error", "Select an item to delete"); return
        code = self.tree.item(sel[0], "values")[0]
        if messagebox.askyesno("Confirm", f"Delete item {code}?"):
            db.execute("DELETE FROM items WHERE code=?", (code,)); conn.commit()
            self.load_items()
            if self.refresh_callback: self.refresh_callback()
            messagebox.showinfo("Deleted", f"Item {code} deleted")

class SalesSummaryWindow:
    def __init__(self, root):
        self.root = ctk.CTkToplevel(root)
        self.root.title("Sales Summary & Item Overview")
        self.root.geometry("980x620")
        add_window_controls(self.root)
        bring_window_front(self.root, root)
        self.create_widgets()
        self.refresh()
        global window_state_mgr
        try:
            if window_state_mgr:
                window_state_mgr.attach(self.root, "SalesSummaryWindow", notebook=self.notebook)
        except Exception:
            pass

    def create_widgets(self):
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=8)

        self.daily_frame = ctk.CTkFrame(self.notebook)
        self.daily_tree = ttk.Treeview(self.daily_frame, columns=("date", "sales", "profit"), show="headings")
        self.daily_tree.heading("date", text="Date")
        self.daily_tree.heading("sales", text="Total Sales")
        self.daily_tree.heading("profit", text="Profit")
        self.daily_tree.column("date", width=260); self.daily_tree.column("sales", width=160, anchor="e"); self.daily_tree.column("profit", width=160, anchor="e")
        self.daily_tree.pack(fill="both", expand=True, padx=10, pady=10)
        btn_frame = ctk.CTkFrame(self.daily_frame); btn_frame.pack(pady=6)
        ctk.CTkButton(btn_frame, text="Show Sales Chart", command=self.show_chart, fg_color="#2563eb", width=220).pack()
        self.notebook.add(self.daily_frame, text="Daily Summary")

        self.item_frame = ctk.CTkFrame(self.notebook)
        top_row = ctk.CTkFrame(self.item_frame); top_row.pack(fill="x", padx=8, pady=(8,4))
        ctk.CTkLabel(top_row, text="Search items (code / description / category):", font=FONT_MED).pack(side="left", padx=(6,8))
        self.search_var = tk.StringVar()
        self.search_entry = ctk.CTkEntry(top_row, textvariable=self.search_var, width=420, font=ENTRY_FONT)
        self.search_entry.pack(side="left", padx=(0,8))
        self.search_entry.bind("<KeyRelease>", lambda e: self.build_category_item_tree(self.search_var.get().strip()))
        ctk.CTkButton(top_row, text="Clear", width=100, command=lambda: (self.search_var.set(""), self.build_category_item_tree(""))).pack(side="left", padx=6)

        self.search_suggest_box = tk.Listbox(self.item_frame, height=5, font=FONT_SMALL, bg="#ffffff", selectbackground="#a7f3d0")
        self.search_suggest_box.pack(fill="x", padx=12, pady=(0,6))
        self.search_suggest_box.bind("<<ListboxSelect>>", self.on_search_suggest_select)
        self.search_suggest_box.bind("<Double-Button-1>", self.on_search_suggest_activate)

        cols = ("code", "desc", "cost", "sell", "sold", "qty_return", "stock", "revenue", "profit")
        self.item_tree = ttk.Treeview(self.item_frame, columns=cols, show="tree headings")
        for c, h in zip(cols, ("Code", "Description", "Cost", "Sell Price", "Qty Sold", "Qty Return", "Stock Left", "Revenue", "Profit")):
            self.item_tree.heading(c, text=h); self.item_tree.column(c, width=120, anchor="e")
        self.item_tree.column("#0", width=300, anchor="w")
        self.item_tree.pack(fill="both", expand=True, padx=10, pady=6)

        btns = ctk.CTkFrame(self.item_frame); btns.pack(fill="x", padx=8, pady=6)
        ctk.CTkButton(btns, text="Refresh", command=self.refresh, width=140).pack(side="left", padx=6)
        ctk.CTkButton(btns, text="Expand All", command=lambda: self._expand_all(self.item_tree), width=140).pack(side="left", padx=6)
        ctk.CTkButton(btns, text="Collapse All", command=lambda: self._collapse_all(self.item_tree), width=140).pack(side="left", padx=6)
        self.notebook.add(self.item_frame, text="Item Overview")

    def _expand_all(self, tree):
        for iid in tree.get_children(): self._expand_children(tree, iid)
    def _expand_children(self, tree, iid):
        tree.item(iid, open=True)
        for c in tree.get_children(iid): self._expand_children(tree, c)
    def _collapse_all(self, tree):
        for iid in tree.get_children(): self._collapse_children(tree, iid)
    def _collapse_children(self, tree, iid):
        tree.item(iid, open=False)
        for c in tree.get_children(iid): self._collapse_children(tree, c)

    def refresh(self):
        for iid in self.daily_tree.get_children(): self.daily_tree.delete(iid)
        db.execute("SELECT date(date) as d, SUM(total), SUM(profit) FROM sales GROUP BY d ORDER BY d")
        self.daily_data = db.fetchall()
        for r in self.daily_data: self.daily_tree.insert("", tk.END, values=(r[0], format_currency(r[1]), format_currency(r[2])))
        self.build_category_item_tree("")

    def build_category_item_tree(self, filter_text=""):
        for iid in self.item_tree.get_children(): self.item_tree.delete(iid)
        self.search_suggest_box.delete(0, tk.END)

        cats = load_all_categories()
        cat_map = {c[0]: {"name": c[1], "parent": c[2], "children": []} for c in cats}
        root_children = []
        for cid, info in cat_map.items():
            pid = info["parent"]
            if pid and pid in cat_map: cat_map[pid]["children"].append(cid)
            else: root_children.append(cid)

        kw = f"%{filter_text}%"
        if filter_text:
            db.execute("""
                SELECT i.code, i.description, i.cost, i.sell_price, i.stock, i.category_id
                FROM items i LEFT JOIN categories c ON i.category_id = c.id
                WHERE i.code LIKE ? OR i.description LIKE ? OR c.name LIKE ?
                ORDER BY c.name, i.description
            """, (kw, kw, kw))
        else:
            db.execute("SELECT code, description, cost, sell_price, stock, category_id FROM items ORDER BY description")
        items = db.fetchall()
        items_by_cat = {cat_id: [] for cat_id in cat_map}
        items_by_cat[None] = []
        for it in items: items_by_cat.setdefault(it[5], []).append(dict(zip(["code","desc","cost","sell","stock","cat_id"],it)))

        if filter_text:
            for it in items[:10]: self.search_suggest_box.insert(tk.END, f"{it[0]}  |  {it[1][:60]}")

        db.execute("""
            SELECT ri.product_code, SUM(ri.qty_returned), SUM(ri.refund_amount),
                   SUM(ri.qty_returned * (s.profit / NULLIF(s.quantity,0)))
            FROM return_items ri LEFT JOIN sales s ON s.id = ri.sale_id
            GROUP BY ri.product_code
        """)
        ret_map = {r[0]: {"qty": r[1] or 0, "refund": r[2] or 0.0, "profit_ret": r[3] or 0.0} for r in db.fetchall()}

        def cat_has_items(cid):
            if items_by_cat.get(cid): return True
            for child in cat_map.get(cid, {}).get("children", []):
                if cat_has_items(child): return True
            return False

        def populate_tree_with_item(parent_id, item_data):
            code, desc, cost, sell, stock = item_data["code"], item_data["desc"], item_data["cost"], item_data["sell"], item_data["stock"]
            db.execute("SELECT SUM(quantity), SUM(total), SUM(profit) FROM sales WHERE code=?", (code,))
            s = db.fetchone() or (0, 0, 0)
            qty_sold, revenue, profit = s[0] or 0, s[1] or 0.0, s[2] or 0.0
            ret_info = ret_map.get(code, {"qty":0, "refund":0.0, "profit_ret":0.0})
            qty_ret = ret_info["qty"]
            revenue -= ret_info["refund"]
            profit -= ret_info["profit_ret"]
            self.item_tree.insert(parent_id, tk.END, text=desc, values=(code, desc, format_currency(cost), format_currency(sell), qty_sold, qty_ret, stock, format_currency(revenue), format_currency(profit)))

        unc_items = items_by_cat.get(None, [])
        if unc_items:
            unc_id = self.item_tree.insert("", tk.END, text="Uncategorized", values=("",)*9, open=True)
            for it in unc_items: populate_tree_with_item(unc_id, it)

        def insert_category_node(parent_tree_id, cid):
            if filter_text and not cat_has_items(cid): return
            node_id = self.item_tree.insert(parent_tree_id, tk.END, text=get_category_path(cid, cat_map), values=("",)*9, open=bool(filter_text))
            for it in items_by_cat.get(cid, []): populate_tree_with_item(node_id, it)
            for ch in cat_map.get(cid, {}).get("children", []): insert_category_node(node_id, ch)

        for cid in sorted(root_children, key=lambda x: (cat_map[x]["name"].lower() if cat_map.get(x) else "")):
            insert_category_node("", cid)

    def on_search_suggest_select(self, event=None): pass
    def on_search_suggest_activate(self, event=None):
        sel = self.search_suggest_box.curselection()
        if not sel: return
        code = self.search_suggest_box.get(sel[0]).split()[0]
        found = self._find_item_in_tree_by_code(self.item_tree, code)
        if found:
            parent = self.item_tree.parent(found)
            while parent: self.item_tree.item(parent, open=True); parent = self.item_tree.parent(parent)
            self.item_tree.see(found); self.item_tree.selection_set(found)

    def _find_item_in_tree_by_code(self, tree, code):
        for iid in tree.get_children():
            found = self._find_in_subtree(tree, iid, code)
            if found: return found
        return None
    def _find_in_subtree(self, tree, iid, code):
        if (tree.item(iid, "values") or [""])[0] == code: return iid
        for c in tree.get_children(iid):
            f = self._find_in_subtree(tree, c, code)
            if f: return f
        return None

    def show_chart(self):
        if not hasattr(self, 'daily_data') or not self.daily_data:
            messagebox.showinfo("No Data", "No sales data to show"); return
        dates, totals, profits = [r[0] for r in self.daily_data], [r[1] for r in self.daily_data], [r[2] for r in self.daily_data]
        plt.figure(figsize=(10,5)); plt.bar(dates, totals, color="#10b981", label="Sales"); plt.bar(dates, profits, color="#f59e0b", label="Profit", alpha=0.8)
        plt.title("Daily Sales & Profit", fontsize=16); plt.xlabel("Date", fontsize=14); plt.ylabel("Amount", fontsize=14)
        plt.xticks(rotation=45); plt.legend(); plt.tight_layout(); plt.show()

class BarcodeManager:
    def __init__(self, root):
        self.root = ctk.CTkToplevel(root)
        self.root.title("Barcode Tools")
        self.root.geometry("980x720")
        self.root.grid_rowconfigure(0, weight=1)
        self.root.grid_columnconfigure(0, weight=1)
        add_window_controls(self.root)
        bring_window_front(self.root, root)

        self.preview_sticker_image = None
        self.all_items = []  # Search සඳහා සියලු items තබාගැනීමට
        self.create_widgets()
        self.load_items()

        global window_state_mgr
        try:
            if window_state_mgr:
                window_state_mgr.attach(self.root, "BarcodeManager", self.notebook)
        except Exception:
            pass

    def create_widgets(self):
        self.notebook = ttk.Notebook(self.root)
        self.notebook.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)

        self.sticker_frame = ctk.CTkFrame(self.notebook)
        self.notebook.add(self.sticker_frame, text="Print Stickers")
        self.sticker_frame.grid_rowconfigure(0, weight=1)
        self.sticker_frame.grid_columnconfigure(0, weight=3)
        self.sticker_frame.grid_columnconfigure(1, weight=2)

        # --- Left Panel ---
        left_panel = ctk.CTkFrame(self.sticker_frame)
        left_panel.grid(row=0, column=0, sticky="nsew", padx=(8, 4), pady=8)
        left_panel.grid_rowconfigure(0, weight=0) 
        left_panel.grid_rowconfigure(1, weight=1) 
        left_panel.grid_columnconfigure(0, weight=1)

        # --- Search Bar Frame ---
        search_frame = ctk.CTkFrame(left_panel, fg_color="transparent")
        search_frame.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))
        search_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(search_frame, text="Search:", font=FONT_MED).grid(row=0, column=0, sticky="w", padx=(0, 4))

        self.search_var = tk.StringVar()
        self.search_entry = ctk.CTkEntry(search_frame, textvariable=self.search_var, font=ENTRY_FONT)
        self.search_entry.grid(row=0, column=1, sticky="ew", padx=4)
        self.search_entry.bind("<KeyRelease>", self.filter_items)

        ctk.CTkButton(search_frame, text="Clear", width=70, height=28, command=self.clear_search).grid(row=0, column=2, padx=4)
        ctk.CTkButton(search_frame, text="Refresh", width=80, height=28, command=self.load_items).grid(row=0, column=3, padx=4)
        
        # --- Item TreeView ---
        tree_container = ctk.CTkFrame(left_panel)
        tree_container.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        tree_container.grid_rowconfigure(0, weight=1)
        tree_container.grid_columnconfigure(0, weight=1)
        
        cols_stickers = ("code", "desc", "sell")
        self.sticker_item_tree = ttk.Treeview(tree_container, columns=cols_stickers, show="headings", selectmode="extended")
        self.sticker_item_tree.heading("code", text="Code")
        self.sticker_item_tree.heading("desc", text="Description")
        self.sticker_item_tree.heading("sell", text="Price")
        self.sticker_item_tree.column("code", width=120)
        self.sticker_item_tree.column("desc", width=300)
        self.sticker_item_tree.column("sell", width=100, anchor="e")
        self.sticker_item_tree.grid(row=0, column=0, sticky="nsew")
        
        vsb = ttk.Scrollbar(tree_container, orient="vertical", command=self.sticker_item_tree.yview)
        self.sticker_item_tree.configure(yscroll=vsb.set)
        vsb.grid(row=0, column=1, sticky="ns")

        # --- Right Panel (Sticker Settings and Preview) ---
        right_panel = ctk.CTkFrame(self.sticker_frame)
        right_panel.grid(row=0, column=1, sticky="nsew", padx=(4, 8), pady=8)
        right_panel.grid_rowconfigure(2, weight=1) # Allow preview canvas to expand

        ctk.CTkLabel(right_panel, text="Sticker Settings", font=FONT_MED_BOLD).grid(row=0, column=0, sticky="w", padx=10, pady=(10, 8))

        self.sticker_width_var = tk.DoubleVar(value=70.0)
        self.sticker_height_var = tk.DoubleVar(value=35.0)
        self.sticker_margin_var = tk.DoubleVar(value=1.0)
        self.size_var = tk.StringVar(value="")
        self.copies_var = tk.IntVar(value=1)
        self.show_price_var = tk.BooleanVar(value=True)

        settings_form = ctk.CTkFrame(right_panel, fg_color="transparent")
        settings_form.grid(row=1, column=0, sticky="ew", padx=10, pady=4)

        ctk.CTkLabel(settings_form, text="Width (mm):").grid(row=0, column=0, sticky="w", pady=4)
        w_entry = ctk.CTkEntry(settings_form, textvariable=self.sticker_width_var, width=100)
        w_entry.grid(row=0, column=1, sticky="w", padx=6, pady=4)

        ctk.CTkLabel(settings_form, text="Height (mm):").grid(row=1, column=0, sticky="w", pady=4)
        h_entry = ctk.CTkEntry(settings_form, textvariable=self.sticker_height_var, width=100)
        h_entry.grid(row=1, column=1, sticky="w", padx=6, pady=4)
        
        ctk.CTkLabel(settings_form, text="Margin (mm):").grid(row=2, column=0, sticky="w", pady=4)
        m_entry = ctk.CTkEntry(settings_form, textvariable=self.sticker_margin_var, width=100)
        m_entry.grid(row=2, column=1, sticky="w", padx=6, pady=4)

        ctk.CTkLabel(settings_form, text="Size (e.g., XL):").grid(row=3, column=0, sticky="w", pady=4)
        size_entry = ctk.CTkEntry(settings_form, textvariable=self.size_var, width=100)
        size_entry.grid(row=3, column=1, sticky="w", padx=6, pady=4)

        ctk.CTkLabel(settings_form, text="Copies per item:").grid(row=4, column=0, sticky="w", pady=4)
        ctk.CTkEntry(settings_form, textvariable=self.copies_var, width=100).grid(row=4, column=1, sticky="w", padx=6, pady=4)

        self.price_checkbox = ctk.CTkCheckBox(settings_form, text="Show Price", variable=self.show_price_var, onvalue=True, offvalue=False, command=self.preview_stickers)
        self.price_checkbox.grid(row=5, column=0, columnspan=2, sticky="w", padx=6, pady=8)

        ctk.CTkLabel(right_panel, text="Preview", font=FONT_MED_BOLD).grid(row=2, column=0, sticky="sw", padx=10, pady=(16, 4))
        self.preview_canvas = tk.Canvas(right_panel, width=350, height=175, bg="white", highlightthickness=1, highlightbackground="gray")
        self.preview_canvas.grid(row=3, column=0, sticky="nsew", padx=10, pady=4)

        sticker_btns = ctk.CTkFrame(right_panel, fg_color="transparent")
        sticker_btns.grid(row=4, column=0, sticky="ew", pady=10, padx=10)
        ctk.CTkButton(sticker_btns, text="Preview Stickers", command=self.preview_stickers, width=140).pack(side="left", padx=5)
        ctk.CTkButton(sticker_btns, text="Print Stickers to PDF", command=self.print_stickers, fg_color="#059669", width=180).pack(side="left", padx=5)

        w_entry.bind("<KeyRelease>", lambda e: self.preview_stickers())
        h_entry.bind("<KeyRelease>", lambda e: self.preview_stickers())
        m_entry.bind("<KeyRelease>", lambda e: self.preview_stickers())
        size_entry.bind("<KeyRelease>", lambda e: self.preview_stickers())
        self.sticker_item_tree.bind("<<TreeviewSelect>>", lambda e: self.preview_stickers())

    def load_items(self):
        try:
            db.execute("SELECT code, description, sell_price FROM items ORDER BY description")
            self.all_items = db.fetchall()
        except Exception as e:
            messagebox.showerror("DB Error", f"Failed to load items:\n{e}", parent=self.root)
            self.all_items = []
        self.clear_search()
        
    def filter_items(self, event=None):
        search_term = self.search_var.get().lower().strip()
        for iid in self.sticker_item_tree.get_children():
            self.sticker_item_tree.delete(iid)
        for item in self.all_items:
            code, desc, price = item
            if search_term in str(code).lower() or search_term in str(desc).lower():
                self.sticker_item_tree.insert("", tk.END, values=(code, desc, format_currency(price)))

    def clear_search(self):
        self.search_var.set("")
        self.filter_items()

    def preview_stickers(self, event=None):
        try:
            w_mm = float(self.sticker_width_var.get())
            h_mm = float(self.sticker_height_var.get())
            size = self.size_var.get().strip().upper()
            show_price = self.show_price_var.get()
        except Exception:
            return

        sel = self.sticker_item_tree.selection()
        if not sel:
            self.preview_canvas.delete("all")
            return

        vals = self.sticker_item_tree.item(sel[0], "values")
        if not vals or vals[0] == "---":
            self.preview_canvas.delete("all")
            return
        code, desc, price_str = vals

        canvas_w = self.preview_canvas.winfo_width()
        canvas_h = self.preview_canvas.winfo_height()
        if canvas_w < 2 or canvas_h < 2:
            self.root.after(100, self.preview_stickers)
            return
            
        self.preview_canvas.delete("all")

        scale = min((canvas_w - 20) / w_mm, (canvas_h - 20) / h_mm)
        p_w, p_h = w_mm * scale, h_mm * scale
        x0, y0 = (canvas_w - p_w) / 2, (canvas_h - p_h) / 2

        self.preview_canvas.create_rectangle(x0, y0, x0 + p_w, y0 + p_h, outline="black", fill="white")
        shop_name = load_bill_settings().get("shop_name", "THE BALE SHOP")
        
        def get_font_size(base_scale_factor):
            return max(6, int(p_h * base_scale_factor))

        self.preview_canvas.create_text(x0 + p_w / 2, y0 + p_h * 0.15, text=shop_name, font=("Arial Black", get_font_size(0.12)), anchor="center")
        
        # --- START: Size සහ Barcode සඳහා Layout Logic ---
        if size:
            # Size එක ඇතුළත් කර ඇත්නම් Left/Right Layout එක
            barcode_area_x = x0
            barcode_area_width = p_w * 0.65
            size_area_x = barcode_area_x + barcode_area_width
            size_area_width = p_w * 0.35

            barcode_h = p_h * 0.35
            barcode_w = barcode_area_width * 0.9
            barcode_x = barcode_area_x + (barcode_area_width - barcode_w) / 2
            barcode_y = y0 + p_h * 0.28
            self.preview_canvas.create_rectangle(barcode_x, barcode_y, barcode_x + barcode_w, barcode_y + barcode_h, fill="grey", outline="")
            
            code_center_x = barcode_area_x + barcode_area_width / 2
            code_y = barcode_y + barcode_h + p_h * 0.03
            self.preview_canvas.create_text(code_center_x, code_y, text=code, font=("Courier", get_font_size(0.08), "bold"), anchor="n")

            circle_radius = min(size_area_width * 0.4, barcode_h * 0.5)
            circle_center_x = size_area_x + size_area_width / 2
            circle_center_y = barcode_y + barcode_h / 2
            self.preview_canvas.create_oval(circle_center_x - circle_radius, circle_center_y - circle_radius, circle_center_x + circle_radius, circle_center_y + circle_radius, fill="black", outline="")
            
            size_font_size = max(8, int(circle_radius * 0.8))
            self.preview_canvas.create_text(circle_center_x, circle_center_y, text=size, font=("Arial Black", size_font_size), fill="white", anchor="center")
        else:
            # Size එක නැතිනම්, සාමාන්‍ය Centered Layout එක
            barcode_h = p_h * 0.35
            barcode_w = p_w * 0.85
            barcode_x = x0 + (p_w - barcode_w) / 2
            barcode_y = y0 + p_h * 0.28
            self.preview_canvas.create_rectangle(barcode_x, barcode_y, barcode_x + barcode_w, barcode_y + barcode_h, fill="grey", outline="")
            self.preview_canvas.create_text(x0 + p_w / 2, barcode_y + barcode_h + p_h * 0.03, text=code, font=("Courier", get_font_size(0.08), "bold"), anchor="n")
        # --- END: Layout Logic ---

        y_item_name = y0 + p_h * 0.80
        y_price = y0 + p_h * 0.94
        self.preview_canvas.create_text(x0 + p_w * 0.05, y_item_name, text=desc, font=("Arial", get_font_size(0.09), "bold"), anchor="w")
        if show_price:
            self.preview_canvas.create_text(x0 + p_w * 0.95, y_price, text=f"RS. {price_str}", font=("Arial", get_font_size(0.10), "bold"), anchor="e")

# BarcodeManager class එක ඇතුළෙ මේ function එක replace කරන්න

    def print_stickers(self):
        if not self.sticker_item_tree.selection():
            messagebox.showerror("Error", "Select item(s) to print stickers for.", parent=self.root)
            return
        try:
            w_mm = float(self.sticker_width_var.get())
            h_mm = float(self.sticker_height_var.get())
            copies = int(self.copies_var.get())
            if w_mm <= 0 or h_mm <= 0 or copies <= 0: raise ValueError()
        except ValueError:
            messagebox.showerror("Error", "Invalid sticker dimensions or copies.", parent=self.root)
            return

        items_to_print = []
        for iid in self.sticker_item_tree.selection():
            vals = self.sticker_item_tree.item(iid, "values")
            if vals and vals[0] != "---":
                items_to_print.extend([vals] * copies)
        
        if not items_to_print:
            messagebox.showerror("Error", "No valid items selected.", parent=self.root)
            return

        first_item_code = items_to_print[0][0]
        first_item_desc = items_to_print[0][1]
        safe_desc = re.sub(r'[^\w\s-]', '', first_item_desc).strip().replace(' ', '_')
        safe_code = re.sub(r'[^\w-]', '', first_item_code).strip()
        default_filename = f"{safe_desc}_{safe_code}.pdf"
        
        filepath = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            initialfile=default_filename,
            filetypes=[("PDF Documents", "*.pdf")],
            title="Save Sticker PDF As"
        )
        if not filepath: return

        sticker_page_size = (w_mm * mm, h_mm * mm)
        c = canvas.Canvas(filepath, pagesize=sticker_page_size)
        
        shop_name = load_bill_settings().get("shop_name", "THE BALE SHOP")
        size_text = self.size_var.get().strip().upper()

        full_item_list = []
        for item in items_to_print:
            full_item_list.extend([item] * copies)

        for i, (code, desc, price_str) in enumerate(full_item_list):
            if i > 0:
                c.showPage()
            
            page_w, page_h = sticker_page_size
            
            # --- Shop Name ---
            c.setFont("Helvetica-Bold", page_h * 0.15)
            c.drawCentredString(page_w / 2, page_h * 0.85, shop_name)
            
            # --- Barcode & Size Layout ---
            if size_text:
                barcode_area_w, size_area_w = page_w * 0.75, page_w *0.25
                barcode_h, barcode_y = page_h * 0.35, page_h * 0.45

                # Barcode (Left)
                try:
                    barcode = rl_code128.Code128(code, barHeight=barcode_h, humanReadable=False)
                    barcode_x = (barcode_area_w - barcode.width) / 2
                    barcode.drawOn(c, barcode_x, barcode_y)
                    
                    # --- START: නිවැරදි කළ කොටස ---
                    # Barcode number එක, barcode එකට යටින් තබමු
                    code_y_pos = barcode_y - (page_h * 0.12)
                    c.setFont("Courier-Bold", page_h * 0.09)
                    c.drawCentredString(barcode_area_w / 2, code_y_pos, code)
                    # --- END: නිවැරදි කළ කොටස ---

                except Exception as e:
                    c.drawString(page_w * 0.1, page_h / 2, "Barcode Error")

                # Size (Right)
                circle_cx = barcode_area_w + (size_area_w / 2)
                circle_cy = barcode_y + (barcode_h / 2)
                circle_r = min(size_area_w * 0.4, barcode_h * 0.55) # ටිකක් ලොකු කළා
                c.setFillColor("black")
                c.circle(circle_cx, circle_cy, circle_r, fill=1, stroke=0)
                c.setFillColor("white")
                c.setFont("Helvetica-Bold", circle_r)
                c.drawCentredString(circle_cx, circle_cy - (circle_r * 0.35), size_text)
                c.setFillColor("black")
            else:
                # Default Centered Layout
                barcode_h, barcode_y = page_h * 0.35, page_h * 0.45
                try:
                    barcode = rl_code128.Code128(code, barHeight=barcode_h, humanReadable=False)
                    barcode_x = (page_w - barcode.width) / 2
                    barcode.drawOn(c, barcode_x, barcode_y)
                    
                    # --- START: නිවැරදි කළ කොටස ---
                    code_y_pos = barcode_y - (page_h * 0.12)
                    c.setFont("Courier-Bold", page_h * 0.09)
                    c.drawCentredString(page_w / 2, code_y_pos, code)
                    # --- END: නිවැරදි කළ කොටස ---
                except Exception:
                     c.drawString(page_w * 0.1, page_h / 2, "Barcode Error")

            # --- Bottom Text ---
            y_item_name = page_h * 0.21 # ටිකක් උඩට ගත්තා
            y_price = page_h * 0.10      # ටිකක් උඩට ගත්තා
            c.setFont("Helvetica-Bold", page_h * 0.10)
            c.drawString(page_w * 0.05, y_item_name, desc[:25])
            if self.show_price_var.get():
                c.drawRightString(page_w * 0.95, y_price, f"Rs.{price_str}")
        
        c.save()
        if messagebox.askyesno("PDF Saved", f"Sticker PDF saved as {os.path.basename(filepath)}.\nOpen now to print?", parent=self.root):
            try:
                os.startfile(filepath)
                messagebox.showinfo("Printing Instructions", "In the print dialog, please make sure you select:\n1. Your Label Printer\n2. Page Sizing: 'Actual Size' or '100%'", parent=self.root)
            except Exception as e:
                messagebox.showerror("Error", f"Could not open file automatically: {e}", parent=self.root)

class CategoryDialog(ctk.CTkToplevel):
    def __init__(self, parent, title="Input", prompt="Enter value:", initial_text=""):
        super().__init__(parent)
        self.title(title); self.result = None; self.transient(parent)
        try: self.grab_set()
        except: pass
        self.geometry("460x160"); add_window_controls(self)
        try:
            px, py, pw, ph = parent.winfo_rootx(), parent.winfo_rooty(), parent.winfo_width(), parent.winfo_height()
            w, h = self.winfo_width(), self.winfo_height(); self.geometry(f"+{px + max(0, (pw - w) // 2)}+{py + max(0, (ph - h) // 2)}")
        except: pass
        frm = ctk.CTkFrame(self); frm.pack(fill="both", expand=True, padx=12, pady=12)
        ctk.CTkLabel(frm, text=prompt, font=("Helvetica", 14, "bold")).pack(anchor="w", pady=(0,8))
        self.entry_var = tk.StringVar(value=initial_text)
        self.entry = ctk.CTkEntry(frm, textvariable=self.entry_var, width=400, height=36, font=("Helvetica", 14)); self.entry.pack(fill="x", pady=(0,8))
        self.entry.focus_set(); self.entry.bind("<Return>", lambda e: self._on_ok()); self.entry.bind("<Escape>", lambda e: self._on_cancel())
        btn_fr = ctk.CTkFrame(frm); btn_fr.pack(fill="x", pady=(8,0))
        ctk.CTkButton(btn_fr, text="OK", width=140, height=44, fg_color="#059669", command=self._on_ok).pack(side="left", expand=True, padx=6)
        ctk.CTkButton(btn_fr, text="Cancel", width=140, height=44, fg_color="#ef4444", command=self._on_cancel).pack(side="right", expand=True, padx=6)
        try: self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        except: pass
    def _on_ok(self):
        txt = (self.entry_var.get() or "").strip()
        if not txt: messagebox.showwarning("Validation", "Please enter a name", parent=self); self.entry.focus_set(); return
        self.result = txt; self.destroy()
    def _on_cancel(self):
        self.result = None; self.destroy()

class SpecialOfferManager:
    def __init__(self, root, refresh_callback=None):
        self.root = ctk.CTkToplevel(root)
        self.root.title("Special Offer")
        self.root.geometry("1100x660")
        add_window_controls(self.root)
        bring_window_front(self.root, root)
        self.refresh_callback = refresh_callback
        self.create_widgets()
        self.load_items()
        self.load_offers()
        self.load_coupons()
        global window_state_mgr
        try:
            if window_state_mgr:
                window_state_mgr.attach(self.root, "SpecialOfferManager", notebook=self.notebook)
        except Exception:
            pass

    def create_widgets(self):
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True)

        self.set_frame = ctk.CTkFrame(self.notebook)
        ctk.CTkLabel(self.set_frame, text="Select items (multi-select) and click 'Set Offer'", font=FONT_MED).pack(pady=6)
        cols = ("code", "desc", "price", "stock")
        self.item_tree = ttk.Treeview(self.set_frame, columns=cols, show="headings", selectmode="extended", height=14)
        for c, h in zip(cols, ( "Code", "Description", "Price", "Stock")):
            self.item_tree.heading(c, text=h)
            self.item_tree.column(c, width=120 if c != "desc" else 520)
        self.item_tree.pack(fill="both", expand=True, padx=8, pady=8)
        ctk.CTkButton(self.set_frame, text="Set Offer", command=self.open_set_offer_form, fg_color="#059669", width=220).pack(pady=6)
        self.notebook.add(self.set_frame, text="Set Offer")

        self.history_frame = ctk.CTkFrame(self.notebook)
        cols2 = ("id", "name", "items", "period", "discount", "sold", "revenue", "profit", "status")
        self.history_tree = ttk.Treeview(self.history_frame, columns=cols2, show="headings", height=14)
        headings = ("ID", "Name", "Items (code)", "Period", "Discount", "Qty Sold", "Revenue", "Profit", "Status")
        # --- START: වෙනස් කළ යුතු කොටස ---
        for c, h in zip(cols2, headings):
            self.history_tree.heading(c, text=h)
            if c == "period":
                # 'Period' column එකේ පළල 350ට වැඩි කරනවා
                self.history_tree.column(c, width=350, anchor="w")
            elif c == "items":
                self.history_tree.column(c, width=220, anchor="w")
            elif c == "discount":
                 self.history_tree.column(c, width=180, anchor="w")
            elif c == "name":
                self.history_tree.column(c, width=150, anchor="w")
            elif c == "id":
                self.history_tree.column(c, width=50, anchor="center")
            else:
                self.history_tree.column(c, width=120)
        # --- END: වෙනස් කළ යුතු කොටස ---
        self.history_tree.pack(fill="both", expand=True, padx=8, pady=8)
        btn_frame = ctk.CTkFrame(self.history_frame)
        btn_frame.pack(fill="x", pady=6)
        ctk.CTkButton(btn_frame, text="Refresh", command=self.load_offers, width=120).pack(side="left", padx=6)
        ctk.CTkButton(btn_frame, text="Cancel Selected Offer", command=self.cancel_selected_offer, fg_color="#ef4444", width=220).pack(side="left", padx=6)
        self.notebook.add(self.history_frame, text="Offer History")

        coupon_frame = ctk.CTkFrame(self.notebook)
        top = ctk.CTkFrame(coupon_frame)
        top.pack(fill="x", padx=8, pady=(8,4))
        ctk.CTkLabel(top, text="Search coupon code:", font=FONT_MED).pack(side="left", padx=(6,8))
        self.coupon_search_var = tk.StringVar()
        self.coupon_search_entry = ctk.CTkEntry(top, textvariable=self.coupon_search_var, width=260, font=ENTRY_FONT)
        self.coupon_search_entry.pack(side="left", padx=(0,8))
        self.coupon_search_entry.bind("<KeyRelease>", lambda e: self.filter_coupons())
        ctk.CTkButton(top, text="Clear", width=100, command=lambda: (self.coupon_search_var.set(""), self.filter_coupons())).pack(side="left", padx=6)

        cols_c = ("code", "type", "value", "expires", "used", "cancelled", "used_inv", "status")
        self.coupon_tree = ttk.Treeview(coupon_frame, columns=cols_c, show="headings", height=14)
        for c, h in zip(cols_c, ("Code", "Type", "Value", "Expires", "Used", "Cancelled", "Used Invoice", "Coupon Status")):
            self.coupon_tree.heading(c, text=h)
            self.coupon_tree.column(c, width=140 if c not in ("value", "status") else 120)
        self.coupon_tree.pack(fill="both", expand=True, padx=8, pady=6)
        btn_c = ctk.CTkFrame(coupon_frame); btn_c.pack(fill="x", padx=8, pady=6)
        ctk.CTkButton(btn_c, text="Refresh Coupons", command=self.load_coupons, width=160).pack(side="left", padx=6)
        ctk.CTkButton(btn_c, text="View Details", command=self.show_coupon_details, width=140).pack(side="left", padx=6)
        ctk.CTkButton(btn_c, text="Cancel Coupon", command=self.cancel_coupon, fg_color="#ef4444", width=160).pack(side="left", padx=6)
        self.notebook.add(coupon_frame, text="Coupons")

    def load_items(self):
        for iid in self.item_tree.get_children(): self.item_tree.delete(iid)
        db.execute("SELECT code, description, sell_price, stock FROM items")
        for r in db.fetchall(): self.item_tree.insert("", tk.END, values=r)

    def open_set_offer_form(self):
        if not self.item_tree.selection(): messagebox.showerror("Error", "Select at least one item to add to offer"); return
        items = [self.item_tree.item(iid, "values") for iid in self.item_tree.selection()]

        f = ctk.CTkToplevel(self.root); f.title("Set Offer Details"); f.geometry("780x420"); add_window_controls(f); bring_window_front(f, self.root)
        try: f.transient(self.root); f.grab_set()
        except: pass
        f.grid_rowconfigure(1, weight=1); f.grid_columnconfigure(0, weight=1); f.grid_columnconfigure(1, weight=1)

        left = ctk.CTkFrame(f); left.grid(row=1, column=0, sticky="nsew", padx=8, pady=6)
        ctk.CTkLabel(left, text="Selected Items:", font=FONT_MED).pack(anchor="w", pady=(4,6))
        sel_tree = ttk.Treeview(left, columns=("code", "desc", "price"), show="headings", height=10); sel_tree.pack(fill="both",expand=True)
        sel_tree.heading("code", text="Code"); sel_tree.heading("desc", text="Desc"); sel_tree.heading("price", text="Price")
        sel_tree.column("code", width=100); sel_tree.column("desc", width=260); sel_tree.column("price", width=80, anchor="e")
        for it in items: sel_tree.insert("", tk.END, values=(it[0], it[1], format_currency(it[2])))

        right = ctk.CTkFrame(f); right.grid(row=1, column=1, sticky="nsew", padx=8, pady=6); right.grid_columnconfigure(1, weight=1)
        name_var=tk.StringVar(value="Festival Offer");start_var=tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"));end_var=tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"));minq_var=tk.IntVar(value=1);dtype_var=tk.StringVar(value="percentage");dval_var=tk.DoubleVar(value=10.0);desc_var=tk.StringVar()
        ctk.CTkLabel(right, text="Offer Name:").grid(row=0,column=0,sticky="w");ctk.CTkEntry(right, textvariable=name_var, width=360).grid(row=0, column=1, sticky="ew", padx=6)
        ctk.CTkLabel(right, text="Start Date:").grid(row=1,column=0,sticky="w");ctk.CTkEntry(right, textvariable=start_var, width=240).grid(row=1, column=1, sticky="w", padx=6)
        ctk.CTkLabel(right, text="End Date:").grid(row=2,column=0,sticky="w");ctk.CTkEntry(right, textvariable=end_var, width=240).grid(row=2, column=1, sticky="w", padx=6)
        ctk.CTkLabel(right, text="Min Qty:").grid(row=3,column=0,sticky="w");ctk.CTkEntry(right, textvariable=minq_var, width=120).grid(row=3, column=1, sticky="w", padx=6)
        ctk.CTkLabel(right, text="Discount Type:").grid(row=4,column=0,sticky="w");ctk.CTkComboBox(right, variable=dtype_var, values=["percentage", "fixed_price"]).grid(row=4, column=1, padx=6, sticky="w")
        ctk.CTkLabel(right, text="Discount Value:").grid(row=5,column=0,sticky="w");ctk.CTkEntry(right, textvariable=dval_var, width=160).grid(row=5, column=1, sticky="w", padx=6)
        # --- START: අලුතින් එකතු කළ HELP කොටස ---
        
        # HELP text සඳහා වෙනම frame එකක්
        help_frame = ctk.CTkFrame(right, fg_color="transparent")
        help_frame.grid(row=6, column=0, columnspan=2, sticky="w", pady=(20, 0), padx=6)

        # "HELP:" කියන label එක
        ctk.CTkLabel(help_frame, text="HELP :", font=FONT_MED_BOLD).pack(anchor="w")

        # Format එක පෙන්නන label දෙක
        ctk.CTkLabel(help_frame, text="Start (YYYY-MM-DD or YYYY-MM-DD HH:MM:SS)", font=FONT_SMALL).pack(anchor="w", padx=(10,0))
        ctk.CTkLabel(help_frame, text="End (YYYY-MM-DD or YYYY-MM-DD HH:MM:SS)", font=FONT_SMALL).pack(anchor="w", padx=(10,0))
        
        # --- END: අලුතින් එකතු කළ HELP කොටස ---

        def confirm():
            start_dt, end_dt = parse_datetime_input(start_var.get()), parse_datetime_input(end_var.get())
            if not name_var.get() or not start_dt or not end_dt or end_dt < start_dt: messagebox.showerror("Error", "Valid Name, Start/End Dates required."); return
            try: minq, dval = int(minq_var.get()), float(dval_var.get())
            except: messagebox.showerror("Error", "Min Qty/Discount Value must be numeric."); return
            db.execute('INSERT INTO special_offers (name, description, start_date, end_date, min_quantity, discount_type, discount_value, status, created_at) VALUES (?,?,?,?,?,?,?,?,?)',
                (name_var.get(), desc_var.get(), start_dt.strftime("%Y-%m-%d %H:%M:%S"), end_dt.strftime("%Y-%m-%d %H:%M:%S"), minq, dtype_var.get(), dval, 'active', now_iso()))
            offer_id = db.lastrowid
            for it in items: db.execute('INSERT INTO special_offer_items (offer_id, item_code, item_name, original_price) VALUES (?,?,?,?)', (offer_id, it[0], it[1], it[2]))
            conn.commit(); messagebox.showinfo("Success", "Offer created."); f.destroy(); self.load_offers()
        btn_row=ctk.CTkFrame(f); btn_row.grid(row=2,column=0,columnspan=2,sticky="ew",pady=8); ctk.CTkButton(btn_row, text="Confirm", command=confirm).pack()

    def load_offers(self):
        auto_update_expired_offers()
        for iid in self.history_tree.get_children(): self.history_tree.delete(iid)
        db.execute("SELECT id, name, start_date, end_date, discount_type, discount_value, status FROM special_offers ORDER BY id DESC")
        for oid, name, start, end, dtype, dval, status in db.fetchall():
            db.execute("SELECT item_code FROM special_offer_items WHERE offer_id=?", (oid,)); items_str = ", ".join([r[0] for r in db.fetchall()])
            self.history_tree.insert("", tk.END, values=(oid, name, items_str, f"{start} to {end}", f"{dval} ({dtype})", "", "", "", status))

    def cancel_selected_offer(self):
        if not self.history_tree.selection(): messagebox.showerror("Error", "Select an offer to cancel"); return
        oid, status = self.history_tree.item(self.history_tree.selection()[0], "values")[0], self.history_tree.item(self.history_tree.selection()[0], "values")[8]
        if status != 'active': messagebox.showinfo("Info", "Only active offers can be cancelled."); return
        if messagebox.askyesno("Confirm", f"Cancel offer ID {oid}?"):
            db.execute("UPDATE special_offers SET status='cancelled' WHERE id=?", (oid,)); conn.commit(); self.load_offers()

    def load_coupons(self):
        for iid in self.coupon_tree.get_children(): self.coupon_tree.delete(iid)
        db.execute("SELECT code, type, value, expires_at, used, cancelled, used_invoice_no, created_at FROM coupons ORDER BY created_at DESC")
        self._all_coupons = db.fetchall()
        self.filter_coupons()

    def filter_coupons(self):
        key = (self.coupon_search_var.get() or "").strip().lower()
        for iid in self.coupon_tree.get_children(): self.coupon_tree.delete(iid)
        for r in self._all_coupons:
            code, ctype, val, exp, used, cancel, used_inv, _ = r
            if not key or key in code.lower():
                status = "cancelled" if cancel else "used" if used else "expired" if (exp and parse_datetime_input(exp) < datetime.now()) else "valid"
                self.coupon_tree.insert("", tk.END, values=(code, ctype, format_currency(val), exp or "", used, cancel, used_inv or "", status))

    def show_coupon_details(self):
        if not self.coupon_tree.selection(): return
        code = self.coupon_tree.item(self.coupon_tree.selection()[0], "values")[0]
        db.execute("SELECT * FROM coupons WHERE code=?", (code,)); r = db.fetchone()
        if not r: return
        msg = "\n".join([f"{k}: {v}" for k,v in zip(["Code","Type","Value","Created","Expires","Used","Used At","Used Inv","Printed","Note","Cancelled"], r)])
        messagebox.showinfo("Coupon Details", msg, parent=self.root)

    def cancel_coupon(self):
        if not self.coupon_tree.selection(): return
        code = self.coupon_tree.item(self.coupon_tree.selection()[0], "values")[0]
        if messagebox.askyesno("Confirm", f"Cancel coupon {code}?"):
            db.execute("UPDATE coupons SET cancelled=1 WHERE code=?", (code,)); conn.commit(); self.load_coupons()


# --- START: New Tkinter-based Discount Dialog ---
# --- START: Corrected CustomTkinter Discount Dialog ---
class DiscountDialog(ctk.CTkToplevel):
    """A CTk dialog to modify the discount for a selected item."""
    def __init__(self, parent, item_desc, current_discount):
        super().__init__(parent)
        self.title("Modify Discount")
        self.result = None
        
        self.transient(parent)
        self.after(250, self.grab_set) # A small delay can help with grab_set reliability

        # Window position
        try:
            px, py, pw, ph = parent.winfo_rootx(), parent.winfo_rooty(), parent.winfo_width(), parent.winfo_height()
            w, h = 420, 200
            self.geometry(f"{w}x{h}+{px + (pw - w) // 2}+{py + (ph - h) // 2}")
        except:
            self.geometry("420x200")

        # Main frame to hold all widgets
        main_frame = ctk.CTkFrame(self)
        main_frame.pack(fill="both", expand=True, padx=15, pady=15)

        # Item Description Label
        label_desc = ctk.CTkLabel(main_frame, text=f"Item: {item_desc[:40]}", font=FONT_MED_BOLD, wraplength=380, justify="left")
        label_desc.pack(anchor="w", pady=(0, 15))

        # Discount Entry Label
        label_entry = ctk.CTkLabel(main_frame, text="New Discount (per piece):", font=FONT_MED)
        label_entry.pack(anchor="w")

        # Entry Widget
        self.entry_var = tk.DoubleVar(value=current_discount)
        entry = ctk.CTkEntry(main_frame, textvariable=self.entry_var, font=ENTRY_FONT)
        entry.pack(fill="x", pady=(5, 20))
        entry.focus_set()
        entry.select_range(0, 'end')

        # Frame to hold the buttons
        button_frame = ctk.CTkFrame(main_frame, fg_color="transparent")
        button_frame.pack(fill="x", side="bottom")

        # OK and Cancel button functions
        def on_ok(event=None):
            try:
                new_val = self.entry_var.get()
                if new_val < 0:
                    messagebox.showwarning("Validation", "Discount cannot be negative.", parent=self)
                    return
                self.result = new_val
                self.destroy()
            except tk.TclError:
                messagebox.showerror("Invalid Input", "Please enter a valid number for the discount.", parent=self)

        def on_cancel():
            self.result = None
            self.destroy()

        # OK Button
        ok_button = ctk.CTkButton(button_frame, text="OK", command=on_ok, font=BTN_FONT, width=150, height=40, fg_color="#059669")
        ok_button.pack(side="left", expand=True, padx=(0, 5))

        # Cancel Button
        cancel_button = ctk.CTkButton(button_frame, text="Cancel", command=on_cancel, font=BTN_FONT, width=150, height=40, fg_color="#ef4444")
        cancel_button.pack(side="right", expand=True, padx=(5, 0))

        entry.bind("<Return>", on_ok)
        self.protocol("WM_DELETE_WINDOW", on_cancel)
# --- END: Corrected CustomTkinter Discount Dialog ---


if __name__ == "__main__":
    root = ctk.CTk()
    window_state_mgr = WindowStateManager()

    if os.path.exists(APP_ICON):
        try: root.iconbitmap(APP_ICON)
        except: pass

    root.withdraw()
    splash = show_splash(root, image_path=SPLASH_IMAGE, duration_ms=2200)
DB_FILE = app_path("bale_shop.db")
BILLS_FOLDER = app_path("Bills")
BARCODE_FOLDER = app_path("Barcodes")
LOGO_FOLDER = app_path("Assets")

for folder in (BILLS_FOLDER, BARCODE_FOLDER, LOGO_FOLDER):
    os.makedirs(folder, exist_ok=True)
    def start_app():
        if splash and splash.winfo_exists():
            try: splash.destroy()
            except: pass
        if window_state_mgr:
            try: window_state_mgr.attach(root, "MainWindow")
            except: pass
        BaleShop(root)
        root.deiconify()
        root.lift()

    root.after(2300, start_app)
    root.mainloop()
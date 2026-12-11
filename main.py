# -*- coding: utf-8 -*-
# © 2026 Capofusnez Lab per Revved Up Rebels. Tutti i diritti riservati. Vedi il file LICENSE.
"""
GARA SCARICHI - REVVED UP REBELS - V2.2

Programma per PC della gara scarichi, unito alla parte staff dell'app Revved Up Rebels.
- Senza collegamento funziona da solo, come la 1.7 (dati salvati sul PC).
- Con il link dello staff dell'app lavora sul foglio Google dell'evento:
    chiave GARA      -> solo la gara scarichi (dB, numero di gara, categoria)
    chiave INGRESSO  -> solo gli ingressi (entrati, donazioni, iscrizioni al cancello)
    chiave ADMIN     -> tutto, compresa la gestione degli eventi
- Se manca internet continua a funzionare: le modifiche restano in coda e partono appena torna la rete.
"""
import tkinter as tk
from tkinter import ttk
from tkinter import font as tkfont
import serial
import serial.tools.list_ports
import threading
import queue
import csv
import io
import json
import os
import re
import sys
import time
import uuid
import glob
import base64
import ctypes
import urllib.parse
import webbrowser
import requests
from PIL import Image, ImageTk, ImageDraw, ImageFont

# ============================================================
#  VERSIONE E AGGIORNAMENTI
# ============================================================
VERSIONE_CORRENTE = "2.2"
URL_VERSIONE_GITHUB = "https://raw.githubusercontent.com/capofusnez/Gara-Scarichi-Master/main/version.txt"
URL_RELEASES = "https://github.com/capofusnez/Gara-Scarichi-Master/releases"

# indirizzo principale dello script del foglio (lo stesso che usa l'app)
SCRIPT_PRINC = "AKfycbz-Q4GlKzT-QYmIGru35uSHpVuMGJeiG0xIyWWU_o-a_0ZrF9yahoI6KRzVVliZexwD"

# categorie della gara come nell'app (le Moto arriveranno più avanti)
CATEGORIE = ["Benzina", "Diesel"]
NOME_CAT = {"Benzina": "Auto Benzina", "Diesel": "Auto Diesel", "": "Senza categoria"}
STATI_FUORI_GARA = {"ATTESA", "ANNULLATO", "DA_CONFERMARE", "RIFIUTATO"}

# soglie colori del tabellone
SOGLIA_ARANCIO = 135.0
SOGLIA_ROSSO = 142.0
MAX_BARRA = 160


def versione_tupla(s):
    """'1.10' -> (1, 10): così 1.10 è più nuova di 1.7 (prima si confrontava il testo)."""
    return tuple(int(x) for x in re.findall(r"\d+", str(s)) or [0])


try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("gara.scarichi.professional.v22")
except Exception:
    pass


def ottieni_percorso_reale(nome_file):
    """File dentro l'exe (logo, icona)."""
    if getattr(sys, "frozen", False):
        cartella = sys._MEIPASS
    else:
        cartella = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(cartella, nome_file)


def ottieni_percorso_esterno(nome_file):
    """File accanto all'exe (dati, configurazione)."""
    if getattr(sys, "frozen", False):
        cartella = os.path.dirname(sys.executable)
    else:
        cartella = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(cartella, nome_file)


FILE_CONFIG = ottieni_percorso_esterno("config_gara.json")
FILE_DATI = ottieni_percorso_esterno("dati_eventi.json")
FILE_CODA = ottieni_percorso_esterno("coda_sync.json")
file_classifica = ottieni_percorso_esterno("classifica_raduno.csv")
file_backup = ottieni_percorso_esterno("backup_raduno.txt")
file_social = ottieni_percorso_esterno("classifica_finale_social.txt")
percorso_logo_angolo = ottieni_percorso_reale("logo_t.png")
# l'icona accanto all'exe ha la precedenza, altrimenti si usa quella inclusa nell'exe
percorso_icona = ottieni_percorso_esterno("icona.ico")
if not os.path.exists(percorso_icona):
    percorso_icona = ottieni_percorso_reale("icona.ico")
FILE_VECCHIO_CSV = file_classifica  # per importare i piloti della 1.7


# ============================================================
#  SALVATAGGI SICURI (prima su file temporaneo, poi si sostituisce)
# ============================================================
def scrivi_sicuro(percorso, testo):
    tmp = percorso + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(testo)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, percorso)


def salva_json(percorso, obj):
    try:
        scrivi_sicuro(percorso, json.dumps(obj, ensure_ascii=False, indent=1))
    except Exception as e:
        print("Errore salvataggio", percorso, e)


def leggi_json(percorso, default):
    try:
        with open(percorso, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


# ============================================================
#  COLLEGAMENTO CON L'APP (script del foglio Google)
# ============================================================
class ErroreServer(Exception):
    """Lo script ha risposto, ma con un errore (chiave, permesso...)."""


def leggi_link(testo):
    """Legge il link dello staff dell'app (anche quelli corti con solo k=...)."""
    t = str(testo or "").strip().replace("&amp;", "&")
    for _ in range(2):
        if re.search(r"%2[36]|%3D", t, re.I):
            t = urllib.parse.unquote(t)
    t = re.sub(r"[#?&\s]s=https?://script\.google\.com/macros/s/([\w-]+)/exec", r"#s=\1", t)
    ms = re.search(r"[#?&\s]s=([\w-]{10,})(?=&|\s|$)", t)
    mk = re.search(r"[#?&\s]k=(\w{6,})", t)
    if not mk:
        # chiave incollata da sola
        if re.fullmatch(r"\w{6,}", t):
            return {"s": SCRIPT_PRINC, "k": t}
        return None
    return {"s": ms.group(1) if ms else SCRIPT_PRINC, "k": mk.group(1)}


_sessione_http = requests.Session()


def chiama_server(conn, parametri, timeout=20):
    url = "https://script.google.com/macros/s/%s/exec" % conn["s"]
    p = {"k": conn["k"]}
    p.update({k: v for k, v in parametri.items() if v is not None})
    r = _sessione_http.get(url, params=p, timeout=timeout)
    r.raise_for_status()
    try:
        j = r.json()
    except ValueError:
        raise ConnectionError("risposta non valida")
    if not j.get("ok"):
        raise ErroreServer(j.get("errore") or "errore")
    return j


def chiama_server_post(conn, parametri, timeout=60):
    """Come chiama_server, ma in POST: serve per i dati grandi (es. la card SELEZIONATO)."""
    url = "https://script.google.com/macros/s/%s/exec" % conn["s"]
    p = {"k": conn["k"]}
    p.update({k: v for k, v in parametri.items() if v is not None})
    r = _sessione_http.post(url, data=json.dumps(p), timeout=timeout)
    r.raise_for_status()
    try:
        j = r.json()
    except ValueError:
        raise ConnectionError("risposta non valida")
    if not j.get("ok"):
        raise ErroreServer(j.get("errore") or "errore")
    return j


# ============================================================
#  DATI
# ============================================================
config = leggi_json(FILE_CONFIG, {})
config.setdefault("conn", None)
config.setdefault("evento", "")
config.setdefault("porta", "COM3")
config.setdefault("testo", "normale")   # dimensione del testo: normale / grande / molto grande

# archivio locale: per ogni evento l'ultima lista vista (serve anche senza internet)
archivio = leggi_json(FILE_DATI, {})
archivio.setdefault("eventi", [])
archivio.setdefault("ruolo", "")
archivio.setdefault("liste", {})

coda_lock = threading.Lock()
coda_op = leggi_json(FILE_CODA, [])

ui_queue = queue.Queue()        # messaggi dai thread verso la grafica
seriale_queue = queue.Queue()   # valori dB letti dal fonometro

righe = {}            # id -> riga dell'evento corrente
eventi_lista = []     # eventi visibili con la chiave
cfg_evento = {}
ruolo = "locale"
stato_rete = "locale"  # locale / online / offline / chiave
firma_righe = ""


def salva_config():
    salva_json(FILE_CONFIG, config)


def salva_archivio():
    ev = evento_corrente()
    archivio["liste"][ev] = {"rows": list(righe.values()), "cfg": cfg_evento, "quando": time.time()}
    archivio["eventi"] = eventi_lista
    archivio["ruolo"] = ruolo if collegato() else archivio.get("ruolo", "")
    salva_json(FILE_DATI, archivio)


def collegato():
    return bool(config.get("conn"))


def evento_corrente():
    return config.get("evento") or ("locale" if not collegato() else "")


def num_db(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def fmt_db(v):
    return "--.- dB" if v is None else f"{v:.1f} dB"


def nome_pilota(r):
    n = (str(r.get("nome", "")) + " " + str(r.get("cognome", ""))).strip()
    return n or str(r.get("targa", "")) or "?"


def alim_norm(v):
    v = str(v or "").strip().lower()
    if v.startswith("d") or "gasol" in v:
        return "Diesel"
    if v.startswith("b") or "benz" in v:
        return "Benzina"
    return ""


def in_gara(r):
    return bool(r.get("scarichi")) and str(r.get("stato", "")) not in STATI_FUORI_GARA


def piloti_gara():
    return [r for r in righe.values() if in_gara(r)]


def classifica_cat(cat):
    l = [r for r in piloti_gara() if alim_norm(r.get("alim")) == cat]
    l.sort(key=lambda r: (num_db(r.get("db")) is None, -(num_db(r.get("db")) or 0)))
    return l


def nuova_riga(id_, dati):
    r = {"id": id_, "nome": "", "cognome": "", "auto": "", "targa": "", "tel": "", "entrato": False,
         "pagato": False, "scarichi": False, "foto": False, "ora": "", "num": "", "db": "", "note": "",
         "alim": "", "stato": "", "zona": "", "insta": "", "gruppo": "", "fotoAuto": ""}
    r.update(dati)
    r["targa"] = str(r.get("targa", "")).upper()
    return r


def applica_campo(r, f, v):
    if f in ("entrato", "pagato", "scarichi", "foto"):
        r[f] = str(v) == "1"
        if f == "entrato":
            r["ora"] = time.strftime("%H:%M") if r[f] else ""
    elif f == "alim":
        r["alim"] = alim_norm(v)
    elif f == "db":
        n = num_db(v)
        r["db"] = "" if n is None else f"{n:.1f}"
    else:
        r[f] = str(v)


def applica_op(diz, op):
    if op["tipo"] == "add":
        diz[op["tmp"]] = nuova_riga(op["tmp"], op["dati"])
    elif op["tipo"] == "set":
        r = diz.get(op["id"])
        if r is not None:
            applica_campo(r, op["f"], op["v"])


def ops_in_coda():
    with coda_lock:
        return [dict(o) for o in coda_op]


def metti_in_coda(op):
    """Ogni modifica passa da qui: si vede subito e, se collegato, parte verso il foglio."""
    op["e"] = evento_corrente()
    applica_op(righe, op)
    if collegato():
        with coda_lock:
            coda_op.append(op)
            salva_json(FILE_CODA, coda_op)
        sync.sveglia()
    salva_archivio()
    aggiorna_tutto()


def imposta(id_, campo, valore):
    metti_in_coda({"tipo": "set", "id": id_, "f": campo, "v": valore})


def aggiungi_persona(dati, extra_set=()):
    tmp = ("LOC" if not collegato() else "TMP") + uuid.uuid4().hex[:9]
    metti_in_coda({"tipo": "add", "tmp": tmp, "dati": dati})
    for f, v in extra_set:
        imposta(tmp, f, v)
    return tmp


# ============================================================
#  THREAD DI SINCRONIZZAZIONE CON IL FOGLIO
# ============================================================
class Sincronizzatore(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self._sveglia = threading.Event()
        self._forza_lista = False

    def sveglia(self, lista=False):
        if lista:
            self._forza_lista = True
        self._sveglia.set()

    def run(self):
        ultima_lista = 0
        while True:
            conn = config.get("conn")
            if not conn:
                self._sveglia.wait(1)
                self._sveglia.clear()
                continue
            with coda_lock:
                op = dict(coda_op[0]) if coda_op else None
            if op:
                try:
                    if op["tipo"] == "set":
                        chiama_server(conn, {"a": "set", "e": op["e"], "id": op["id"], "f": op["f"], "v": op["v"]})
                    elif op["tipo"] == "add":
                        p = {"a": "add", "e": op["e"]}
                        p.update(op["dati"])
                        j = chiama_server(conn, p)
                        self._sostituisci_id(op["tmp"], j["id"])
                        ui_queue.put(("id_reale", op["tmp"], j["id"]))
                    with coda_lock:
                        if coda_op:
                            coda_op.pop(0)
                        salva_json(FILE_CODA, coda_op)
                    ui_queue.put(("rete", "online"))
                except ErroreServer as e:
                    if str(e) == "chiave":
                        ui_queue.put(("rete", "chiave"))
                        time.sleep(10)
                        continue
                    # modifica rifiutata (permesso, persona non trovata...): si toglie e si avvisa
                    with coda_lock:
                        if coda_op:
                            coda_op.pop(0)
                        salva_json(FILE_CODA, coda_op)
                    ui_queue.put(("op_rifiutata", op, str(e)))
                except Exception:
                    ui_queue.put(("rete", "offline"))
                    time.sleep(3)
                continue
            if self._forza_lista or time.time() - ultima_lista > 5:
                self._forza_lista = False
                ev = config.get("evento") or None
                try:
                    j = chiama_server(conn, {"a": "list", "e": ev})
                    ui_queue.put(("lista", j, conn))
                    ui_queue.put(("rete", "online"))
                except ErroreServer as e:
                    ui_queue.put(("rete", "chiave" if str(e) == "chiave" else "offline"))
                except Exception:
                    ui_queue.put(("rete", "offline"))
                ultima_lista = time.time()
            self._sveglia.wait(0.5)
            self._sveglia.clear()

    @staticmethod
    def _sostituisci_id(tmp, vero):
        with coda_lock:
            for o in coda_op:
                if o.get("id") == tmp:
                    o["id"] = vero
            salva_json(FILE_CODA, coda_op)


def esegui_in_background(funzione, alla_fine):
    """Per le chiamate che servono subito (eventi, nuova chiave): non bloccano la finestra."""
    def lavoro():
        try:
            ui_queue.put(("fatto", alla_fine, funzione(), None))
        except Exception as e:
            ui_queue.put(("fatto", alla_fine, None, e))
    threading.Thread(target=lavoro, daemon=True).start()


sync = Sincronizzatore()


# ============================================================
#  FONOMETRO (porta seriale)
# ============================================================
ser = None
running = False
pilota_corrente = None   # id della persona in piazzola (resta l'ultimo dopo lo STOP)
max_db_sessione = 0.0


def thread_lettura_seriale(porta_aperta):
    """Legge sempre la seriale; i valori vanno alla grafica tramite coda (Tkinter non va toccato da qui)."""
    while porta_aperta.is_open:
        try:
            linea = porta_aperta.readline().decode("utf-8", errors="ignore").strip()
        except Exception:
            ui_queue.put(("seriale_persa",))
            break
        if not linea:
            continue
        try:
            v = float(linea.replace(",", "."))
        except ValueError:
            continue
        if running:
            seriale_queue.put(v)




# ============================================================
#  STILE (colori e font dell'app Revved Up Rebels)
# ============================================================
C = {
    "asf": "#0b0b0d",    # sfondo più scuro (asfalto)
    "bg": "#121214",     # sfondo finestra
    "card": "#1f1f23",   # schede
    "card2": "#2a2a30",  # caselle e righe dentro le schede
    "riga": "#25252a",   # righe alterne delle tabelle
    "line": "#34333a",
    "ink": "#f3efe9",    # testo
    "mut": "#a7a3a0",    # testo secondario
    "ok": "#2fc173",
    "yel": "#ffc21a",
    "red": "#e3262f",
    "exh": "#ff5a47",
    "pic": "#4ea0ff",
    "vio": "#8b6cf6",
}

CARTELLA_FONT = ottieni_percorso_reale("fonts")


def carica_font_app():
    """I font dell'app sono dentro l'exe: su Windows si caricano solo per questo programma."""
    if sys.platform != "win32":
        return
    for f in glob.glob(os.path.join(CARTELLA_FONT, "*.ttf")):
        try:
            ctypes.windll.gdi32.AddFontResourceExW(f, 0x10, 0)  # FR_PRIVATE
        except Exception:
            pass


def barra_titolo_scura(win):
    """Barra del titolo in tinta: nera su Windows 11, scura su Windows 10."""
    if sys.platform != "win32":
        return
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        dwm = ctypes.windll.dwmapi
        uno = ctypes.c_int(1)
        for attr in (20, 19):  # modalità scura (19 sulle versioni vecchie di Windows 10)
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(uno), ctypes.sizeof(uno)) == 0:
                break
        colore = ctypes.c_int(0x000D0B0B)  # #0b0b0d in formato BGR
        testo = ctypes.c_int(0x00E9EFF3)   # #f3efe9
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(colore), 4)  # solo Windows 11
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(testo), 4)
        # Windows 10 ridisegna la barra solo dopo un ridimensionamento
        w, h = win.winfo_width(), win.winfo_height()
        if w > 1 and h > 1:
            win.geometry(f"{w + 1}x{h}")
            win.update_idletasks()
            win.geometry(f"{w}x{h}")
    except Exception:
        pass


def mescola(c1, c2, t):
    """Colore a metà strada tra c1 e c2 (t = 0..1)."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def testo_su(colore):
    r, g, b = (int(colore[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return C["asf"] if 0.299 * r + 0.587 * g + 0.114 * b > 0.62 else "#ffffff"


_cache_img = {}


def img_arrotondata(w, h, r, colore, bordo=None):
    """Rettangolo arrotondato con i bordi lisci (disegnato più grande e rimpicciolito)."""
    chiave = (w, h, r, colore, bordo)
    if chiave in _cache_img:
        return _cache_img[chiave]
    if len(_cache_img) > 500:
        _cache_img.clear()
    s = 3
    im = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, w * s - 1, h * s - 1], radius=max(1, r * s), fill=colore,
                        outline=bordo, width=s if bordo else 0)
    ph = ImageTk.PhotoImage(im.resize((w, h), Image.Resampling.LANCZOS))
    _cache_img[chiave] = ph
    return ph


def img_mezzo_cerchio(h, colore, lato):
    chiave = ("cap", h, colore, lato)
    if chiave in _cache_img:
        return _cache_img[chiave]
    s = 4
    im = Image.new("RGBA", (h * s, h * s), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([0, 0, h * s - 1, h * s - 1], fill=colore)
    im = im.resize((h, h), Image.Resampling.LANCZOS)
    m = h // 2
    im = im.crop((0, 0, m, h)) if lato == "sx" else im.crop((h - m, 0, h, h))
    ph = ImageTk.PhotoImage(im)
    _cache_img[chiave] = ph
    return ph


def _sfondo(w):
    try:
        return w.cget("bg")
    except tk.TclError:
        return C["bg"]


class Bottone(tk.Canvas):
    """Bottone arrotondato come nell'app."""

    def __init__(self, parent, testo, colore, comando=None, fg=None, font=None, altezza=40,
                 larghezza=None, raggio=12):
        self.sfondo = _sfondo(parent)
        self.font = font or FONT["btn"]
        self.testo, self.colore, self.comando = testo, colore, comando
        self.fg = fg
        self.raggio = raggio
        self.attivo, self._hover, self._premuto = True, False, False
        sc = 1 + (globals().get("SCALA", 1.0) - 1) * 0.5   # dimensione del testo scelta in Impostazioni
        altezza = round(altezza * sc)
        larghezza = round(larghezza * sc) if larghezza else None
        w = larghezza or tkfont.Font(root=parent, font=self.font).measure(testo) + 34
        super().__init__(parent, width=w, height=altezza, bg=self.sfondo, highlightthickness=0, bd=0, cursor="hand2")
        self._img = self.create_image(0, 0, anchor="nw")
        self._t = self.create_text(w / 2, altezza / 2, text=testo, font=self.font)
        self.bind("<Configure>", self._ridisegna)
        self.bind("<Enter>", lambda e: self._stato(hover=True))
        self.bind("<Leave>", lambda e: self._stato(hover=False, premuto=False))
        self.bind("<ButtonPress-1>", lambda e: self._stato(premuto=True))
        self.bind("<ButtonRelease-1>", self._rilascio)
        self._ridisegna()

    def _stato(self, hover=None, premuto=None):
        if hover is not None:
            self._hover = hover
        if premuto is not None:
            self._premuto = premuto
        self._ridisegna()

    def _rilascio(self, e):
        dentro = 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()
        self._stato(premuto=False)
        if dentro and self.attivo and self.comando:
            self.comando()

    def _ridisegna(self, e=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4:
            w, h = int(self.cget("width")), int(self.cget("height"))
        col = self.colore
        if not self.attivo:
            col = mescola(col, self.sfondo, 0.55)
        elif self._premuto:
            col = mescola(col, "#000000", 0.18)
        elif self._hover:
            col = mescola(col, "#ffffff", 0.12)
        self._ph = img_arrotondata(w, h, min(self.raggio, h // 2), col)
        self.itemconfig(self._img, image=self._ph)
        fg = self.fg or testo_su(self.colore)
        self.coords(self._t, w / 2, h / 2)
        self.itemconfig(self._t, text=self.testo, fill=fg if self.attivo else mescola(fg, col, 0.4))

    def imposta(self, testo=None, colore=None, attivo=None, fg=None):
        if testo is not None:
            self.testo = testo
        if colore is not None:
            self.colore = colore
        if fg is not None:
            self.fg = fg
        if attivo is not None:
            self.attivo = attivo
            self.config(cursor="hand2" if attivo else "arrow")
        self._ridisegna()


class Scheda(tk.Canvas):
    """Pannello con gli angoli arrotondati. Si mettono i widget dentro .dentro"""

    def __init__(self, parent, colore=None, raggio=16, pad=14, espandi=False, bordo=None, **kw):
        self.colore = colore or C["card"]
        self.raggio, self.pad, self.espandi, self.bordo = raggio, pad, espandi, bordo
        super().__init__(parent, bg=_sfondo(parent), highlightthickness=0, bd=0, **kw)
        self.dentro = tk.Frame(self, bg=self.colore)
        self._bg = self.create_image(0, 0, anchor="nw")
        self._win = self.create_window(pad, pad, anchor="nw", window=self.dentro)
        self.bind("<Configure>", self._ridisegna)
        self._req = None
        if not espandi:
            self.dentro.bind("<Configure>", self._adatta)
            Scheda._da_controllare.append(self)

    _da_controllare = []

    @classmethod
    def controlla_tutte(cls, finestra):
        """Se il contenuto cambia misura (es. testo più lungo), la scheda si adatta."""
        vive = []
        for s in cls._da_controllare:
            try:
                if s.winfo_exists():
                    vive.append(s)
                    if s._req != (s.dentro.winfo_reqwidth(), s.dentro.winfo_reqheight()):
                        s._adatta()
                        s._ridisegna()
            except tk.TclError:
                pass
        cls._da_controllare[:] = vive
        finestra.after(300, lambda: cls.controlla_tutte(finestra))

    def _adatta(self, e=None):
        self._req = (self.dentro.winfo_reqwidth(), self.dentro.winfo_reqheight())
        self.config(height=self._req[1] + 2 * self.pad, width=self._req[0] + 2 * self.pad)

    def _ridisegna(self, e=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10 or h < 10:
            return
        self._ph = img_arrotondata(w, h, self.raggio, self.colore, self.bordo)
        self.itemconfig(self._bg, image=self._ph)
        if self.espandi:
            self.itemconfig(self._win, width=w - 2 * self.pad, height=h - 2 * self.pad)
        else:
            self.itemconfig(self._win, width=max(w - 2 * self.pad, self.dentro.winfo_reqwidth()))

    def colora(self, colore):
        self.colore = colore
        self.dentro.config(bg=colore)
        self._ridisegna()


class Pillole(tk.Frame):
    """Linguette a pillola (al posto delle schede grigie di Windows). Stessi comandi di ttk.Notebook."""

    def __init__(self, parent, colore_attivo=None, piccole=False):
        super().__init__(parent, bg=_sfondo(parent))
        self.colore_attivo = colore_attivo or C["yel"]
        self.piccole = piccole
        self.barra = tk.Frame(self, bg=self.cget("bg"))
        self.barra.pack(fill=tk.X, pady=(0, 8 if piccole else 10))
        self._schede = []   # [frame, bottone]
        self._attiva = None

    def add(self, frame, text=""):
        h = 32 if self.piccole else 38
        b = Bottone(self.barra, text.strip(), C["card"], lambda f=frame: self.select(f), fg=C["mut"],
                    font=FONT["pill_s"] if self.piccole else FONT["pill"], altezza=h, raggio=h // 2)
        b.pack(side=tk.LEFT, padx=(0, 6))
        self._schede.append([frame, b])
        if self._attiva is None:
            self.select(frame)
        else:
            self._colora()

    def _trova(self, f):
        for i, (fr, _) in enumerate(self._schede):
            if fr is f or str(fr) == str(f):
                return i
        return -1

    def select(self, frame=None):
        if frame is None:
            return str(self._attiva) if self._attiva is not None else ""
        if self._attiva is not None and self._attiva is not frame:
            self._attiva.pack_forget()
        i = self._trova(frame)
        if i < 0:
            return ""
        self._attiva = self._schede[i][0]
        self._attiva.pack(fill=tk.BOTH, expand=True)
        self._colora()
        self.event_generate("<<NotebookTabChanged>>")

    def _colora(self):
        for fr, b in self._schede:
            on = fr is self._attiva
            b.imposta(colore=self.colore_attivo if on else C["card"], fg=testo_su(self.colore_attivo) if on else C["mut"])

    def tabs(self):
        return tuple(str(f) for f, _ in self._schede)

    def forget(self, f):
        i = self._trova(f)
        if i < 0:
            return
        fr, b = self._schede.pop(i)
        b.destroy()
        if fr is self._attiva:
            fr.pack_forget()
            self._attiva = None
            if self._schede:
                self.select(self._schede[0][0])

    def index(self, f):
        return self._trova(f)

    def tab(self, i, text=None):
        if text is not None and 0 <= i < len(self._schede):
            b = self._schede[i][1]
            b.imposta(testo=text.strip())
            b.config(width=tkfont.Font(root=self, font=b.font).measure(text.strip()) + 34)


class BarraDb(tk.Canvas):
    """Barra dei dB arrotondata, che cambia colore con le soglie."""

    def __init__(self, parent, altezza=14, sfondo_barra=None, massimo=MAX_BARRA, colori=True):
        super().__init__(parent, height=altezza, bg=_sfondo(parent), highlightthickness=0, bd=0)
        self.massimo, self.colori = massimo, colori
        self.sfondo_barra = sfondo_barra or C["asf"]
        self.valore = 0.0
        self.colore_fisso = None
        self._ids = None
        self.bind("<Configure>", lambda e: self._ridisegna(True))

    def colore_per(self, v):
        if v >= SOGLIA_ROSSO:
            return C["red"]
        if v >= SOGLIA_ARANCIO:
            return C["yel"]
        return C["ok"]

    def imposta(self, v):
        self.valore = max(0.0, float(v or 0))
        self._ridisegna()

    def _ridisegna(self, tutto=False):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10 or h < 4:
            return
        if tutto or self._ids is None:
            self.delete("all")
            self._ph_bg = img_arrotondata(w, h, h // 2, self.sfondo_barra)
            self.create_image(0, 0, anchor="nw", image=self._ph_bg)
            self._ids = (self.create_image(0, 0, anchor="nw"), self.create_rectangle(0, 0, 0, 0, width=0),
                         self.create_image(0, 0, anchor="nw"))
        col = self.colore_fisso or (self.colore_per(self.valore) if self.colori else C["yel"])
        larg = int(w * min(self.valore, self.massimo) / self.massimo)
        sx, mezzo, dx = self._ids
        m = h // 2
        if larg <= 0:
            for i in self._ids:
                self.itemconfig(i, state="hidden")
            return
        larg = max(larg, h)
        self._cap_sx = img_mezzo_cerchio(h, col, "sx")
        self._cap_dx = img_mezzo_cerchio(h, col, "dx")
        self.itemconfig(sx, image=self._cap_sx, state="normal")
        self.coords(sx, 0, 0)
        self.itemconfig(dx, image=self._cap_dx, state="normal")
        self.coords(dx, larg - m, 0)
        self.coords(mezzo, m, 0, larg - m, h)
        self.itemconfig(mezzo, fill=col, state="normal" if larg - m > m else "hidden")


def campo_testo(parent, larghezza=28, font=None, colore=None):
    """Casella di testo scura e arrotondata. Restituisce (contenitore, entry)."""
    colore = colore or C["card2"]
    s = Scheda(parent, colore=colore, raggio=10, pad=7)
    e = tk.Entry(s.dentro, font=font or FONT["campo"], width=larghezza, bg=colore, fg=C["ink"],
                 insertbackground=C["yel"], relief=tk.FLAT, bd=0, highlightthickness=0,
                 disabledbackground=colore, readonlybackground=colore,
                 selectbackground=C["yel"], selectforeground=C["asf"])
    e.pack(fill=tk.X, padx=4)
    return s, e


def etichetta(parent, testo, tipo="txt", colore=None, **kw):
    return tk.Label(parent, text=testo, bg=_sfondo(parent), fg=colore or C["ink"], font=FONT[tipo], **kw)


def nuova_finestra(titolo, parent=None):
    win = tk.Toplevel(parent or root)
    win.title(titolo)
    win.configure(bg=C["bg"])
    win.resizable(False, False)
    win.transient(parent or root)
    if os.path.exists(percorso_icona):
        try:
            win.iconbitmap(percorso_icona)
        except Exception:
            pass
    win.after(10, lambda: barra_titolo_scura(win))
    return win


def centra(win, parent=None):
    parent = parent or root
    win.update_idletasks()
    x = parent.winfo_rootx() + (parent.winfo_width() - win.winfo_width()) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - win.winfo_height()) // 3
    win.geometry(f"+{max(0, x)}+{max(0, y)}")


# ---------------- finestre di messaggio scure ----------------
def _dialogo(titolo, messaggio, tipo, bottoni, parent=None):
    parent = parent or root
    win = nuova_finestra(titolo, parent)
    win.configure(bg=C["bg"])
    risposta = [None]
    sch = Scheda(win, pad=20)
    sch.pack(padx=14, pady=14)
    d = sch.dentro
    col = {"info": C["pic"], "warning": C["yel"], "error": C["red"], "question": C["yel"]}[tipo]
    simbolo = {"info": "i", "warning": "!", "error": "×", "question": "?"}[tipo]
    riga = tk.Frame(d, bg=C["card"])
    riga.pack(fill=tk.X)
    ic = tk.Canvas(riga, width=44, height=44, bg=C["card"], highlightthickness=0)
    ic.pack(side=tk.LEFT, anchor="n", padx=(0, 14))
    ic._ph = img_arrotondata(44, 44, 22, col)
    ic.create_image(0, 0, anchor="nw", image=ic._ph)
    ic.create_text(22, 22, text=simbolo, fill=testo_su(col), font=FONT["num_s"])
    testi = tk.Frame(riga, bg=C["card"])
    testi.pack(side=tk.LEFT, fill=tk.X)
    etichetta(testi, titolo, "h2").pack(anchor="w")
    etichetta(testi, messaggio, "txt", C["mut"], justify=tk.LEFT, wraplength=420).pack(anchor="w", pady=(4, 0))
    fb = tk.Frame(d, bg=C["card"])
    fb.pack(fill=tk.X, pady=(18, 0))

    def chiudi(v):
        risposta[0] = v
        win.grab_release()
        win.destroy()

    for i, (testo, valore, colore) in enumerate(reversed(bottoni)):
        Bottone(fb, testo, colore, lambda v=valore: chiudi(v), altezza=38).pack(side=tk.RIGHT, padx=(8, 0))
    predefinito = bottoni[0][1]
    win.bind("<Return>", lambda e: chiudi(predefinito))
    win.bind("<Escape>", lambda e: chiudi(bottoni[-1][1] if len(bottoni) > 1 else predefinito))
    win.protocol("WM_DELETE_WINDOW", lambda: chiudi(bottoni[-1][1] if len(bottoni) > 1 else predefinito))
    centra(win, parent if parent.winfo_viewable() else root)
    try:
        win.grab_set()
    except tk.TclError:
        pass
    win.focus_force()
    parent.wait_window(win)
    return risposta[0]


class messagebox:
    """Stessi comandi di tkinter.messagebox, ma scure come l'app."""

    @staticmethod
    def showinfo(title, message, parent=None, **k):
        _dialogo(title, message, "info", [("OK", True, C["yel"])], parent)

    @staticmethod
    def showwarning(title, message, parent=None, **k):
        _dialogo(title, message, "warning", [("OK", True, C["yel"])], parent)

    @staticmethod
    def showerror(title, message, parent=None, **k):
        _dialogo(title, message, "error", [("OK", True, C["red"])], parent)

    @staticmethod
    def askyesno(title, message, parent=None, **k):
        return bool(_dialogo(title, message, "question", [("Sì", True, C["yel"]), ("No", False, C["line"])], parent))


def chiedi_testo(titolo, messaggio, iniziale="", parent=None, solo_numero=False):
    """Domanda con una casella di testo (scura). Restituisce il testo o None."""
    parent = parent or root
    win = nuova_finestra(titolo, parent)
    risposta = [None]
    sch = Scheda(win, pad=20)
    sch.pack(padx=14, pady=14)
    d = sch.dentro
    etichetta(d, titolo, "h2").pack(anchor="w")
    etichetta(d, messaggio, "txt", C["mut"], justify=tk.LEFT, wraplength=380).pack(anchor="w", pady=(4, 10))
    cont, e = campo_testo(d, 24, FONT["campo_big"])
    cont.pack(fill=tk.X)
    e.insert(0, iniziale)
    e.select_range(0, tk.END)
    errore = etichetta(d, "", "small", C["exh"])
    errore.pack(anchor="w")
    fb = tk.Frame(d, bg=C["card"])
    fb.pack(fill=tk.X, pady=(10, 0))

    def ok(ev=None):
        v = e.get().strip()
        if solo_numero and v and num_db(v) is None:
            errore.config(text="Scrivi un numero, per esempio 128.5")
            return
        risposta[0] = v
        win.grab_release()
        win.destroy()

    def annulla(ev=None):
        win.grab_release()
        win.destroy()

    Bottone(fb, "Salva", C["yel"], ok).pack(side=tk.RIGHT, padx=(8, 0))
    Bottone(fb, "Annulla", C["line"], annulla).pack(side=tk.RIGHT)
    win.bind("<Return>", ok)
    win.bind("<Escape>", annulla)
    win.protocol("WM_DELETE_WINDOW", annulla)
    centra(win, parent)
    try:
        win.grab_set()
    except tk.TclError:
        pass
    e.focus_force()
    parent.wait_window(win)
    return risposta[0]


# ============================================================
#  FINESTRA PRINCIPALE
# ============================================================
carica_font_app()
root = tk.Tk()
root.title(f"Gara Scarichi · Revved Up Rebels · V{VERSIONE_CORRENTE}")
root.geometry("1280x800")
root.minsize(1100, 700)
root.configure(bg=C["bg"])

if os.path.exists(percorso_icona):
    try:
        root.iconbitmap(percorso_icona)
    except Exception as e:
        print("Errore caricamento icona .ico:", e)

# font: quelli dell'app se ci sono, altrimenti Arial
_famiglie = set(tkfont.families(root))


def _f(nome, riserva):
    return nome if nome in _famiglie else riserva


F_TXT = _f("Barlow", "Arial")
F_SEMI = _f("Barlow SemiBold", F_TXT)
F_COND = _f("Barlow Condensed", "Arial Narrow" if "Arial Narrow" in _famiglie else "Arial")
F_NUM = _f("Barlow Condensed ExtraBold", F_COND)
FONT = {
    "txt": (F_TXT, 11), "small": (F_TXT, 10), "bold": (F_SEMI, 11, "bold" if F_SEMI == F_TXT else "normal"),
    "h2": (F_COND, 17, "bold"), "h1": (F_COND, 22, "bold"), "label": (F_COND, 12, "bold"),
    "btn": (F_COND, 13, "bold"), "btn_big": (F_COND, 16, "bold"), "pill": (F_COND, 14, "bold"), "pill_s": (F_COND, 12, "bold"),
    "campo": (F_TXT, 12), "campo_big": (F_TXT, 14), "tabella": (F_TXT, 12), "tab_head": (F_COND, 12, "bold"),
    "num_s": (F_NUM, 18), "num_m": (F_NUM, 30), "num_l": (F_NUM, 40), "num_xl": (F_NUM, 96),
}
SCALA = {"normale": 1.0, "grande": 1.15, "molto grande": 1.3}.get(config.get("testo"), 1.0)
# si ingrandiscono i testi da leggere; numeri giganti, titoli e linguette restano come sono, così tutto ci sta
_DA_INGRANDIRE = ("txt", "small", "bold", "campo", "campo_big", "tabella", "tab_head", "label", "btn")
_A_META = ("pill", "pill_s", "btn_big", "h1", "h2")   # crescono la metà, come l'altezza dei bottoni
FONT = {k: (v[0], round(v[1] * (SCALA if k in _DA_INGRANDIRE else 1 + (SCALA - 1) * 0.5 if k in _A_META else 1))) + tuple(v[2:])
        for k, v in FONT.items()}
FONT["num_xl"] = (F_NUM, round(96 / SCALA))   # con il testo grande il numero gigante si stringe per far stare i comandi
if SCALA > 1 and sys.platform == "win32":
    try:
        root.state("zoomed")   # con il testo grande si apre a tutto schermo
    except tk.TclError:
        pass
root.option_add("*Font", FONT["txt"])

style = ttk.Style()
style.theme_use("clam")
style.configure(".", background=C["card"], foreground=C["ink"], fieldbackground=C["card2"], bordercolor=C["card"],
                lightcolor=C["card"], darkcolor=C["card"], troughcolor=C["card"], focuscolor=C["card"], font=FONT["txt"])
style.configure("TFrame", background=C["card"])
style.configure("Treeview", background=C["card"], foreground=C["ink"], fieldbackground=C["card"], rowheight=round(34 * SCALA),
                font=FONT["tabella"], borderwidth=0, relief="flat")
style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
style.configure("Treeview.Heading", background=C["card"], foreground=C["mut"], font=FONT["tab_head"], relief="flat",
                borderwidth=0, padding=(6, 6))
style.map("Treeview.Heading", background=[("active", C["card"])], foreground=[("active", C["yel"])])
style.map("Treeview", background=[("selected", C["yel"])], foreground=[("selected", C["asf"])])
style.configure("Vertical.TScrollbar", background=C["line"], troughcolor=C["card"], bordercolor=C["card"],
                lightcolor=C["line"], darkcolor=C["line"], arrowcolor=C["mut"], gripcount=0, arrowsize=12, relief="flat")
style.map("Vertical.TScrollbar", background=[("active", C["mut"])])
for st in ("TCombobox", "Carta.TCombobox"):
    style.configure(st, fieldbackground=C["card2"], background=C["card2"], foreground=C["ink"], arrowcolor=C["yel"],
                    bordercolor=C["card2"], lightcolor=C["card2"], darkcolor=C["card2"], padding=(8, 5),
                    selectbackground=C["card2"], selectforeground=C["ink"], arrowsize=16)
    style.map(st, fieldbackground=[("readonly", C["card2"]), ("disabled", C["card"])],
              foreground=[("disabled", C["mut"]), ("readonly", C["ink"])],
              background=[("active", C["line"]), ("readonly", C["card2"])],
              selectbackground=[("readonly", C["card2"])], selectforeground=[("readonly", C["ink"])])
root.option_add("*TCombobox*Listbox.background", C["card2"])
root.option_add("*TCombobox*Listbox.foreground", C["ink"])
root.option_add("*TCombobox*Listbox.selectBackground", C["yel"])
root.option_add("*TCombobox*Listbox.selectForeground", C["asf"])
root.option_add("*TCombobox*Listbox.font", FONT["campo"])
root.option_add("*TCombobox*Listbox.borderWidth", 0)
for st in ("TCheckbutton", "TRadiobutton"):
    style.configure(st, background=C["card"], foreground=C["ink"], font=FONT["bold"], indicatorbackground=C["card2"],
                    indicatorforeground=C["yel"], upperbordercolor=C["line"], lowerbordercolor=C["line"], focuscolor=C["card"],
                    indicatormargin=(0, 0, 8, 0))
    style.map(st, background=[("active", C["card"])], indicatorbackground=[("selected", C["card2"]), ("active", C["line"])])


def combo(parent, larghezza=28, valori=(), font=None):
    """Tendina scura dentro una pillola arrotondata. Restituisce (contenitore, combobox)."""
    s = Scheda(parent, colore=C["card2"], raggio=10, pad=3)
    cb = ttk.Combobox(s.dentro, values=list(valori), state="readonly", font=font or FONT["campo"], width=larghezza,
                      style="Carta.TCombobox")
    cb.pack(fill=tk.X)
    return s, cb


root.after(30, lambda: barra_titolo_scura(root))
root.after(300, lambda: Scheda.controlla_tutte(root))

# ---------------- BARRA IN ALTO ----------------
frame_top = Scheda(root, raggio=18, pad=10)
frame_top.pack(fill=tk.X, padx=14, pady=(12, 8))
top = frame_top.dentro

logo_header_img = None
if os.path.exists(percorso_logo_angolo):
    try:
        _lg = Image.open(percorso_logo_angolo).convert("RGBA")
        _lg.thumbnail((44, 44), Image.Resampling.LANCZOS)
        logo_header_img = ImageTk.PhotoImage(_lg)
        tk.Label(top, image=logo_header_img, bg=C["card"]).pack(side=tk.LEFT, padx=(4, 10))
    except Exception as e:
        print("Errore logo barra:", e)
fr_titolo = tk.Frame(top, bg=C["card"])
fr_titolo.pack(side=tk.LEFT, padx=(0, 18))
etichetta(fr_titolo, "GARA SCARICHI", "h2", C["ink"]).pack(anchor="w")
etichetta(fr_titolo, f"Revved Up Rebels · v{VERSIONE_CORRENTE}", "small", C["mut"]).pack(anchor="w")

Bottone(top, "Impostazioni", C["line"], lambda: apri_finestra_impostazioni(), fg=C["ink"], altezza=36,
        raggio=18).pack(side=tk.LEFT, padx=(0, 10))


def spia(parent):
    """Pillola con il pallino colorato: (scheda, canvas, id pallino, etichetta)."""
    s = Scheda(parent, colore=C["card2"], raggio=16, pad=7)
    cv = tk.Canvas(s.dentro, width=12, height=12, bg=C["card2"], highlightthickness=0)
    cv.pack(side=tk.LEFT, padx=(4, 6))
    pallino = cv.create_oval(1, 1, 11, 11, fill=C["red"], outline="")
    lbl = tk.Label(s.dentro, text="", bg=C["card2"], fg=C["red"], font=FONT["label"])
    lbl.pack(side=tk.LEFT, padx=(0, 6))
    return s, cv, pallino, lbl


sp_fono, canvas_spia, disegno_spia, lbl_status = spia(top)
sp_fono.pack(side=tk.LEFT, padx=(0, 8))
lbl_status.config(text="FONOMETRO OFF")
sp_app, canvas_app, disegno_app, lbl_app = spia(top)
sp_app.pack(side=tk.LEFT, padx=(0, 14))
lbl_app.config(text="SOLO PC", fg=C["mut"])
canvas_app.itemconfig(disegno_app, fill=C["mut"])

etichetta(top, "EVENTO", "label", C["mut"]).pack(side=tk.LEFT, padx=(0, 6))
cont_evento, combo_evento = combo(top, round(30 / SCALA ** 2))
cont_evento.pack(side=tk.LEFT)

btn_show = Bottone(top, "Apri tabellone pubblico" if SCALA == 1 else "Tabellone", C["vio"], lambda: apri_tabellone_pubblico(), altezza=38)
btn_podio_principale = Bottone(top, "Mostra podio finale" if SCALA == 1 else "Podio", C["exh"], lambda: azione_podio_principale(), altezza=38)

COPYRIGHT = "© 2026 Capofusnez Lab per Revved Up Rebels · Tutti i diritti riservati"
tk.Label(root, text=COPYRIGHT, bg=C["bg"], fg="#77767a", font=FONT["small"]).pack(side=tk.BOTTOM, pady=(0, 8))
notebook_main = Pillole(root)
notebook_main.pack(fill=tk.BOTH, expand=True, padx=14, pady=(0, 6))

# ============================================================
#  SCHEDA GARA
# ============================================================
tab_gara = tk.Frame(notebook_main, bg=C["bg"])

frame_sinistra = tk.Frame(tab_gara, bg=C["bg"], width=470)
frame_sinistra.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 12))
frame_sinistra.pack_propagate(False)

box_speaker_s = Scheda(frame_sinistra, raggio=18, pad=16)
box_speaker_s.pack(fill=tk.X, side=tk.BOTTOM, pady=(12, 0))
box_speaker = box_speaker_s.dentro
etichetta(box_speaker, "RECORD ASSOLUTO DEL RADUNO", "label", C["yel"]).pack(anchor="w")
fr_rec = tk.Frame(box_speaker, bg=C["card"])
fr_rec.pack(fill=tk.X, pady=(4, 0))
lbl_rec_assoluto_val = tk.Label(fr_rec, text="--.- dB", bg=C["card"], fg=C["exh"], font=FONT["num_m"])
lbl_rec_assoluto_val.pack(side=tk.RIGHT)
lbl_rec_assoluto_info = tk.Label(fr_rec, text="Nessun lancio registrato", bg=C["card"], fg=C["mut"], font=FONT["txt"],
                                 justify=tk.LEFT, anchor="w")
lbl_rec_assoluto_info.pack(side=tk.LEFT, fill=tk.X, expand=True, anchor="w")

box_prova_s = Scheda(frame_sinistra, raggio=20, pad=18, espandi=True)
box_prova_s.pack(fill=tk.BOTH, expand=True)
box_prova = box_prova_s.dentro

etichetta(box_prova, "IN PIAZZOLA", "label", C["mut"]).pack()
lbl_pilota_attivo = tk.Label(box_prova, text="Nessun pilota in piazzola", bg=C["card"], fg=C["ink"], font=FONT["h2"],
                             wraplength=400)
lbl_pilota_attivo.pack(pady=(0, 8))

cont_piloti, combo_piloti_prova = combo(box_prova, 40)
cont_piloti.pack(fill=tk.X, pady=(0, 6))
ids_combo_piloti = []

lbl_db_live = tk.Label(box_prova, text="--.-", bg=C["card"], fg=C["ok"], font=FONT["num_xl"])
lbl_db_live.pack(pady=(4, 0))

pbar_operatore = BarraDb(box_prova, altezza=16, sfondo_barra=C["asf"])
pbar_operatore.pack(fill=tk.X, padx=8, pady=(0, 6))

lbl_db_max = tk.Label(box_prova, text="Max 0.0 dB", bg=C["card"], fg=C["yel"], font=FONT["num_m"])
lbl_db_max.pack(pady=(2, 12))

btn_start_prova = Bottone(box_prova, "START MISURAZIONE", C["ok"], lambda: gestione_prova(), font=FONT["btn_big"],
                          altezza=54, raggio=14)
btn_start_prova.pack(fill=tk.X, pady=(0, 8))
btn_annulla_lancio = Bottone(box_prova, "Annulla / resetta lancio", C["line"], lambda: annulla_lancio_corrente(),
                             fg=C["yel"], altezza=42)
btn_annulla_lancio.pack(fill=tk.X)
# i comandi restano sempre visibili in basso, anche con il testo grande
for _w, _pk in ((btn_annulla_lancio, {}), (btn_start_prova, {"pady": (0, 8)}), (lbl_db_max, {"pady": (2, 8)}),
                (pbar_operatore, {"padx": 8, "pady": (0, 4)})):
    _w.pack_forget()
for _w, _pk in ((btn_annulla_lancio, {}), (btn_start_prova, {"pady": (0, 8)}), (lbl_db_max, {"pady": (2, 8)}),
                (pbar_operatore, {"padx": 8, "pady": (0, 4)})):
    _w.pack(side=tk.BOTTOM, fill=tk.X if _w is not lbl_db_max else None, **_pk)
lbl_db_live.pack_forget()   # il numero grande cede spazio per ultimo
lbl_db_live.pack(pady=(4, 0))

frame_destra_s = Scheda(tab_gara, raggio=20, pad=16, espandi=True)
frame_destra_s.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)
frame_destra = frame_destra_s.dentro

# top 3 per categoria (apribile/chiudibile)
frame_container_tendina = tk.Frame(frame_destra, bg=C["card"])
frame_container_tendina.pack(fill=tk.X, pady=(0, 10))
tendina_visibile = True


def toggle_tendina():
    global tendina_visibile
    if tendina_visibile:
        content_tendina_frame.pack_forget()
        btn_toggle_tendina.imposta(testo="▸  Mostra il podio per categoria")
    else:
        content_tendina_frame.pack(fill=tk.X, pady=(8, 0))
        btn_toggle_tendina.imposta(testo="▾  Podio per categoria")
    tendina_visibile = not tendina_visibile


fr_tend_head = tk.Frame(frame_container_tendina, bg=C["card"])
fr_tend_head.pack(fill=tk.X)
btn_toggle_tendina = Bottone(fr_tend_head, "▾  Podio per categoria", C["card2"], toggle_tendina, fg=C["yel"], altezza=36)
btn_toggle_tendina.pack(side=tk.LEFT)
categoria_tendina_var = tk.StringVar(value=NOME_CAT["Benzina"])
content_tendina_frame = Scheda(frame_container_tendina, colore=C["card2"], raggio=14, pad=10)
content_tendina_frame.pack(fill=tk.X, pady=(8, 0))
fr_tend_sel = tk.Frame(content_tendina_frame.dentro, bg=C["card2"])
fr_tend_sel.pack(fill=tk.X, pady=(0, 6))
bottoni_tendina = {}


def scegli_tendina(nome):
    categoria_tendina_var.set(nome)
    for n, b in bottoni_tendina.items():
        b.imposta(colore=C["exh"] if n == nome else C["card"], fg=testo_su(C["exh"]) if n == nome else C["mut"])
    aggiorna_tendina_principale()


for c in CATEGORIE:
    b = Bottone(fr_tend_sel, NOME_CAT[c], C["card"], lambda n=NOME_CAT[c]: scegli_tendina(n), fg=C["mut"],
                font=FONT["pill_s"], altezza=30, raggio=15)
    b.pack(side=tk.LEFT, padx=(0, 6))
    bottoni_tendina[NOME_CAT[c]] = b
tree_tendina_top3 = ttk.Treeview(content_tendina_frame.dentro, columns=("Pos", "Pilota", "dB"), show="headings", height=3,
                                 style="Tendina.Treeview")
style.configure("Tendina.Treeview", background=C["card2"], fieldbackground=C["card2"], rowheight=round(32 * SCALA))
style.configure("Tendina.Treeview.Heading", background=C["card2"])
style.map("Tendina.Treeview.Heading", background=[("active", C["card2"])])
style.layout("Tendina.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
for c, t, w in (("Pos", "POS", 60), ("Pilota", "PILOTA", 260), ("dB", "RECORD", 110)):
    tree_tendina_top3.heading(c, text=t)
    tree_tendina_top3.column(c, width=w, anchor=tk.W if c == "Pilota" else tk.CENTER)
tree_tendina_top3.pack(fill=tk.X)
tree_tendina_top3.tag_configure("pari", background=C["card2"])
tree_tendina_top3.tag_configure("dispari", background=C["card2"])

notebook_cat = Pillole(frame_destra, colore_attivo=C["exh"], piccole=True)
notebook_cat.pack(fill=tk.BOTH, expand=True)


def crea_tabella(parent, colonne):
    """Tabella scura con barra di scorrimento. colonne = [(id, titolo, larghezza, allineamento)]"""
    frame = tk.Frame(parent, bg=C["card"])
    tree = ttk.Treeview(frame, columns=[c[0] for c in colonne], show="headings")
    for c, t, w, a in colonne:
        tree.heading(c, text=t)
        tree.column(c, width=w, anchor=a)
    sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    sb.pack(side=tk.RIGHT, fill=tk.Y, padx=(6, 0))
    tree.tag_configure("pari", background=C["riga"])
    tree.tag_configure("dispari", background=C["card"])
    tree.tag_configure("vuoto", foreground=C["mut"])
    return frame, tree


alberi_cat = {}
for cat in CATEGORIE + [""]:
    fr, tr = crea_tabella(notebook_cat, [("Num", "N°", 50, tk.CENTER), ("Pilota", "PILOTA", 180, tk.W),
                                         ("Auto", "AUTO / TARGA", 200, tk.W), ("dB", "RECORD", 110, tk.CENTER)])
    notebook_cat.add(fr, text=NOME_CAT[cat])
    alberi_cat[cat] = tr

frame_comandi_classifica = tk.Frame(frame_destra, bg=C["card"])
frame_comandi_classifica.pack(fill=tk.X, pady=(12, 0))
btn_aggiungi_pilota = Bottone(frame_comandi_classifica, "Aggiungi pilota", C["ok"], lambda: apri_finestra_registrazione(True))
btn_modifica = Bottone(frame_comandi_classifica, "Modifica dB", C["pic"], lambda: modifica_db_manuale())
btn_categoria = Bottone(frame_comandi_classifica, "Categoria", C["card2"], lambda: cambia_categoria(), fg=C["ink"])
btn_numero = Bottone(frame_comandi_classifica, "N° gara", C["card2"], lambda: cambia_numero_gara(), fg=C["ink"])
btn_togli_gara = Bottone(frame_comandi_classifica, "Togli dalla gara", C["red"], lambda: togli_dalla_gara())

# ============================================================
#  SCHEDA INGRESSI
# ============================================================
tab_ingressi = tk.Frame(notebook_main, bg=C["bg"])
ing_s = Scheda(tab_ingressi, raggio=20, pad=16, espandi=True)
ing_s.pack(fill=tk.BOTH, expand=True)
ing = ing_s.dentro
frame_ing_top = tk.Frame(ing, bg=C["card"])
frame_ing_top.pack(fill=tk.X, pady=(0, 12))
cerca_var = tk.StringVar()
cont_cerca, entry_cerca = campo_testo(frame_ing_top, 30, FONT["campo_big"])
entry_cerca.config(textvariable=cerca_var)
etichetta(frame_ing_top, "CERCA", "label", C["mut"]).pack(side=tk.LEFT, padx=(0, 8))
cont_cerca.pack(side=tk.LEFT)
Bottone(frame_ing_top, "×", C["card2"], lambda: (cerca_var.set(""), entry_cerca.focus_set()), fg=C["mut"],
        larghezza=40, altezza=40, raggio=20, font=FONT["h2"]).pack(side=tk.LEFT, padx=6)
fr_cont = tk.Frame(frame_ing_top, bg=C["card"])
fr_cont.pack(side=tk.RIGHT)
conteggi = {}
for chiave, titolo, col in (("entrati", "CHECK-IN", C["ok"]), ("senza", "SENZA DONAZIONE", C["yel"]),
                            ("donazioni", "DONAZIONI", C["pic"]), ("gara", "IN GARA", C["exh"])):
    s = Scheda(fr_cont, colore=C["card2"], raggio=12, pad=8)
    s.pack(side=tk.LEFT, padx=(8, 0))
    v = tk.Label(s.dentro, text="0", bg=C["card2"], fg=col, font=FONT["num_s"])
    v.pack()
    t = tk.Label(s.dentro, text=titolo, bg=C["card2"], fg=C["mut"], font=FONT["small"])
    t.pack()
    conteggi[chiave] = v
    conteggi[chiave + "_scheda"] = s
    conteggi[chiave + "_titolo"] = t
lbl_conteggi = conteggi["entrati"]  # compatibilità

frame_ing_lista, tree_ingressi = crea_tabella(ing, [
    ("Nome", "NOME", 220, tk.W), ("Auto", "AUTO", 200, tk.W), ("Targa", "TARGA", 110, tk.CENTER),
    ("Entrato", "ENTRATO", 110, tk.CENTER), ("Pagato", "DONAZIONE", 110, tk.CENTER),
    ("Scarichi", "GARA SCARICHI", 130, tk.CENTER), ("Zona", "ZONA", 110, tk.CENTER), ("Stato", "STATO", 140, tk.CENTER)])
frame_ing_lista.pack(fill=tk.BOTH, expand=True)
tree_ingressi.tag_configure("dentro", foreground=C["ok"])
tree_ingressi.tag_configure("fuori", foreground=C["mut"])

frame_ing_cmd = tk.Frame(ing, bg=C["card"])
frame_ing_cmd.pack(fill=tk.X, pady=(12, 0), side=tk.BOTTOM, before=frame_ing_lista)
bottoni_ingressi = {}
for chiave, testo, col, cmd in (("entrato", "Entrato sì / no", C["ok"], lambda: toggle_ingresso("entrato")),
                                ("pagato", "Donazione sì / no", C["pic"], lambda: toggle_ingresso("pagato")),
                                ("scarichi", "Gara scarichi sì / no", C["exh"], lambda: toggle_ingresso("scarichi")),
                                ("zona", "Zona", C["vio"], lambda: scegli_zona()),
                                ("iscrivi", "Iscrivi al cancello", C["yel"], lambda: apri_finestra_registrazione(False))):
    bottoni_ingressi[chiave] = Bottone(frame_ing_cmd, testo, col, cmd, font=FONT["btn_big"], altezza=50, raggio=14)
    bottoni_ingressi[chiave].pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)

# come chiamare il pagamento: dipende dal tipo di ingresso dell'evento (come nell'app)
# stesse parole dell'app (Contributo per gli eventi a pagamento, Donazione per quelli a offerta libera)
TESTI_PAG = {
    "quota": {"colonna": "CONTRIBUTO", "si": "✓ Pagato", "bottone": "Contributo sì / no", "senza": "SENZA CONTRIBUTO",
              "tot": "CONTRIBUTI", "fatto": "Ha pagato il contributo", "nome": "Contributo"},
    "donazione": {"colonna": "DONAZIONE", "si": "✓ Fatta", "bottone": "Donazione sì / no", "senza": "SENZA DONAZIONE",
                  "tot": "DONAZIONI", "fatto": "Ha fatto la donazione", "nome": "Donazione"},
}
_colonne_mostrate = [None]


def tipo_pagamento():
    """gratis / donazione / quota, come lo decide l'evento nell'app."""
    if not collegato():
        return "donazione"
    e = cfg_evento or evento_da_id(evento_corrente()) or {}
    if e.get("pag") in ("gratis", "donazione", "quota"):
        return e["pag"]
    return "donazione" if (num_db(e.get("prezzo")) or num_db(e.get("prezzoScarichi"))) else "gratis"


def zona_corta(z):
    return str(z or "").split(":")[0].strip()


def zone_evento():
    """Le zone del parcheggio scritte nell'evento (una per riga, come nell'app)."""
    zone = []
    for riga in str((cfg_evento or {}).get("zone", "")).split("\n"):
        z = zona_corta(riga)
        if z and z not in zone:
            zone.append(z)
    return zone


def funzioni_evento():
    return (cfg_evento or {}).get("funz") or {}


def zona_attiva():
    """Come nell'app: Mappa e zone accesa, 'Assegna una zona a ogni auto' accesa e almeno una zona."""
    f = funzioni_evento()
    return collegato() and bool(f.get("mappa")) and f.get("zonaAuto") is not False and bool(zone_evento())


def applica_tipo_pagamento():
    tipo, zona_on = tipo_pagamento(), zona_attiva()
    if _colonne_mostrate[0] == (tipo, zona_on):
        return
    _colonne_mostrate[0] = (tipo, zona_on)
    colonne = ["Nome", "Auto", "Targa", "Entrato", "Pagato", "Scarichi", "Zona", "Stato"]
    ordine = ["entrato", "pagato", "scarichi", "zona", "iscrivi"]
    for b in bottoni_ingressi.values():
        b.pack_forget()
    if tipo == "gratis":
        # evento gratuito: niente colonna, niente bottone, niente contatore dei pagamenti
        colonne.remove("Pagato")
        ordine.remove("pagato")
        conteggi["donazioni_scheda"].pack_forget()
        conteggi["senza_scheda"].pack_forget()
    else:
        t = TESTI_PAG[tipo]
        tree_ingressi.heading("Pagato", text=t["colonna"])
        bottoni_ingressi["pagato"].imposta(testo=t["bottone"])
        conteggi["donazioni_titolo"].config(text=t["tot"])
        conteggi["senza_titolo"].config(text=t["senza"])
        conteggi["senza_scheda"].pack(side=tk.LEFT, padx=(8, 0), before=conteggi["gara_scheda"])
        conteggi["donazioni_scheda"].pack(side=tk.LEFT, padx=(8, 0), before=conteggi["gara_scheda"])
    if not zona_on:
        colonne.remove("Zona")
        ordine.remove("zona")
    tree_ingressi.configure(displaycolumns=colonne)
    for k in ordine:
        bottoni_ingressi[k].pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)
    root.after_idle(allarga_colonne_ingressi)


LARGHEZZE_ING = {"Nome": 220, "Auto": 200, "Targa": 110, "Entrato": 110, "Pagato": 110, "Scarichi": 130, "Zona": 110, "Stato": 140}


def allarga_colonne_ingressi(event=None):
    """Le colonne visibili si allargano fino a riempire la tabella."""
    w = tree_ingressi.winfo_width()
    if w < 100:
        return
    visibili = [c for c in tree_ingressi["displaycolumns"] if c in LARGHEZZE_ING] or list(LARGHEZZE_ING)
    tot = sum(LARGHEZZE_ING[c] for c in visibili)
    for c in visibili:
        tree_ingressi.column(c, width=int(LARGHEZZE_ING[c] * (w - 4) / tot))


tree_ingressi.bind("<Configure>", allarga_colonne_ingressi, add="+")
etichetta(ing, "Doppio clic = entrato / non entrato · Invio nella ricerca o pass letto col lettore QR = scheda della persona",
          "small", C["mut"]).pack(pady=(8, 0), side=tk.BOTTOM, before=frame_ing_cmd)


class Interruttore(tk.Frame):
    """Interruttore a pillola come nell'app (acceso verde, spento grigio)."""

    def __init__(self, parent, testo, variabile, sotto="", comando=None, piccolo=False):
        bg = _sfondo(parent)
        super().__init__(parent, bg=bg, cursor="hand2")
        self.var, self.comando = variabile, comando
        w, h = (40, 22) if piccolo else (46, 26)
        self.cv = tk.Canvas(self, width=w, height=h, bg=bg, highlightthickness=0, cursor="hand2")
        self.cv.pack(side=tk.LEFT, padx=(0, 10), anchor="n", pady=2)
        self._larg, self._alt = w, h
        testi = tk.Frame(self, bg=bg, cursor="hand2")
        testi.pack(side=tk.LEFT, fill=tk.X)
        self.lbl = tk.Label(testi, text=testo, bg=bg, fg=C["ink"], font=FONT["small"] if piccolo else FONT["bold"], anchor="w",
                            cursor="hand2")
        self.lbl.pack(anchor="w")
        self.sotto = None
        if sotto:
            self.sotto = tk.Label(testi, text=sotto, bg=bg, fg=C["mut"], font=FONT["small"], anchor="w", justify=tk.LEFT,
                                  wraplength=260, cursor="hand2")
            self.sotto.pack(anchor="w")
        for wdg in (self, self.cv, testi, self.lbl) + ((self.sotto,) if self.sotto else ()):
            wdg.bind("<Button-1>", self._clic)
        variabile.trace_add("write", lambda *a: self._disegna())
        self._disegna()

    def _clic(self, e=None):
        self.var.set(not self.var.get())
        if self.comando:
            self.comando()

    def _disegna(self):
        on = bool(self.var.get())
        w, h = self._larg, self._alt
        self.cv.delete("all")
        self._ph = img_arrotondata(w, h, h // 2, C["ok"] if on else "#444448")
        self.cv.create_image(0, 0, anchor="nw", image=self._ph)
        d = h - 6
        x = w - d - 3 if on else 3
        self._pallino = img_arrotondata(d, d, d // 2, "#ffffff")
        self.cv.create_image(x, 3, anchor="nw", image=self._pallino)


# ============================================================
#  SCHEDA EVENTI (solo amministratore)
# ============================================================
tab_eventi = tk.Frame(notebook_main, bg=C["bg"])
ev_lista_s = Scheda(tab_eventi, raggio=20, pad=16, espandi=True, width=470)
ev_lista_s.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 12))
frame_ev_lista = ev_lista_s.dentro
etichetta(frame_ev_lista, "EVENTI", "h2").pack(anchor="w", pady=(0, 8))
fr_tev, tree_eventi = crea_tabella(frame_ev_lista, [("Nome", "EVENTO", 170, tk.W), ("Data", "DATA", 90, tk.CENTER),
                                                    ("Iscritti", "ISCR.", 50, tk.CENTER), ("Stato", "ISCRIZIONI", 90, tk.CENTER)])
fr_tev.pack(fill=tk.BOTH, expand=True)
tree_eventi.tag_configure("arch", foreground=C["mut"])
frame_ev_btn = tk.Frame(frame_ev_lista, bg=C["card"])
frame_ev_btn.pack(fill=tk.X, pady=(12, 0))
Bottone(frame_ev_btn, "Nuovo evento", C["ok"], lambda: nuovo_evento()).pack(side=tk.LEFT, padx=(0, 8))
Bottone(frame_ev_btn, "Lavora su questo evento", C["yel"], lambda: usa_evento_selezionato()).pack(side=tk.LEFT)
frame_ev_btn2 = tk.Frame(frame_ev_lista, bg=C["card"])
frame_ev_btn2.pack(fill=tk.X, pady=(8, 0))
btn_manda_pass = Bottone(frame_ev_btn2, "Manda i pass via email", C["pic"], lambda: manda_pass())
btn_manda_pass.pack(side=tk.LEFT, padx=(0, 8))
btn_risultati_contest = Bottone(frame_ev_btn2, "Risultati contest", C["exh"], lambda: risultati_contest())
btn_risultati_contest.pack(side=tk.LEFT)
etichetta(frame_ev_lista, "Pass e contest riguardano l'evento su cui stai lavorando (quello scelto in alto).",
          "small", C["mut"], wraplength=420, justify=tk.LEFT).pack(anchor="w", pady=(6, 0))

ev_form_s = Scheda(tab_eventi, raggio=20, pad=22, espandi=True)
ev_form_s.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
frame_ev_form = ev_form_s.dentro
lbl_titolo_form = etichetta(frame_ev_form, "DATI EVENTO", "h2", C["yel"])
lbl_titolo_form.pack(anchor="w", pady=(0, 2))
fr_colonne = tk.Frame(frame_ev_form, bg=C["card"])
fr_colonne.pack(fill=tk.BOTH)
col_a = tk.Frame(fr_colonne, bg=C["card"])
col_a.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, anchor="n", padx=(0, 28))
col_b = tk.Frame(fr_colonne, bg=C["card"])
col_b.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, anchor="n")
ev_campi = {}


def riga_form(parent, etichetta_testo, chiave, larghezza=30, nota="", diz=None):
    etichetta(parent, etichetta_testo, "label", C["mut"]).pack(anchor="w", pady=(6, 2))
    cont, e = campo_testo(parent, larghezza)
    cont.pack(anchor="w", fill=tk.X)
    if nota:
        etichetta(parent, nota, "small", C["mut"]).pack(anchor="w")
    (ev_campi if diz is None else diz)[chiave] = e


riga_form(col_a, "NOME", "nome", 28)
fr_dataora = tk.Frame(col_a, bg=C["card"])
fr_dataora.pack(fill=tk.X)
fr_d = tk.Frame(fr_dataora, bg=C["card"])
fr_d.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
fr_o = tk.Frame(fr_dataora, bg=C["card"])
fr_o.pack(side=tk.LEFT, fill=tk.X, expand=True)
riga_form(fr_d, "DATA (AAAA-MM-GG)", "data", 11)
riga_form(fr_o, "ORA", "ora", 11)
riga_form(col_a, "LUOGO", "luogo", 28)
etichetta(col_a, "INGRESSO", "label", C["mut"]).pack(anchor="w", pady=(6, 2))
NOMI_PAG = {"gratis": "Gratuito", "donazione": "Donazione libera", "quota": "Contributo"}
NOTE_PAG = {"gratis": "Nessun pagamento: niente donazioni né contributi nell'app.",
            "quota": "Si paga all'ingresso. Tieni gli scontrini delle spese.",
            "donazione": "Libera: chi vuole lascia la cifra indicata all'ingresso."}
cont_pag, ev_pag_combo = combo(col_a, 26, list(NOMI_PAG.values()))
cont_pag.pack(anchor="w", fill=tk.X)
lbl_nota_pag = etichetta(col_a, "", "small", C["mut"], justify=tk.LEFT, wraplength=320)
lbl_nota_pag.pack(anchor="w", pady=(3, 0))


class _SceltaPag:
    """La tendina mostra i nomi per esteso, ma all'app si manda gratis / donazione / quota."""

    def get(self):
        n = ev_pag_combo.get()
        return next((k for k, v in NOMI_PAG.items() if v == n), "donazione")

    def set(self, codice):
        ev_pag_combo.set(NOMI_PAG.get(codice, NOMI_PAG["donazione"]))
        mostra_prezzi()


ev_pag = _SceltaPag()
fr_prezzi = tk.Frame(col_a, bg=C["card"])
fr_prezzi.pack(fill=tk.X)
riquadri_prezzi = {}
for chiave, testo in (("prezzo", "INGRESSO (€)"), ("prezzoScarichi", "GARA (€)"), ("maxIscritti", "POSTI MAX")):
    f = tk.Frame(fr_prezzi, bg=C["card"])
    f.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
    riga_form(f, testo, chiave, 6)
    riquadri_prezzi[chiave] = f


def mostra_prezzi(event=None):
    """Evento gratuito: spariscono i campi dei soldi."""
    tipo = ev_pag.get()
    for k in ("prezzo", "prezzoScarichi", "maxIscritti"):
        riquadri_prezzi[k].pack_forget()
    lbl_nota_pag.config(text=NOTE_PAG.get(tipo, ""))
    if tipo != "gratis":
        riquadri_prezzi["prezzo"].pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        riquadri_prezzi["prezzoScarichi"].pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
    riquadri_prezzi["maxIscritti"].pack(side=tk.LEFT, fill=tk.X, expand=True)


ev_pag_combo.bind("<<ComboboxSelected>>", mostra_prezzi)
mostra_prezzi()

ev_aperte = tk.BooleanVar()
ev_conferma = tk.BooleanVar()
ev_archiviato = tk.BooleanVar()
etichetta(col_b, "ISCRIZIONI", "label", C["mut"]).pack(anchor="w", pady=(6, 4))
Interruttore(col_b, "Iscrizioni aperte", ev_aperte).pack(anchor="w", pady=2)
Interruttore(col_b, "Iscrizioni da confermare (le valuti in Selezioni)", ev_conferma).pack(anchor="w", pady=2)
Interruttore(col_b, "Archiviato (evento passato)", ev_archiviato).pack(anchor="w", pady=2)

etichetta(col_b, "CLASSIFICA GARA SULL'APP", "label", C["mut"]).pack(anchor="w", pady=(10, 2))
ev_classifica = tk.StringVar(value="off")
fr_cl = tk.Frame(col_b, bg=C["card"])
fr_cl.pack(anchor="w")
for val, txt in (("off", "Nascosta"), ("live", "LIVE"), ("fine", "Risultati")):
    ttk.Radiobutton(fr_cl, text=txt, value=val, variable=ev_classifica).pack(side=tk.LEFT, padx=(0, 12))
etichetta(col_b, "CONTEST AUTO PIÙ BELLA", "label", C["mut"]).pack(anchor="w", pady=(8, 2))
ev_contest = tk.StringVar(value="off")
fr_co = tk.Frame(col_b, bg=C["card"])
fr_co.pack(anchor="w")
for val, txt in (("off", "Spento"), ("voto", "Voto aperto"), ("fine", "Risultati")):
    ttk.Radiobutton(fr_co, text=txt, value=val, variable=ev_contest).pack(side=tk.LEFT, padx=(0, 12))

etichetta(col_b, "FUNZIONI DELL'EVENTO", "label", C["mut"]).pack(anchor="w", pady=(10, 4))
# stesse funzioni e stesse spiegazioni del sito
FUNZIONI = [("mappa", "Mappa e zone", "Piantina del parcheggio; lo staff assegna la zona a ogni auto"),
            ("partner", "Partner e sponsor", "Loghi e link nella home e nella pagina dell'evento"),
            ("classifica", "Classifica gara scarichi", "I dB della gara visibili al pubblico"),
            ("contest", "Contest auto più bella", "Il pubblico vota dall'app"),
            ("foto", "Foto dell'evento", "Album dei fotografi e galleria"),
            ("fotoUtenti", "Foto dai partecipanti", "Gli iscritti caricano le loro foto, tu le approvi"),
            ("feedback", "Feedback", "Voto da 1 a 5 e un commento dopo la serata")]
FX_NUOVO = {"zonaAuto": True, "mappa": False, "partner": False, "classifica": False, "contest": False, "foto": True,
            "fotoUtenti": False, "feedback": False}
ev_funz = {k: tk.BooleanVar() for k in list(FX_NUOVO)}
fr_zona_auto = None
for k, titolo, sotto in FUNZIONI:
    Interruttore(col_b, titolo, ev_funz[k], piccolo=True).pack(anchor="w", pady=1)
    if k == "mappa":
        fr_zona_auto = tk.Frame(col_b, bg=C["card"])
        fr_zona_auto.pack(anchor="w", padx=(28, 0))
        Interruttore(fr_zona_auto, "Assegna una zona a ogni auto", ev_funz["zonaAuto"], piccolo=True).pack(anchor="w", pady=1)

btn_salva_evento = Bottone(col_a, "Salva evento", C["yel"], lambda: salva_evento_form(), font=FONT["btn_big"],
                           altezza=50)
btn_salva_evento.pack(fill=tk.X, pady=(22, 0))   # sotto i dati, così le funzioni a destra hanno tutta l'altezza
evento_in_modifica = None

# ============================================================
#  SCHEDA SELEZIONI (solo amministratore)
# ============================================================
tab_selezioni = tk.Frame(notebook_main, bg=C["bg"])
sel_s = Scheda(tab_selezioni, raggio=20, pad=16, espandi=True)
sel_s.pack(fill=tk.BOTH, expand=True)
sel = sel_s.dentro
fr_sel_top = tk.Frame(sel, bg=C["card"])
fr_sel_top.pack(fill=tk.X)
sel_tab = tk.StringVar(value="att")
bottoni_sel = {}
for k, testo, col in (("att", "Da valutare", C["yel"]), ("ok", "Selezionati", C["ok"]), ("no", "Scartati", C["red"])):
    b = Bottone(fr_sel_top, testo, C["card2"], lambda k=k: (sel_tab.set(k), disegna_selezioni(True)), fg=C["mut"],
                font=FONT["pill"], altezza=38, raggio=19)
    b.pack(side=tk.LEFT, padx=(0, 6))
    b.colore_on = col
    bottoni_sel[k] = b
sel_cerca = tk.StringVar()
cont_sel_cerca, entry_sel_cerca = campo_testo(fr_sel_top, 26)
entry_sel_cerca.config(textvariable=sel_cerca)
cont_sel_cerca.pack(side=tk.RIGHT)
etichetta(fr_sel_top, "CERCA", "label", C["mut"]).pack(side=tk.RIGHT, padx=(0, 8))
fr_sel_info = tk.Frame(sel, bg=C["card"])
fr_sel_info.pack(fill=tk.X, pady=(10, 4))
lbl_sel_info = etichetta(fr_sel_info, "", "txt", C["mut"])
lbl_sel_info.pack(side=tk.LEFT)
btn_sel_drive = Bottone(fr_sel_info, "Card su Drive", C["card2"], lambda: sel_drive and webbrowser.open(sel_drive), fg=C["ink"],
                        altezza=32)
sel_barra = BarraDb(sel, altezza=8, sfondo_barra=C["asf"], massimo=100, colori=False)
sel_barra.colore_fisso = C["ok"]
sel_drive = ""


class AreaScorrevole(tk.Frame):
    """Contenitore con la barra di scorrimento (anche con la rotellina del mouse)."""

    def __init__(self, parent):
        bg = _sfondo(parent)
        super().__init__(parent, bg=bg)
        self.cv = tk.Canvas(self, bg=bg, highlightthickness=0)
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=self.sb.set)
        self.sb.pack(side=tk.RIGHT, fill=tk.Y, padx=(6, 0))
        self.cv.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.dentro = tk.Frame(self.cv, bg=bg)
        self._win = self.cv.create_window(0, 0, anchor="nw", window=self.dentro)
        self.dentro.bind("<Configure>", lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.cv.bind("<Configure>", lambda e: self.cv.itemconfig(self._win, width=e.width))
        self.cv.bind("<Enter>", lambda e: self.cv.bind_all("<MouseWheel>", self._rotella))
        self.cv.bind("<Leave>", lambda e: self.cv.unbind_all("<MouseWheel>"))

    def _rotella(self, e):
        if self.dentro.winfo_reqheight() > self.cv.winfo_height():
            self.cv.yview_scroll(int(-e.delta / 120) or (-1 if e.delta > 0 else 1), "units")


sel_area = AreaScorrevole(sel)
sel_area.pack(fill=tk.BOTH, expand=True, pady=(8, 0))


# ============================================================
#  AGGIORNAMENTO GRAFICA
# ============================================================
def reimposta_schede():
    """La chiave decide cosa si vede."""
    schede = {"admin": [(tab_gara, "Gara scarichi"), (tab_ingressi, "Ingressi"), (tab_eventi, "Eventi"), (tab_selezioni, "Selezioni")],
              "gara": [(tab_gara, "Gara scarichi")],
              "ingresso": [(tab_ingressi, "Ingressi")],
              "locale": [(tab_gara, "Gara scarichi"), (tab_ingressi, "Ingressi")]}.get(ruolo, [])
    attuali = list(notebook_main.tabs())
    volute = [str(t) for t, _ in schede]
    if attuali == volute:
        return
    for t in attuali:
        notebook_main.forget(t)
    for t, testo in schede:
        notebook_main.add(t, text=testo)
    for b in (btn_aggiungi_pilota, btn_modifica, btn_categoria, btn_numero, btn_togli_gara):
        b.pack_forget()
    if ruolo in ("admin", "locale"):
        btn_aggiungi_pilota.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
    for b in (btn_modifica, btn_categoria, btn_numero):
        b.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
    if ruolo in ("admin", "locale"):
        btn_togli_gara.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)


_ultima_spia = [None]


def aggiorna_spia_app():
    n = len(coda_op)
    if stato_rete == "locale":
        colore, testo = C["mut"], "SOLO PC"
    elif stato_rete == "chiave":
        colore, testo = C["red"], "CHIAVE NON VALIDA"
    elif stato_rete == "offline":
        colore, testo = C["red"], f"APP OFFLINE · {n} IN ATTESA" if n else "APP OFFLINE"
    elif n:
        colore, testo = C["yel"], f"INVIO… ({n})"
    else:
        etichetta_r = {"admin": "ADMIN", "gara": "GARA", "ingresso": "INGRESSI"}.get(ruolo, "")
        colore, testo = C["ok"], f"APP OK · {etichetta_r}"
    if _ultima_spia[0] == (colore, testo):
        return
    _ultima_spia[0] = (colore, testo)
    canvas_app.itemconfig(disegno_app, fill=colore)
    lbl_app.config(text=testo, fg=colore)


def aggiorna_combo_eventi():
    nomi = []
    for e in eventi_lista:
        n = e.get("nome", "?")
        if e.get("data"):
            n += f"  ({e['data']})"
        if e.get("archiviato"):
            n += "  [archiviato]"
        nomi.append(n)
    if not collegato():
        nomi = ["Gara sul PC (senza app)"]
        combo_evento.config(values=nomi, state="disabled")
        combo_evento.set(nomi[0])
        return
    combo_evento.config(values=nomi, state="readonly")
    ids = [e.get("id") for e in eventi_lista]
    if evento_corrente() in ids:
        combo_evento.current(ids.index(evento_corrente()))
    elif not nomi:
        combo_evento.set("")


def su_cambio_evento(event=None):
    i = combo_evento.current()
    if i < 0 or i >= len(eventi_lista):
        return
    nuovo = eventi_lista[i].get("id")
    if nuovo == evento_corrente():
        return
    if running:
        messagebox.showwarning("Lancio in corso", "Ferma prima la misurazione in corso.")
        aggiorna_combo_eventi()
        return
    cambia_evento(nuovo)


combo_evento.bind("<<ComboboxSelected>>", su_cambio_evento)


def cambia_evento(nuovo):
    global righe, cfg_evento, pilota_corrente, firma_righe
    salva_archivio()
    config["evento"] = nuovo
    salva_config()
    salvato = archivio["liste"].get(nuovo, {})
    righe = {r["id"]: r for r in salvato.get("rows", [])}
    cfg_evento = salvato.get("cfg", {})
    for op in ops_in_coda():
        if op.get("e") == nuovo:
            applica_op(righe, op)
    pilota_corrente = None
    firma_righe = ""
    lbl_pilota_attivo.config(text="Nessun pilota in piazzola")
    lbl_db_max.config(text="Max 0.0 dB", fg=C["yel"])
    aggiorna_tutto()
    sync.sveglia(lista=True)


def ricostruisci_albero(tree, elementi):
    """Ricostruisce una tabella senza perdere la persona selezionata; righe alterne."""
    sel = tree.selection()
    vista = tree.yview()[0]
    tree.delete(*tree.get_children())
    for i, (iid, valori, tag) in enumerate(elementi):
        tags = ("pari" if i % 2 else "dispari",) + ((tag,) if tag else ())
        tree.insert("", tk.END, iid=iid, values=valori, tags=tags)
    rimasti = [s for s in sel if tree.exists(s)]
    if rimasti:
        tree.selection_set(rimasti)
    tree.yview_moveto(vista)


def aggiorna_classifiche():
    for cat, tree in alberi_cat.items():
        if cat:
            lista = classifica_cat(cat)
        else:
            lista = [r for r in piloti_gara() if not alim_norm(r.get("alim"))]
            lista.sort(key=lambda r: nome_pilota(r).lower())
        el = []
        for r in lista:
            d = num_db(r.get("db"))
            auto = " · ".join(x for x in (str(r.get("auto", "")).strip(), str(r.get("targa", "")).strip()) if x)
            el.append((r["id"], (r.get("num", ""), nome_pilota(r), auto, fmt_db(d)), "vuoto" if d is None else ""))
        ricostruisci_albero(tree, el)
    for i, cat in enumerate(CATEGORIE + [""]):
        n = len(alberi_cat[cat].get_children())
        notebook_cat.tab(i, text=f"{NOME_CAT[cat]}  {n}")
    aggiorna_tendina_principale()
    aggiorna_record_assoluto_speaker()
    aggiorna_combo_piloti_prova()


def aggiorna_tendina_principale(event=None):
    nome = categoria_tendina_var.get()
    cat = next((c for c in CATEGORIE if NOME_CAT[c] == nome), CATEGORIE[0])
    el = []
    pos = 1
    for r in classifica_cat(cat):
        d = num_db(r.get("db"))
        if not d:
            continue
        el.append((r["id"], (f"{pos}°", nome_pilota(r), fmt_db(d)), ""))
        pos += 1
    ricostruisci_albero(tree_tendina_top3, el)


def aggiorna_record_assoluto_speaker():
    misurati = [r for r in piloti_gara() if num_db(r.get("db"))]
    if not misurati:
        lbl_rec_assoluto_info.config(text="Nessun lancio registrato" if piloti_gara() else "Nessun pilota in gara", fg=C["mut"])
        lbl_rec_assoluto_val.config(text="--.- dB")
        return
    top_r = max(misurati, key=lambda r: num_db(r.get("db")))
    cat = NOME_CAT.get(alim_norm(top_r.get("alim")), "")
    lbl_rec_assoluto_info.config(text=f"{nome_pilota(top_r)}\n{top_r.get('auto') or top_r.get('targa')} · {cat}", fg=C["ink"])
    lbl_rec_assoluto_val.config(text=fmt_db(num_db(top_r.get("db"))))


def etichetta_combo(r):
    num = f"N°{r['num']} · " if r.get("num") else ""
    auto = r.get("auto") or r.get("targa") or ""
    cat = alim_norm(r.get("alim")) or "senza categoria"
    return f"{num}{nome_pilota(r)} · {auto} ({cat})"


def aggiorna_combo_piloti_prova():
    global ids_combo_piloti
    scelto = ids_combo_piloti[combo_piloti_prova.current()] if 0 <= combo_piloti_prova.current() < len(ids_combo_piloti) else None
    lista = sorted(piloti_gara(), key=lambda r: (int(r["num"]) if str(r.get("num", "")).isdigit() else 9999, nome_pilota(r).lower()))
    ids_combo_piloti = [r["id"] for r in lista]
    combo_piloti_prova["values"] = [etichetta_combo(r) for r in lista]
    if scelto in ids_combo_piloti:
        combo_piloti_prova.current(ids_combo_piloti.index(scelto))
    elif lista:
        combo_piloti_prova.current(0)
    else:
        combo_piloti_prova.set("")


def aggiorna_ingressi(event=None):
    testo = cerca_var.get().strip().lower()
    tutte = sorted(righe.values(), key=lambda r: nome_pilota(r).lower())
    el = []
    for r in tutte:
        if testo and testo not in " ".join(str(r.get(k, "")) for k in ("nome", "cognome", "auto", "targa", "num")).lower():
            continue
        stato = str(r.get("stato", ""))
        if stato == "ATTESA":
            st = f"Attesa #{r.get('attesa') or ''}".strip()
        else:
            st = {"ANNULLATO": "Annullato", "DA_CONFERMARE": "Da confermare", "RIFIUTATO": "Rifiutato"}.get(stato, "Iscritto")
        valori = (nome_pilota(r), r.get("auto", ""), r.get("targa", ""),
                  f"✓ {r.get('ora', '')}".strip() if r.get("entrato") else "—",
                  TESTI_PAG.get(tipo_pagamento(), TESTI_PAG["donazione"])["si"] if r.get("pagato") else "—",
                  "✓ Sì" if r.get("scarichi") else "—", st)
        tag = "fuori" if stato in STATI_FUORI_GARA else ("dentro" if r.get("entrato") else "")
        el.append((r["id"], valori, tag))
    ricostruisci_albero(tree_ingressi, el)
    applica_tipo_pagamento()
    valide = [r for r in righe.values() if str(r.get("stato", "")) not in STATI_FUORI_GARA]
    conteggi["entrati"].config(text=f"{sum(1 for r in valide if r.get('entrato'))}/{len(valide)}")
    conteggi["senza"].config(text=str(sum(1 for r in valide if r.get("entrato") and not r.get("pagato"))))
    # incassato, come nell'app: quota d'ingresso + quota gara per chi fa gli scarichi
    e = cfg_evento or {}
    incasso = sum((num_db(e.get("prezzo")) or 0) + ((num_db(e.get("prezzoScarichi")) or 0) if r.get("scarichi") else 0)
                  for r in valide if r.get("pagato"))
    conteggi["donazioni"].config(text=("€ %.2f" % incasso).replace(".00", "").replace(".", ",") if collegato() else
                                 str(sum(1 for r in valide if r.get("pagato"))))
    conteggi["gara"].config(text=str(sum(1 for r in valide if r.get("scarichi"))))


cerca_var.trace_add("write", lambda *a: aggiorna_ingressi())


def aggiorna_eventi_tab():
    el = []
    for e in eventi_lista:
        st = "Archiviato" if e.get("archiviato") else ("Chiuse" if e.get("chiuse") else "Aperte")
        if e.get("id") == evento_corrente():
            st = "▶ " + st
        el.append((e["id"], (e.get("nome", ""), e.get("data", ""), e.get("iscritti", ""), st), "arch" if e.get("archiviato") else ""))
    ricostruisci_albero(tree_eventi, el)


def aggiorna_tutto():
    aggiorna_classifiche()
    aggiorna_ingressi()
    if ruolo == "admin":
        aggiorna_eventi_tab()
        disegna_selezioni()
    aggiorna_spia_app()
    salva_file_locali()


# ============================================================
#  FILE SUL PC (classifica, backup, testo per i social)
# ============================================================
def salva_file_locali():
    try:
        w = []
        for cat in CATEGORIE + [""]:
            for r in (classifica_cat(cat) if cat else [p for p in piloti_gara() if not alim_norm(p.get("alim"))]):
                d = num_db(r.get("db"))
                w.append([nome_pilota(r), r.get("targa") or r.get("auto", ""), NOME_CAT[cat], "" if d is None else f"{d:.1f}"])
        buf = io.StringIO()
        cw = csv.writer(buf)
        cw.writerow(["Nome Pilota", "Targa/Modello", "Categoria", "Massimo dB"])
        cw.writerows(w)
        scrivi_sicuro(file_classifica, buf.getvalue())

        b = ["=== CLASSIFICA LIVE RADUNO ===", ""]
        s = ["🏆 CLASSIFICA FINALE GARA SCARICHI 🏆", "========================================", ""]
        for cat in CATEGORIE:
            b.append(f"--- CATEGORIA: {NOME_CAT[cat].upper()} ---")
            s.append(f"🔊 CATEGORIA {NOME_CAT[cat].upper()} 🔊")
            pos = 1
            for r in classifica_cat(cat):
                d = num_db(r.get("db"))
                if not d:
                    continue
                b.append(f"  {pos}. {nome_pilota(r)} --> {d:.1f} dB")
                medaglia = {1: "🥇", 2: "🥈", 3: "🥉"}.get(pos, "  ▪️ ")
                s.append(f"{medaglia} {pos}° {nome_pilota(r)} - {d:.1f} dB")
                pos += 1
            b.append("-" * 40)
            s += ["", "-" * 30, ""]
        scrivi_sicuro(file_backup, "\n".join(b) + "\n")
        scrivi_sicuro(file_social, "\n".join(s) + "\n")
    except Exception as e:
        print("Errore nel salvataggio dei file:", e)


# ============================================================
#  GARA: LANCI
# ============================================================
def id_selezionato_combo():
    i = combo_piloti_prova.current()
    return ids_combo_piloti[i] if 0 <= i < len(ids_combo_piloti) else None


def gestione_prova():
    global running, pilota_corrente, max_db_sessione
    if not running:
        id_ = id_selezionato_combo()
        if not id_ or id_ not in righe:
            messagebox.showwarning("Nessun pilota", "Scegli prima il pilota dalla tendina.")
            return
        attiva_vista_pubblica(live=True)
        pilota_corrente = id_
        max_db_sessione = 0.0
        r = righe[id_]
        lbl_pilota_attivo.config(text=f"{nome_pilota(r)} · {r.get('auto') or r.get('targa')}", fg=C["ok"])
        lbl_db_max.config(text="Max 0.0 dB", fg=C["yel"])
        lbl_db_live.config(text="0.0")
        pbar_operatore.imposta(0)
        while not seriale_queue.empty():
            seriale_queue.get_nowait()
        if ser and ser.is_open:
            try:
                ser.reset_input_buffer()
            except Exception:
                pass
        else:
            messagebox.showwarning("Fonometro", "Il fonometro non è collegato: la misurazione parte, ma non arriveranno valori.\n"
                                                "Collegalo da Impostazioni.")
        running = True
        combo_piloti_prova.config(state="disabled")
        btn_start_prova.imposta(testo="STOP E SALVA LANCIO", colore=C["red"])
        aggiorna_grafica_lancio_corrente(0.0)
    else:
        running = False
        combo_piloti_prova.config(state="readonly")
        btn_start_prova.imposta(testo="START MISURAZIONE", colore=C["ok"])
        lbl_db_live.config(text="--.-")
        tabellone_attesa()
        r = righe.get(pilota_corrente)
        if r is not None:
            attuale = num_db(r.get("db")) or 0.0
            if max_db_sessione > attuale:
                imposta(pilota_corrente, "db", f"{max_db_sessione:.1f}")
                avviso = ""
                if not alim_norm(r.get("alim")):
                    avviso = "\n\nIl pilota è SENZA CATEGORIA: non entra nel podio.\nAssegnala con il bottone Categoria."
                messagebox.showinfo("Nuovo record!", f"Record di {nome_pilota(r)}: {max_db_sessione:.1f} dB{avviso}")
        lbl_pilota_attivo.config(text="Nessun pilota in piazzola", fg=C["ink"])


def aggiorna_grafica_lancio_corrente(valore_db):
    lbl_db_max.config(text=f"Max {valore_db:.1f} dB", fg=C["red"] if valore_db >= SOGLIA_ARANCIO else C["yel"])
    if not tabellone_aperto() or podio_attivo or not pilota_corrente or pilota_corrente not in righe:
        return
    lbl_pubblico_pilota.config(text=nome_pilota(righe[pilota_corrente]).upper())
    lbl_pubblico_db.config(text=f"{valore_db:.1f}")
    pbar_pubblico.imposta(valore_db)
    if valore_db >= SOGLIA_ROSSO:
        sf, fp, fd = C["red"], "#ffffff", "#ffffff"
    elif valore_db >= SOGLIA_ARANCIO:
        sf, fp, fd = C["exh"], "#ffffff", "#ffffff"
    else:
        sf, fp, fd = C["asf"], C["ok"], C["yel"]
    colora_tabellone(sf, fp, fd)


def annulla_lancio_corrente():
    global max_db_sessione
    if not pilota_corrente or pilota_corrente not in righe:
        messagebox.showwarning("Nessun lancio", "Non c'è nessun pilota in piazzola da annullare.")
        return
    r = righe[pilota_corrente]
    if running:
        if not messagebox.askyesno("Annulla lancio", f"Azzero il lancio in corso di {nome_pilota(r)}?"):
            return
    else:
        if not messagebox.askyesno("Annulla lancio", f"Cancello il record di {nome_pilota(r)} ({fmt_db(num_db(r.get('db')))})?\n"
                                                     "Il pilota potrà ripetere la prova."):
            return
        imposta(pilota_corrente, "db", "")
    max_db_sessione = 0.0
    lbl_db_live.config(text="0.0" if running else "--.-")
    pbar_operatore.imposta(0)
    aggiorna_grafica_lancio_corrente(0.0)
    messagebox.showinfo("Lancio annullato", "Il pilota può ripetere la prova.")


def id_selezionato_classifica():
    tree = alberi_cat[(CATEGORIE + [""])[notebook_cat.index(notebook_cat.select())]]
    sel = tree.selection()
    if not sel or sel[0] not in righe:
        messagebox.showwarning("Seleziona un pilota", "Clicca su un pilota nella classifica a destra.")
        return None
    return sel[0]


def modifica_db_manuale():
    id_ = id_selezionato_classifica()
    if not id_:
        return
    r = righe[id_]
    attuale = num_db(r.get("db"))
    v = chiedi_testo("Correzione manuale", f"Record in dB per {nome_pilota(r)}.\nLascia vuoto o 0 per cancellarlo.",
                     "" if attuale is None else f"{attuale:.1f}", solo_numero=True)
    if v is None:
        return
    n = num_db(v) or 0.0
    if n > 180:
        messagebox.showwarning("Valore troppo alto", "Il massimo è 180 dB.")
        return
    imposta(id_, "db", "" if n <= 0 else f"{n:.1f}")


def cambia_categoria():
    id_ = id_selezionato_classifica()
    if not id_:
        return
    r = righe[id_]
    win = nuova_finestra("Categoria")
    sch = Scheda(win, pad=20)
    sch.pack(padx=14, pady=14)
    etichetta(sch.dentro, "Categoria", "h2").pack(anchor="w")
    etichetta(sch.dentro, nome_pilota(r), "txt", C["mut"]).pack(anchor="w", pady=(0, 12))
    for cat in CATEGORIE:
        on = alim_norm(r.get("alim")) == cat
        Bottone(sch.dentro, NOME_CAT[cat], C["exh"] if on else C["card2"], lambda c=cat: (imposta(id_, "alim", c), win.destroy()),
                fg=None if on else C["ink"], font=FONT["btn_big"], altezza=48, larghezza=260).pack(fill=tk.X, pady=4)
    centra(win)
    win.grab_set()


def cambia_numero_gara():
    id_ = id_selezionato_classifica()
    if not id_:
        return
    r = righe[id_]
    n = chiedi_testo("Numero di gara", f"Numero di gara per {nome_pilota(r)}:", r.get("num", ""))
    if n is not None:
        imposta(id_, "num", n.strip()[:10])


def togli_dalla_gara():
    id_ = id_selezionato_classifica()
    if not id_:
        return
    r = righe[id_]
    if messagebox.askyesno("Togli dalla gara", f"Togliere {nome_pilota(r)} dalla gara scarichi?\n"
                                               "Resta iscritto al raduno; il suo record non conta più."):
        imposta(id_, "scarichi", "0")


# ============================================================
#  INGRESSI
# ============================================================
def toggle_ingresso(campo, id_=None):
    if id_ is None:
        sel = tree_ingressi.selection()
        if not sel or sel[0] not in righe:
            messagebox.showwarning("Seleziona una persona", "Clicca prima su una persona della lista.")
            return
        id_ = sel[0]
    r = righe[id_]
    if campo == "pagato" and tipo_pagamento() == "gratis":
        return
    if campo == "scarichi" and r.get("scarichi") and num_db(r.get("db")):
        if not messagebox.askyesno("Gara scarichi", f"{nome_pilota(r)} ha già un record di {fmt_db(num_db(r.get('db')))}.\n"
                                                    "Lo tolgo lo stesso dalla gara?"):
            return
    imposta(id_, campo, "0" if r.get(campo) else "1")


def doppio_clic_ingressi(event):
    iid = tree_ingressi.identify_row(event.y)
    if iid and iid in righe:
        toggle_ingresso("entrato", iid)


tree_ingressi.bind("<Double-1>", doppio_clic_ingressi)


def apri_finestra_registrazione(per_gara):
    if collegato() and ruolo == "gara":
        messagebox.showwarning("Permesso", "Con la chiave GARA non si possono iscrivere persone.")
        return
    win = nuova_finestra("Registrazione")
    sch = Scheda(win, pad=20)
    sch.pack(padx=14, pady=14)
    box = sch.dentro
    etichetta(box, "Nuovo pilota in gara" if per_gara else "Iscrizione al cancello", "h1", C["yel"]).pack(anchor="w")
    campi = {}
    for chiave, testo in (("nome", "NOME"), ("cognome", "COGNOME"), ("auto", "AUTO / MODELLO"), ("targa", "TARGA"),
                          ("num", "N° GARA (FACOLTATIVO)")):
        riga_form(box, testo, chiave, 32, diz=campi)
    gara_var = tk.BooleanVar(value=per_gara)
    entrato_var = tk.BooleanVar(value=True)
    if not per_gara:
        ttk.Checkbutton(box, text="Partecipa alla gara scarichi", variable=gara_var).pack(anchor="w", pady=(12, 2))
    ttk.Checkbutton(box, text="Già entrato", variable=entrato_var).pack(anchor="w", pady=(2 if not per_gara else 12, 0))
    etichetta(box, "CATEGORIA GARA", "label", C["mut"]).pack(anchor="w", pady=(10, 3))
    cont_cat, combo_cat = combo(box, 30, [NOME_CAT[c] for c in CATEGORIE])
    combo_cat.current(0)
    cont_cat.pack(fill=tk.X)
    campi["nome"].focus_set()

    def registra(ev=None):
        dati = {k: e.get().strip() for k, e in campi.items()}
        dati["targa"] = dati["targa"].upper()
        if not dati["nome"] or not (dati["targa"] or dati["auto"]):
            messagebox.showwarning("Campi mancanti", "Inserisci almeno il nome e l'auto o la targa.", parent=win)
            return
        if dati["targa"]:
            doppio = next((r for r in righe.values() if r.get("targa") == dati["targa"] and str(r.get("stato", "")) not in STATI_FUORI_GARA), None)
            if doppio and not messagebox.askyesno("Targa già presente", f"La targa {dati['targa']} è già iscritta ({nome_pilota(doppio)}).\n"
                                                                         "Aggiungo comunque una nuova persona?", parent=win):
                return
        extra = []
        if gara_var.get():
            extra.append(("scarichi", "1"))
            extra.append(("alim", CATEGORIE[combo_cat.current()]))
        if entrato_var.get():
            extra.append(("entrato", "1"))
        aggiungi_persona({k: v for k, v in dati.items() if v}, extra)
        win.destroy()

    Bottone(box, "Aggiungi", C["ok"], registra, font=FONT["btn_big"], altezza=50).pack(fill=tk.X, pady=(18, 0))
    win.bind("<Return>", registra)
    centra(win)
    win.grab_set()


# ============================================================
#  EVENTI (amministratore)
# ============================================================
def evento_da_id(id_):
    return next((e for e in eventi_lista if e.get("id") == id_), None)


def compila_form_evento(e):
    global evento_in_modifica
    evento_in_modifica = e.get("id") if e else None
    lbl_titolo_form.config(text="DATI EVENTO" if e else "NUOVO EVENTO")
    e = e or {}
    for k, w in ev_campi.items():
        w.delete(0, tk.END)
        v = e.get(k, "")
        w.insert(0, "" if v in (None, 0) and k != "nome" else str(v))
    ev_pag.set(e.get("pag", "donazione"))
    ev_aperte.set(not e.get("chiuse", False))
    ev_archiviato.set(bool(e.get("archiviato", False)))
    ev_classifica.set(e.get("classifica", "off"))
    ev_conferma.set(bool(e.get("conferma", False)))
    ev_contest.set(e.get("contest") or ("voto" if e.get("votoAttivo") else "off"))
    fz = e.get("funz") if e.get("id") else None
    for k, var in ev_funz.items():
        var.set(bool((fz or FX_NUOVO).get(k, FX_NUOVO.get(k))) if k != "zonaAuto" else (fz or {}).get("zonaAuto") is not False)


def su_seleziona_evento_tab(event=None):
    sel = tree_eventi.selection()
    if sel:
        compila_form_evento(evento_da_id(sel[0]))


tree_eventi.bind("<<TreeviewSelect>>", su_seleziona_evento_tab)


def nuovo_evento():
    tree_eventi.selection_remove(tree_eventi.selection())
    compila_form_evento(None)
    ev_campi["nome"].focus_set()


def usa_evento_selezionato():
    sel = tree_eventi.selection()
    if not sel:
        messagebox.showwarning("Eventi", "Seleziona un evento dalla lista.")
        return
    if running:
        messagebox.showwarning("Lancio in corso", "Ferma prima la misurazione in corso.")
        return
    cambia_evento(sel[0])
    aggiorna_combo_eventi()


def salva_evento_form():
    if stato_rete != "online":
        messagebox.showwarning("Eventi", "Per modificare gli eventi serve la connessione all'app.")
        return
    p = {"a": "evento", "id": evento_in_modifica or ""}
    for k, w in ev_campi.items():
        p[k] = w.get().strip()
    if not evento_in_modifica and not p["nome"]:
        messagebox.showwarning("Eventi", "Scrivi il nome dell'evento.")
        return
    if p["data"] and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", p["data"]):
        messagebox.showwarning("Eventi", "La data va scritta come AAAA-MM-GG, per esempio 2026-12-20.")
        return
    for k in ("prezzo", "prezzoScarichi", "maxIscritti"):
        p[k] = str(num_db(p[k]) or 0)
    p["pag"] = ev_pag.get() or "donazione"
    p["chiuse"] = "0" if ev_aperte.get() else "1"
    p["archiviato"] = "1" if ev_archiviato.get() else "0"
    p["classifica"] = ev_classifica.get()
    p["contest"] = ev_contest.get()
    p["conferma"] = "1" if ev_conferma.get() else "0"
    p["funz"] = json.dumps({k: bool(v.get()) for k, v in ev_funz.items()})
    conn = dict(config["conn"])
    btn_salva_evento.imposta(testo="Salvo…", attivo=False)

    def finito(j, errore):
        global eventi_lista
        btn_salva_evento.imposta(testo="Salva evento", attivo=True)
        if errore:
            messagebox.showerror("Eventi", f"Evento non salvato: {errore}")
            return
        eventi_lista = j.get("eventi", eventi_lista)
        aggiorna_combo_eventi()
        aggiorna_eventi_tab()
        if j.get("id") and tree_eventi.exists(j["id"]):
            tree_eventi.selection_set(j["id"])
        sync.sveglia(lista=True)
        messagebox.showinfo("Eventi", "Evento salvato.")

    esegui_in_background(lambda: chiama_server(conn, p), finito)


# ============================================================
#  ZONE, SCHEDA PERSONA E LETTORE QR (come sul sito)
# ============================================================
def scegli_zona(id_=None, parent=None, dopo=None):
    """Sceglie la zona del parcheggio per un iscritto (compare sul pass)."""
    if id_ is None:
        sel_ = tree_ingressi.selection()
        if not sel_ or sel_[0] not in righe:
            messagebox.showwarning("Seleziona una persona", "Clicca prima su una persona della lista.")
            return
        id_ = sel_[0]
    r = righe[id_]
    zone = zone_evento()
    if not zone:
        messagebox.showwarning("Zone", "Per questo evento non ci sono zone: si scrivono nell'app, in Mappa e zone.")
        return
    win = nuova_finestra("Zona", parent)
    sch = Scheda(win, pad=20)
    sch.pack(padx=14, pady=14)
    etichetta(sch.dentro, "Zona del parcheggio", "h2").pack(anchor="w")
    etichetta(sch.dentro, f"{nome_pilota(r)} · {r.get('auto') or r.get('targa')}", "txt", C["mut"]).pack(anchor="w", pady=(0, 10))
    griglia = tk.Frame(sch.dentro, bg=C["card"])
    griglia.pack(fill=tk.X)
    attuale = zona_corta(r.get("zona"))

    def metti(z):
        imposta(id_, "zona", z)
        win.destroy()
        if dopo:
            dopo()

    for i, z in enumerate(zone):
        on = z == attuale
        Bottone(griglia, z, C["vio"] if on else C["card2"], lambda z=z: metti(z), fg=None if on else C["ink"], larghezza=120,
                altezza=44).grid(row=i // 4, column=i % 4, padx=3, pady=3, sticky="ew")
    Bottone(sch.dentro, "Nessuna zona", C["line"], lambda: metti(""), fg=C["mut"]).pack(fill=tk.X, pady=(10, 0))
    centra(win, parent or root)
    win.grab_set()


def scheda_persona(id_):
    """La scheda della persona, come quando la tocchi nella lista dell'app."""
    if id_ not in righe:
        return
    win = nuova_finestra("Iscritto")
    sch = Scheda(win, pad=22)
    sch.pack(padx=14, pady=14)
    d = sch.dentro

    def disegna():
        for w in d.winfo_children():
            w.destroy()
        r = righe.get(id_)
        if r is None:
            win.destroy()
            return
        etichetta(d, nome_pilota(r), "h1").pack(anchor="w")
        info = " · ".join(x for x in (r.get("auto", ""), r.get("targa", ""), ("@" + r["insta"].lstrip("@")) if r.get("insta") else "") if x)
        etichetta(d, info, "txt", C["mut"]).pack(anchor="w")
        stato = str(r.get("stato", ""))
        avviso = {"DA_CONFERMARE": "⏳ Iscrizione da confermare (vedi Selezioni)", "RIFIUTATO": "❌ Iscrizione scartata",
                  "ANNULLATO": "Iscrizione annullata", "ATTESA": f"In lista d'attesa (#{r.get('attesa') or ''})"}.get(stato)
        if avviso:
            etichetta(d, avviso, "bold", C["exh"]).pack(anchor="w", pady=(6, 0))
        if "stesso telefono" in str(r.get("note", "")):
            etichetta(d, "⚠ Stesso telefono di un'altra iscrizione", "bold", C["yel"]).pack(anchor="w", pady=(4, 0))
        fb = tk.Frame(d, bg=C["card"])
        fb.pack(fill=tk.X, pady=(16, 0))
        dentro = bool(r.get("entrato"))
        Bottone(fb, f"Dentro ✓ {r.get('ora', '')}".strip() if dentro else "Check-in", C["ok"] if dentro else C["card2"],
                lambda: (imposta(id_, "entrato", "0" if dentro else "1"), disegna()), fg=None if dentro else C["ink"],
                font=FONT["btn_big"], altezza=54, larghezza=200).pack(side=tk.LEFT, padx=(0, 8))
        tipo = tipo_pagamento()
        if tipo != "gratis" and ruolo in ("admin", "ingresso", "locale"):
            t = TESTI_PAG[tipo]
            pg = bool(r.get("pagato"))
            Bottone(fb, f"{t['nome']} ✓" if pg else t["nome"], C["pic"] if pg else C["card2"],
                    lambda: (imposta(id_, "pagato", "0" if pg else "1"), disegna()), fg=None if pg else C["ink"],
                    font=FONT["btn_big"], altezza=54, larghezza=200).pack(side=tk.LEFT, padx=(0, 8))
        sc = bool(r.get("scarichi"))
        Bottone(fb, "Gara ✓" if sc else "Gara scarichi", C["exh"] if sc else C["card2"],
                lambda: (toggle_ingresso("scarichi", id_), disegna()), fg=None if sc else C["ink"],
                font=FONT["btn_big"], altezza=54, larghezza=200).pack(side=tk.LEFT)
        if zona_attiva():
            fz = tk.Frame(d, bg=C["card"])
            fz.pack(fill=tk.X, pady=(14, 0))
            etichetta(fz, "ZONA", "label", C["mut"]).pack(anchor="w")
            fzb = tk.Frame(fz, bg=C["card"])
            fzb.pack(anchor="w", pady=(4, 0))
            attuale = zona_corta(r.get("zona"))
            for i, z in enumerate(zone_evento()):
                on = z == attuale
                Bottone(fzb, z, C["vio"] if on else C["card2"], lambda z=z, on=on: (imposta(id_, "zona", "" if on else z), disegna()),
                        fg=None if on else C["ink"], altezza=38).grid(row=i // 6, column=i % 6, padx=2, pady=2, sticky="ew")
        Bottone(d, "Chiudi", C["line"], win.destroy, fg=C["ink"]).pack(anchor="e", pady=(18, 0))

    disegna()
    win.bind("<Escape>", lambda e: win.destroy())
    centra(win)
    win.focus_force()


def apri_pass(testo):
    """Pass letto col lettore QR: RUR|evento|id (accetta anche separatori diversi, dipende dalla tastiera del lettore)."""
    m = re.search(r"RUR\W(\w+)\W(\w+)", str(testo))
    if not m:
        messagebox.showwarning("QR", "Questo non è un pass Revved Up Rebels.")
        return
    ev, id_ = m.group(1), m.group(2)
    if collegato() and evento_corrente() and ev != evento_corrente():
        e2 = evento_da_id(ev)
        messagebox.showwarning("Pass di un altro evento", "Questo pass è per " + (e2.get("nome") if e2 else "un altro evento") + ".")
        return
    if id_ not in righe:
        messagebox.showwarning("Pass non trovato", "Pass non trovato: aspetta l'aggiornamento della lista e riprova.")
        sync.sveglia(lista=True)
        return
    r = righe[id_]
    if ruolo == "gara":
        # chiave GARA: il pass porta il pilota in piazzola
        if id_ in ids_combo_piloti and not running:
            combo_piloti_prova.current(ids_combo_piloti.index(id_))
            lbl_pilota_attivo.config(text=f"Pronto: {nome_pilota(r)}", fg=C["yel"])
        else:
            messagebox.showwarning("Gara", f"{nome_pilota(r)} non è iscritto alla gara scarichi.")
        return
    if tab_ingressi.winfo_ismapped() is False and str(tab_ingressi) in notebook_main.tabs():
        notebook_main.select(tab_ingressi)
    cerca_var.set("")
    if tree_ingressi.exists(id_):
        tree_ingressi.selection_set(id_)
        tree_ingressi.see(id_)
    scheda_persona(id_)


_buffer_qr = {"testo": "", "t": 0.0}


def tasto_globale(e):
    """Il lettore QR USB scrive come una tastiera velocissima e poi preme Invio."""
    ora = time.time()
    if e.keysym in ("Return", "KP_Enter"):
        t = _buffer_qr["testo"]
        _buffer_qr["testo"] = ""
        i = t.find("RUR")
        if i >= 0 and len(t) - i > 8:
            w = root.focus_get()
            if isinstance(w, tk.Entry):
                v = w.get()
                j = v.find("RUR")
                if j >= 0:
                    w.delete(j, tk.END)
            root.after(10, lambda: apri_pass(t[i:]))
            return "break"
        return None
    if e.char and e.char.isprintable():
        if ora - _buffer_qr["t"] > 0.25:
            _buffer_qr["testo"] = ""
        _buffer_qr["testo"] += e.char
        _buffer_qr["t"] = ora
    return None


def invio_ricerca(e=None):
    """Invio nella ricerca: se resta una sola persona apre la sua scheda (come nell'app)."""
    testo = cerca_var.get().strip()
    if not testo or "RUR" in testo:
        return
    q = testo.lower().replace(" ", "")
    trovati = [r for r in righe.values()
               if q in " ".join(str(r.get(k, "")) for k in ("nome", "cognome", "insta", "auto", "targa")).lower().replace(" ", "")]
    if len(trovati) == 1:
        scheda_persona(trovati[0]["id"])


entry_cerca.bind("<Return>", invio_ricerca)


# ============================================================
#  PASS VIA EMAIL E RISULTATI CONTEST (amministratore)
# ============================================================
def manda_pass():
    if stato_rete != "online":
        messagebox.showwarning("Pass via email", "Per mandare i pass serve la connessione all'app.")
        return
    conn, ev = dict(config["conn"]), evento_corrente()
    nome_ev = (evento_da_id(ev) or cfg_evento or {}).get("nome") or "questo evento"
    btn_manda_pass.imposta(testo="Controllo gli iscritti…", attivo=False)

    def controllato(j, errore):
        btn_manda_pass.imposta(testo="Manda i pass via email", attivo=True)
        if errore:
            messagebox.showerror("Pass via email", f"Non riuscito: {errore}")
            return
        det = " · ".join(x for x in (f"{j.get('giaInviati')} l'hanno già ricevuto" if j.get("giaInviati") else "",
                                     f"{j.get('senzaEmail')} senza email valida (da mandare a mano)" if j.get("senzaEmail") else "",
                                     f"{j.get('esclusi')} esclusi (annullati, in attesa o da confermare)" if j.get("esclusi") else "") if x)
        n = j.get("daInviare", 0)
        if not n:
            messagebox.showinfo("Nessun pass da inviare", det or "Non ci sono iscritti con email a cui mandarlo.")
            return
        quota = max(0, (j.get("quota") or 0) - 5)
        testo = f'Ognuno riceve da noreply la mail con il suo QR per "{nome_ev}".' + (f" {det}." if det else "")
        if n > quota:
            testo += f" Oggi Gmail ne permette ancora {quota}: gli altri li mandi domani premendo di nuovo."
        if not messagebox.askyesno(f"Mandare {n} pass via email?", testo):
            return
        btn_manda_pass.imposta(testo="Invio pass in corso…", attivo=False)

        def finito(k, err2):
            btn_manda_pass.imposta(testo="Manda i pass via email", attivo=True)
            if err2:
                messagebox.showerror("Pass via email", f"Invio non riuscito: {err2}")
                return
            inviati = k.get("inviati", 0)
            titolo = f"✓ {inviati} {'pass inviato' if inviati == 1 else 'pass inviati'}"
            if k.get("restano"):
                msg = (f"Ne restano {k['restano']}: premi di nuovo \"Manda i pass via email\" per mandare gli altri." if k.get("tempo")
                       else f"Ne restano {k['restano']}: premi di nuovo domani (limite giornaliero di Gmail).")
            else:
                msg = "Fatto: tutti i pass sono partiti."
            if k.get("errori"):
                msg += f" {k['errori']} non sono partiti per un errore."
            messagebox.showinfo(titolo, msg)
            sync.sveglia(lista=True)

        # lo script manda una mail ogni 2 secondi per massimo 4 minuti e mezzo: si aspetta senza bloccare il programma
        esegui_in_background(lambda: chiama_server(conn, {"a": "mandaPass", "e": ev, "invia": "1"}, timeout=330), finito)

    esegui_in_background(lambda: chiama_server(conn, {"a": "mandaPass", "e": ev}, timeout=60), controllato)


def risultati_contest():
    if stato_rete != "online":
        messagebox.showwarning("Contest", "Per i risultati serve la connessione all'app.")
        return
    conn, ev = dict(config["conn"]), evento_corrente()
    nome_ev = (evento_da_id(ev) or cfg_evento or {}).get("nome") or ""

    def finito(j, errore):
        if errore:
            messagebox.showerror("Contest", "Solo chi ha il link da amministratore vede i risultati."
                                 if str(errore) == "permesso" else f"Non riuscito: {errore}")
            return
        lista = j.get("risultati") or []
        win = nuova_finestra("Risultati contest")
        sch = Scheda(win, pad=20)
        sch.pack(padx=14, pady=14)
        d = sch.dentro
        etichetta(d, "Risultati contest", "h1", C["yel"]).pack(anchor="w")
        etichetta(d, ("Voto aperto" if j.get("attivo") else "Voto non attivo per questo evento") + f" · {j.get('totale', 0)} voti",
                  "txt", C["mut"]).pack(anchor="w", pady=(0, 10))
        if not lista:
            etichetta(d, "Ancora nessun voto.", "txt", C["mut"]).pack(anchor="w", pady=10)
        for i, x in enumerate(lista[:15]):
            riga = Scheda(d, colore=C["card2"], raggio=12, pad=10)
            riga.pack(fill=tk.X, pady=3)
            rr = riga.dentro
            pos = tk.Label(rr, text=f"{i + 1}°", bg=C["card2"], fg=[C["yel"], "#c9c4be", "#cd7f32"][i] if i < 3 else C["mut"],
                           font=FONT["num_s"], width=3)
            pos.pack(side=tk.LEFT)
            t = tk.Frame(rr, bg=C["card2"])
            t.pack(side=tk.LEFT, fill=tk.X, expand=True)
            tk.Label(t, text=x.get("nome") or x.get("chi", ""), bg=C["card2"], fg=C["ink"], font=FONT["bold"], anchor="w").pack(anchor="w")
            tk.Label(t, text=f"{x.get('auto', '')} · {x.get('chi', '')}", bg=C["card2"], fg=C["mut"], font=FONT["small"], anchor="w").pack(anchor="w")
            tk.Label(rr, text=str(x.get("voti", 0)), bg=C["card2"], fg=C["exh"], font=FONT["num_s"]).pack(side=tk.RIGHT, padx=8)
        testo = "RISULTATI CONTEST – " + nome_ev + "\n" + "\n".join(
            f"{i + 1}° {x.get('nome') or x.get('chi', '')} – {x.get('auto', '')} – {x.get('voti', 0)} voti" for i, x in enumerate(lista))

        def copia():
            root.clipboard_clear()
            root.clipboard_append(testo)
            btn_c.imposta(testo="Copiati ✓")

        fb = tk.Frame(d, bg=C["card"])
        fb.pack(fill=tk.X, pady=(14, 0))
        Bottone(fb, "Chiudi", C["line"], win.destroy, fg=C["ink"]).pack(side=tk.RIGHT)
        btn_c = Bottone(fb, "Copia risultati", C["yel"], copia)
        btn_c.pack(side=tk.RIGHT, padx=(0, 8))
        centra(win)

    esegui_in_background(lambda: chiama_server(conn, {"a": "voti", "e": ev}), finito)


# ============================================================
#  SELEZIONI (amministratore): conferma o scarta gli iscritti da confermare
# ============================================================
_foto_cache = {}       # id persona -> foto scaricata (byte) o None se non c'è
_foto_img = {}         # (id, larghezza, altezza) -> immagine pronta per lo schermo
_foto_in_corso = set()
_firma_sel = [None]
DIM_FOTO = (276, 166)


def drive_id(u):
    m = re.search(r"(?:id=|/d/)([\w-]{20,})", str(u or ""))
    return m.group(1) if m else ""


def scarica_foto_auto(id_, url):
    """In background: prova le due anteprime di Drive come fa il sito."""
    did = drive_id(url)
    dati = None
    for u in ([f"https://drive.google.com/thumbnail?id={did}&sz=w600", f"https://lh3.googleusercontent.com/d/{did}=w600"] if did else []):
        try:
            r = requests.get(u, timeout=15)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
                dati = r.content
                break
        except Exception:
            pass
    ui_queue.put(("foto_sel", id_, dati))


def immagine_copertina(dati, dim, raggio=12):
    """Ritaglia la foto a riempire il riquadro, con gli angoli in alto arrotondati."""
    w, h = dim
    im = Image.open(io.BytesIO(dati)).convert("RGB")
    k = max(w / im.width, h / im.height)
    im = im.resize((max(w, int(im.width * k)), max(h, int(im.height * k))), Image.Resampling.LANCZOS)
    x, y = (im.width - w) // 2, (im.height - h) // 2
    im = im.crop((x, y, x + w, y + h)).convert("RGBA")
    s = 3
    mask = Image.new("L", (w * s, h * s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w * s - 1, h * s - 1], radius=raggio * s, fill=255)
    im.putalpha(mask.resize((w, h), Image.Resampling.LANCZOS))
    return im


def gruppi_selezioni():
    tutte = list(righe.values())
    return {"att": [r for r in tutte if str(r.get("stato", "")) == "DA_CONFERMARE"],
            "ok": [r for r in tutte if not str(r.get("stato", ""))],
            "no": [r for r in tutte if str(r.get("stato", "")) == "RIFIUTATO"]}


def disegna_selezioni(forza=False):
    if ruolo != "admin":
        return
    g = gruppi_selezioni()
    for k, b in bottoni_sel.items():
        on = sel_tab.get() == k
        nomi = {"att": "Da valutare", "ok": "Selezionati", "no": "Scartati"}
        b.imposta(testo=f"{nomi[k]}  {len(g[k])}", colore=b.colore_on if on else C["card2"],
                  fg=testo_su(b.colore_on) if on else C["mut"])
        b.config(width=tkfont.Font(root=root, font=b.font).measure(b.testo) + 34)
    e = cfg_evento or {}
    massimo = int(num_db(e.get("maxIscritti")) or 0)
    n_ok = len(g["ok"])
    info = (e.get("nome") or "") + (f" · {n_ok} su {massimo} posti" if massimo else f" · {n_ok} selezionati")
    if not e.get("conferma"):
        info += " · ⚠ conferma non attiva per questo evento"
    lbl_sel_info.config(text=info)
    if massimo:
        sel_barra.massimo = massimo
        sel_barra.pack(fill=tk.X, pady=(0, 4), before=sel_area)
        sel_barra.imposta(min(n_ok, massimo))
    else:
        sel_barra.pack_forget()
    if sel_drive:
        btn_sel_drive.pack(side=tk.RIGHT)
    q = sel_cerca.get().strip().lower()
    lista = [r for r in g[sel_tab.get()]
             if not q or q in " ".join(str(r.get(k, "")) for k in ("nome", "cognome", "auto", "targa", "insta", "gruppo")).lower()]
    lista.sort(key=lambda r: nome_pilota(r).lower())
    firma = json.dumps([sel_tab.get(), [(r["id"], r.get("stato"), r.get("fotoAuto"), r.get("insta"), r.get("note")) for r in lista],
                        sorted(k for k, v in _foto_cache.items() if v), sel_area.cv.winfo_width()], default=str)
    if firma == _firma_sel[0] and not forza:
        return
    _firma_sel[0] = firma
    for w in sel_area.dentro.winfo_children():
        w.destroy()
    if not lista:
        vuoto = {"att": "Nessuna iscrizione da valutare 🎉", "ok": "Ancora nessun selezionato", "no": "Nessuno scartato"}[sel_tab.get()]
        etichetta(sel_area.dentro, vuoto, "h2", C["mut"]).pack(pady=40)
        return
    # griglia regolare: tutte le schede larghe uguali e la riga riempita da bordo a bordo
    spazio, gap, minimo = max(300, (sel_area.cv.winfo_width() or 1100) - 4), 14, 270
    colonne = max(1, (spazio + gap) // (minimo + gap))
    larg = (spazio - gap * (colonne - 1)) // colonne
    griglia = tk.Frame(sel_area.dentro, bg=C["card"])
    griglia.pack(fill=tk.X)
    for c in range(colonne):
        griglia.columnconfigure(c, minsize=larg, weight=0)
    for i, r in enumerate(lista):
        scheda_selezione(griglia, r, larg).grid(row=i // colonne, column=i % colonne, sticky="nw",
                                                padx=(0 if i % colonne == 0 else gap, 0), pady=(0, gap))
        if r["id"] not in _foto_cache and r["id"] not in _foto_in_corso and r.get("fotoAuto"):
            _foto_in_corso.add(r["id"])
            threading.Thread(target=scarica_foto_auto, args=(r["id"], r.get("fotoAuto")), daemon=True).start()


def tronca(testo, font, larghezza):
    """Accorcia il testo con … perché stia in una riga della scheda."""
    f = tkfont.Font(root=root, font=font)
    t = str(testo)
    if f.measure(t) <= larghezza:
        return t
    while t and f.measure(t + "…") > larghezza:
        t = t[:-1]
    return t.rstrip() + "…"


def scheda_selezione(parent, r, larg=288):
    s = Scheda(parent, colore=C["card2"], raggio=16, pad=6)
    d = s.dentro
    W = larg - 12
    H = int(W * 0.6)
    dati = _foto_cache.get(r["id"])
    foto = None
    if dati:
        chiave = (r["id"], W, H)
        if chiave not in _foto_img:
            try:
                _foto_img[chiave] = ImageTk.PhotoImage(immagine_copertina(dati, (W, H)))
            except Exception:
                _foto_img[chiave] = None
        foto = _foto_img[chiave]
    ph = tk.Canvas(d, width=W, height=H, bg=C["card2"], highlightthickness=0)
    ph.pack()
    if foto:
        ph.create_image(0, 0, anchor="nw", image=foto)
    else:
        ph._bg = img_arrotondata(W, H, 12, "#202024")
        ph.create_image(0, 0, anchor="nw", image=ph._bg)
        testo_foto = ("NESSUNA FOTO" if not r.get("fotoAuto") else
                      "FOTO NON DISPONIBILE" if r["id"] in _foto_cache else "carico la foto…")
        ph.create_text(W // 2, H // 2, text=testo_foto,
                       fill=C["mut"], font=FONT["label"])
    if r.get("scarichi"):
        ph._tag = img_arrotondata(70, 24, 12, C["exh"])
        ph.create_image(W - 78, 8, anchor="nw", image=ph._tag)
        ph.create_text(W - 43, 20, text="GARA", fill="#ffffff", font=FONT["pill_s"])
    bd = tk.Frame(d, bg=C["card2"], width=W)
    bd.pack(fill=tk.X, padx=6, pady=(8, 6))
    lt = W - 12   # spazio per il testo
    tk.Label(bd, text=tronca(nome_pilota(r), FONT["h2"], lt), bg=C["card2"], fg=C["ink"], font=FONT["h2"], anchor="w").pack(anchor="w")
    auto = " · ".join(x for x in (str(r.get("auto", "")).strip(), str(r.get("targa", "")).strip()) if x)
    tk.Label(bd, text=tronca(auto or "—", FONT["small"], lt), bg=C["card2"], fg=C["mut"], font=FONT["small"], anchor="w").pack(anchor="w")
    ig = ("@" + r["insta"].lstrip("@")) if r.get("insta") else "senza Instagram"
    tk.Label(bd, text=tronca(ig + (" · " + r["gruppo"] if r.get("gruppo") else ""), FONT["small"], lt), bg=C["card2"],
             fg=C["pic"] if r.get("insta") else C["mut"], font=FONT["small"], anchor="w", cursor="hand2" if r.get("insta") else "").pack(anchor="w")
    note = str(r.get("note", ""))
    if "stesso telefono" in note:
        avv = next((x for x in note.split(" · ") if "stesso telefono" in x), "stesso telefono").lstrip("⚠ ")
        tk.Label(bd, text="⚠ " + avv, bg=C["card2"], fg=C["yel"], font=FONT["small"], anchor="w", wraplength=lt,
                 justify=tk.LEFT).pack(anchor="w", pady=(4, 0))
    ac = tk.Frame(bd, bg=C["card2"])
    ac.pack(fill=tk.X, pady=(10, 0))
    tab = sel_tab.get()
    if tab == "att":
        azioni = [("Seleziona", C["ok"], "ok"), ("Scarta", C["red"], "no")]
    elif tab == "ok":
        azioni = [("Card", C["yel"], "card"), ("Scarta", C["line"], "no")]
    else:
        azioni = [("Seleziona", C["ok"], "ok"), ("Rivaluta", C["line"], "att")]
    for testo, col, a in azioni:
        Bottone(ac, testo, col, lambda a=a, r=r: azione_selezione(a, r), altezza=38,
                fg=C["ink"] if col == C["line"] else None).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
    return s


def nome_file(t):
    return re.sub(r"[^\w]+", "-", str(t)).strip("-").lower() or "card"


def azione_selezione(a, r):
    global sel_drive
    if stato_rete != "online":
        messagebox.showwarning("Selezioni", "Per le selezioni serve la connessione all'app.")
        return
    conn, ev, id_ = dict(config["conn"]), evento_corrente(), r["id"]
    e_info = dict(evento_da_id(ev) or {})
    e_info.update({k: v for k, v in (cfg_evento or {}).items() if v})
    attesa = finestra_attesa({"ok": f"Seleziono {nome_pilota(r)} e preparo la card…", "no": f"Scarto {nome_pilota(r)}…",
                              "att": f"Rimetto {nome_pilota(r)} da valutare…", "card": "Preparo la card…"}[a])

    def lavoro():
        if a in ("ok", "card"):
            foto = None
            try:
                j = chiama_server_post(conn, {"a": "fotoIscritto", "id": id_, "e": ev}, timeout=60)
                if j.get("b64"):
                    foto = base64.b64decode(j["b64"])
            except Exception:
                pass
            card = disegna_card_selezionato(e_info, r, foto)
            if a == "card":
                return {"card": card}
            b64 = "data:image/jpeg;base64," + base64.b64encode(card).decode()
            j = chiama_server_post(conn, {"a": "confermaIscritto", "id": id_, "ok": 1, "e": ev, "s": conn["s"], "card": b64}, timeout=120)
            j["card"] = card
            return j
        if a == "no":
            return chiama_server_post(conn, {"a": "confermaIscritto", "id": id_, "ok": 0, "e": ev})
        return chiama_server_post(conn, {"a": "set", "id": id_, "f": "stato", "v": "DA_CONFERMARE", "e": ev})

    def finito(j, errore):
        global sel_drive
        attesa.destroy()
        if errore:
            messagebox.showerror("Selezioni", f"Non riuscito: {errore}")
            return
        if a != "card" and id_ in righe:
            righe[id_]["stato"] = {"ok": "", "no": "RIFIUTATO", "att": "DA_CONFERMARE"}[a]
        if j.get("cartella"):
            sel_drive = j["cartella"]
        aggiorna_tutto()
        disegna_selezioni(True)
        sync.sveglia(lista=True)
        if j.get("card"):
            mostra_card(j["card"], r, j.get("cartella") or sel_drive,
                        None if a == "card" else ("Mail inviata" if j.get("email") else "Nessuna mail: manca l'email"))

    esegui_in_background(lavoro, finito)


def finestra_attesa(testo):
    win = nuova_finestra("Attendi")
    sch = Scheda(win, pad=24)
    sch.pack(padx=14, pady=14)
    etichetta(sch.dentro, testo, "h2").pack()
    centra(win)
    return win


def mostra_card(dati, r, cartella=None, nota=None):
    """Mostra la card SELEZIONATO e la salva anche sul PC, nella cartella 'Card selezionati' accanto al programma."""
    dir_pc = ottieni_percorso_esterno("Card selezionati")
    os.makedirs(dir_pc, exist_ok=True)
    percorso = os.path.join(dir_pc, f"selezionato-{nome_file(nome_pilota(r))}.jpg")
    try:
        with open(percorso, "wb") as f:
            f.write(dati)
    except Exception as e:
        print("Card non salvata sul PC:", e)
    win = nuova_finestra("Card SELEZIONATO")
    sch = Scheda(win, pad=18)
    sch.pack(padx=14, pady=14)
    d = sch.dentro
    etichetta(d, f"{nome_pilota(r)}: selezionato", "h2", C["ok"]).pack(anchor="w")
    if nota:
        etichetta(d, nota, "small", C["mut"]).pack(anchor="w")
    im = Image.open(io.BytesIO(dati))
    im.thumbnail((300, 540), Image.Resampling.LANCZOS)
    d._ph = ImageTk.PhotoImage(im)
    tk.Label(d, image=d._ph, bg=C["card"]).pack(pady=10)
    etichetta(d, "Salvata anche sul PC, cartella \"Card selezionati\".", "small", C["mut"]).pack()
    fb = tk.Frame(d, bg=C["card"])
    fb.pack(fill=tk.X, pady=(10, 0))
    Bottone(fb, "Apri la cartella", C["card2"], lambda: apri_cartella(dir_pc), fg=C["ink"]).pack(side=tk.LEFT, padx=(0, 6))
    if cartella:
        Bottone(fb, "Card su Drive", C["card2"], lambda: webbrowser.open(cartella), fg=C["ink"]).pack(side=tk.LEFT)
    Bottone(fb, "Chiudi", C["yel"], win.destroy).pack(side=tk.RIGHT)
    centra(win)


def apri_cartella(p):
    try:
        if sys.platform == "win32":
            os.startfile(p)
        else:
            webbrowser.open("file://" + p)
    except Exception:
        pass


MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]
GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]


def disegna_card_selezionato(ev, r, foto=None):
    """La stessa card 1080x1920 del sito (card.js): SELEZIONATO, foto dell'auto, timbro REBELS APPROVED."""
    import datetime
    W, H = 1080, 1920

    def font(nome, size):
        try:
            return ImageFont.truetype(os.path.join(CARTELLA_FONT, nome), size)
        except Exception:
            return ImageFont.load_default()

    cond = lambda s: font("BarlowCondensed-ExtraBold.ttf", s)
    im = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(im)
    for y in range(H):  # sfumatura dall'alto al basso
        t = y / (H - 1)
        d.line([(0, y), (W, y)], fill=(int(0x0b + (0x1a - 0x0b) * t), int(0x0b + (0x0d - 0x0b) * t), int(0x0d + (0x0f - 0x0d) * t)))
    for x in range(0, W, 90):
        d.rectangle([x, 0, x + 57, 15], fill=C["red"])
        d.rectangle([x, 1904, x + 57, 1919], fill=C["red"])
    if os.path.exists(percorso_logo_angolo):
        try:
            lg = Image.open(percorso_logo_angolo).convert("RGBA")
            lg = lg.resize((300, int(300 * lg.height / lg.width)), Image.Resampling.LANCZOS)
            im.paste(lg, (390, 70), lg)
        except Exception:
            pass

    def testo(t, y, f, col, larg=960):
        s = str(t)
        while d.textlength(s, font=f) > larg and len(s) > 4:
            s = s[:-2] + "…"
        d.text((W / 2, y), s, font=f, fill=col, anchor="ms")

    testo("SELEZIONATO", 500, cond(150), C["ink"])
    testo(str(ev.get("nome", "")).upper(), 600, cond(74), C["red"])
    fy, fh = 660, 760
    s = 2
    mask = Image.new("L", (920 * s, fh * s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, 920 * s - 1, fh * s - 1], radius=40 * s, fill=255)
    mask = mask.resize((920, fh), Image.Resampling.LANCZOS)
    if foto:
        try:
            f = Image.open(io.BytesIO(foto)).convert("RGB")
            k = max(920 / f.width, fh / f.height)
            f = f.resize((int(f.width * k) + 1, int(f.height * k) + 1), Image.Resampling.LANCZOS)
            x0, y0 = (f.width - 920) // 2, (f.height - fh) // 2
            im.paste(f.crop((x0, y0, x0 + 920, y0 + fh)), (80, fy), mask)
        except Exception:
            foto = None
    if not foto:
        im.paste(Image.new("RGB", (920, fh), "#202024"), (80, fy), mask)
        d.text((W / 2, fy + fh / 2), "NESSUNA FOTO", font=cond(80), fill="#3a3a40", anchor="mm")
    bordo = Image.new("RGBA", (920 * s + 16 * s, fh * s + 16 * s), (0, 0, 0, 0))
    ImageDraw.Draw(bordo).rounded_rectangle([4 * s, 4 * s, 920 * s + 12 * s, fh * s + 12 * s], radius=44 * s, outline=C["red"], width=8 * s)
    bordo = bordo.resize((920 + 16, fh + 16), Image.Resampling.LANCZOS)
    im.paste(bordo, (72, fy - 8), bordo)
    # timbro ✓ REBELS / APPROVED, inclinato
    tw, th = 400, 140
    t = Image.new("RGBA", (tw * s, th * s), (0, 0, 0, 0))
    td = ImageDraw.Draw(t)
    td.rounded_rectangle([10 * s, 8 * s, (tw - 10) * s, (th - 8) * s], radius=18 * s, fill=(11, 11, 13, 184), outline=C["red"], width=10 * s)
    fr = cond(64 * s)
    larg_t = td.textlength("REBELS", font=fr)
    x0 = tw * s / 2 - (larg_t + 52 * s) / 2
    td.line([(x0 + 4 * s, 56 * s), (x0 + 18 * s, 72 * s), (x0 + 42 * s, 38 * s)], fill=C["red"], width=10 * s, joint="curve")
    td.text((x0 + 52 * s, 80 * s), "REBELS", font=fr, fill=C["red"], anchor="ls")
    td.text((tw * s / 2, 116 * s), "APPROVED", font=font("Barlow-Bold.ttf", 30 * s), fill=C["ink"], anchor="ms")
    t = t.resize((tw, th), Image.Resampling.LANCZOS).rotate(9.2, expand=True, resample=Image.Resampling.BICUBIC)
    im.paste(t, (800 - t.width // 2, fy + 110 - t.height // 2), t)
    auto = (str(r.get("auto", "")).strip() or "")
    testo(auto, 1510, cond(70), C["ink"])
    ig = str(r.get("insta", "")).lstrip("@")
    if ig:
        testo("@" + ig, 1575, font("Barlow-SemiBold.ttf", 44), "#c9c4be")
    data_txt = ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(ev.get("data", ""))):
        dt = datetime.date(*map(int, ev["data"].split("-")))
        data_txt = f"{GIORNI[dt.weekday()]} {dt.day} {MESI[dt.month - 1]}"
    testo(" · ".join(x for x in (data_txt, ev.get("ora", "")) if x).upper(), 1680, font("Barlow-Bold.ttf", 48), C["ink"])
    testo(ev.get("luogo", ""), 1745, font("Barlow-SemiBold.ttf", 38), C["mut"])
    testo("#REVVEDUPREBELS", 1850, cond(52), C["red"])
    out = io.BytesIO()
    im.save(out, "JPEG", quality=90)
    return out.getvalue()


sel_cerca.trace_add("write", lambda *a: disegna_selezioni())
sel_area.cv.bind("<Configure>", lambda e: root.after(50, lambda: disegna_selezioni(True)), add="+")


# ============================================================
#  DIMENSIONE DEL TESTO (come il tasto Aa del sito)
# ============================================================
def riavvia_programma():
    salva_archivio()
    salva_config()
    try:
        if ser and ser.is_open:
            ser.close()
    except Exception:
        pass
    if getattr(sys, "frozen", False):
        os.execv(sys.executable, [sys.executable])
    else:
        os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)])


# ============================================================
#  IMPOSTAZIONI: FONOMETRO E COLLEGAMENTO APP
# ============================================================
def aggiorna_spia_stato(connesso, testo_porta=""):
    if connesso:
        canvas_spia.itemconfig(disegno_spia, fill=C["ok"])
        lbl_status.config(text=f"FONOMETRO · {testo_porta}", fg=C["ok"])
    else:
        canvas_spia.itemconfig(disegno_spia, fill=C["red"])
        lbl_status.config(text="FONOMETRO OFF", fg=C["red"])


def apri_finestra_impostazioni():
    win = nuova_finestra("Impostazioni")
    sch = Scheda(win, pad=20)
    sch.pack(padx=14, pady=(14, 7), fill=tk.X)
    d = sch.dentro

    # --- fonometro ---
    etichetta(d, "Fonometro", "h1", C["yel"]).pack(anchor="w")
    fr = tk.Frame(d, bg=C["card"])
    fr.pack(fill=tk.X, pady=(8, 0))
    etichetta(fr, "PORTA COM", "label", C["mut"]).pack(side=tk.LEFT, padx=(0, 8))
    porte = [p.device for p in serial.tools.list_ports.comports()] or [config.get("porta", "COM3")]
    cont_com, combo_com = combo(fr, 10, porte)
    cont_com.pack(side=tk.LEFT)
    combo_com.set(config.get("porta") if config.get("porta") in porte else porte[0])
    aperta = bool(ser and ser.is_open)
    btn_com = Bottone(fr, "Disconnetti" if aperta else "Connetti", C["red"] if aperta else C["ok"], None, larghezza=150)
    btn_com.pack(side=tk.RIGHT)

    def connessione_com():
        global ser
        porta = combo_com.get()
        config["porta"] = porta
        salva_config()
        if ser and ser.is_open:
            try:
                ser.close()
            except Exception:
                pass
            ser = None
            aggiorna_spia_stato(False)
            btn_com.imposta(testo="Connetti", colore=C["ok"])
            return
        try:
            ser = serial.Serial(porta, 115200, timeout=1)
            threading.Thread(target=thread_lettura_seriale, args=(ser,), daemon=True).start()
            aggiorna_spia_stato(True, porta)
            btn_com.imposta(testo="Disconnetti", colore=C["red"])
        except Exception:
            aggiorna_spia_stato(False)
            messagebox.showerror("Errore COM", f"Impossibile accedere alla porta {porta}.", parent=win)

    btn_com.comando = connessione_com

    # --- app ---
    sch2 = Scheda(win, pad=20)
    sch2.pack(padx=14, pady=(7, 14), fill=tk.X)
    d2 = sch2.dentro
    etichetta(d2, "App Revved Up Rebels", "h1", C["yel"]).pack(anchor="w")
    lbl_info = etichetta(d2, "", "txt", C["mut"], justify=tk.LEFT, wraplength=460)
    lbl_info.pack(anchor="w", pady=(4, 0))
    cont_link, entry_link = campo_testo(d2, 50)
    fr_btn = tk.Frame(d2, bg=C["card"])

    def ridisegna():
        cont_link.pack_forget()
        fr_btn.pack_forget()
        for w in fr_btn.winfo_children():
            w.destroy()
        if collegato():
            etichetta_r = {"admin": "AMMINISTRATORE (tutto)", "gara": "GARA (solo gara scarichi)",
                           "ingresso": "INGRESSI (solo ingressi)"}.get(ruolo, "in verifica…")
            lbl_info.config(text=f"Collegato. Chiave: {etichetta_r}\nModifiche in attesa di invio: {len(coda_op)}")
            fr_btn.pack(fill=tk.X, pady=(12, 0))
            Bottone(fr_btn, "Scollega", C["red"], scollega).pack(side=tk.RIGHT)
        else:
            lbl_info.config(text="Incolla il link dello staff dell'app (quello che apri sul telefono).\n"
                                 "La chiave del link decide cosa può fare il programma: GARA, INGRESSI o ADMIN.")
            cont_link.pack(fill=tk.X, pady=(10, 0))
            fr_btn.pack(fill=tk.X, pady=(12, 0))
            Bottone(fr_btn, "Collega", C["ok"], collega).pack(side=tk.RIGHT)
            Bottone(fr_btn, "Incolla", C["card2"], incolla, fg=C["ink"]).pack(side=tk.RIGHT, padx=(0, 8))

    def incolla():
        try:
            entry_link.delete(0, tk.END)
            entry_link.insert(0, win.clipboard_get().strip())
        except tk.TclError:
            pass

    def collega():
        conn = leggi_link(entry_link.get())
        if not conn:
            messagebox.showwarning("Link", "Questo non sembra il link dello staff dell'app (deve contenere k=...).", parent=win)
            return
        lbl_info.config(text="Verifico la chiave…")

        def finito(j, errore):
            if errore:
                msg = "Chiave non valida." if isinstance(errore, ErroreServer) and str(errore) == "chiave" else f"Non riesco a contattare l'app: {errore}"
                messagebox.showerror("Collegamento", msg, parent=win)
                ridisegna()
                return
            vecchi_locali = {k: v for k, v in righe.items()}
            salva_archivio()  # la gara fatta solo sul PC resta salvata
            config["conn"] = conn
            config["evento"] = j.get("evento", "")
            salva_config()
            ricevi_lista(j, conn)
            ridisegna()
            sync.sveglia(lista=True)
            if vecchi_locali and any(in_gara(r) and num_db(r.get("db")) for r in vecchi_locali.values()):
                messagebox.showinfo("Collegamento", "Collegato. I dati della gara fatta solo sul PC restano nel file "
                                                    "dati_eventi.json e tornano visibili se scolleghi.", parent=win)

        esegui_in_background(lambda: chiama_server(conn, {"a": "list"}), finito)

    def scollega():
        global ruolo, stato_rete, eventi_lista
        if running:
            messagebox.showwarning("Lancio in corso", "Ferma prima la misurazione in corso.", parent=win)
            return
        if coda_op and not messagebox.askyesno("Scollega", f"Ci sono {len(coda_op)} modifiche non ancora inviate all'app.\n"
                                                           "Se scolleghi vanno perse. Continuo?", parent=win):
            return
        if not coda_op and not messagebox.askyesno("Scollega", "Scollegare il programma dall'app?", parent=win):
            return
        salva_archivio()
        with coda_lock:
            coda_op.clear()
            salva_json(FILE_CODA, coda_op)
        config["conn"] = None
        config["evento"] = ""
        salva_config()
        ruolo = "locale"
        stato_rete = "locale"
        eventi_lista = []
        reimposta_schede()
        aggiorna_combo_eventi()
        cambia_evento("locale")
        ridisegna()

    # --- dimensione del testo ---
    sch3 = Scheda(win, pad=20)
    sch3.pack(padx=14, pady=(0, 14), fill=tk.X)
    d3 = sch3.dentro
    etichetta(d3, "Dimensione del testo", "h1", C["yel"]).pack(anchor="w")
    etichetta(d3, "Come il tasto Aa del sito. Si applica riaprendo il programma.", "txt", C["mut"]).pack(anchor="w", pady=(2, 8))
    fr_aa = tk.Frame(d3, bg=C["card"])
    fr_aa.pack(anchor="w")

    def scegli_testo(v):
        if v == config.get("testo"):
            return
        config["testo"] = v
        salva_config()
        for k, b in bott_aa.items():
            b.imposta(colore=C["yel"] if k == v else C["card2"], fg=testo_su(C["yel"]) if k == v else C["ink"])
        if running:
            messagebox.showinfo("Dimensione del testo", "Verrà usata alla prossima apertura del programma.", parent=win)
            return
        if messagebox.askyesno("Dimensione del testo", "Riapro adesso il programma per applicarla?", parent=win):
            riavvia_programma()

    bott_aa = {}
    for v, testo, f in (("normale", "Normale", (F_COND, 12, "bold")), ("grande", "Grande", (F_COND, 15, "bold")),
                        ("molto grande", "Molto grande", (F_COND, 18, "bold"))):
        on = config.get("testo", "normale") == v
        bott_aa[v] = Bottone(fr_aa, testo, C["yel"] if on else C["card2"], lambda v=v: scegli_testo(v),
                             fg=None if on else C["ink"], font=f, altezza=42)
        bott_aa[v].pack(side=tk.LEFT, padx=(0, 8))

    ridisegna()
    centra(win)
    win.grab_set()


# ============================================================
#  MESSAGGI DAI THREAD (gira ogni 25 ms nel thread della grafica)
# ============================================================
def ricevi_lista(j, conn):
    global righe, eventi_lista, cfg_evento, ruolo, firma_righe
    if conn != config.get("conn"):
        return  # risposta di un collegamento vecchio
    nuovo_ruolo = j.get("ruolo", "admin")
    ev = j.get("evento") or ""
    if ev != config.get("evento"):
        if config.get("evento") and running:
            return  # non si cambia evento durante un lancio
        config["evento"] = ev
        salva_config()
    nuove = {r["id"]: r for r in j.get("rows", [])}
    for op in ops_in_coda():
        if op.get("e") == ev:
            applica_op(nuove, op)
    eventi_lista = j.get("eventi", [])
    cfg_evento = j.get("cfg", {})
    cambiato_ruolo = nuovo_ruolo != ruolo
    ruolo = nuovo_ruolo
    if cambiato_ruolo:
        reimposta_schede()
    firma = json.dumps([nuove, eventi_lista, ev], sort_keys=True, default=str)
    if firma != firma_righe or cambiato_ruolo:
        firma_righe = firma
        righe = nuove
        aggiorna_combo_eventi()
        salva_archivio()
        aggiorna_tutto()


def ciclo_ui():
    global stato_rete, max_db_sessione, pilota_corrente, ser
    ultimo = None
    while True:
        try:
            v = seriale_queue.get_nowait()
        except queue.Empty:
            break
        ultimo = v
        if running and v > max_db_sessione:
            max_db_sessione = v
    if ultimo is not None and running:
        lbl_db_live.config(text=f"{ultimo:.1f}")
        pbar_operatore.imposta(min(ultimo, MAX_BARRA))
        aggiorna_grafica_lancio_corrente(max_db_sessione)
    for _ in range(50):
        try:
            m = ui_queue.get_nowait()
        except queue.Empty:
            break
        tipo = m[0]
        if tipo == "lista":
            ricevi_lista(m[1], m[2])
        elif tipo == "rete":
            if collegato() and stato_rete != m[1]:
                stato_rete = m[1]
                aggiorna_spia_app()
        elif tipo == "id_reale":
            tmp, vero = m[1], m[2]
            if tmp in righe:
                r = righe.pop(tmp)
                r["id"] = vero
                righe[vero] = r
            if pilota_corrente == tmp:
                pilota_corrente = vero
            aggiorna_tutto()
        elif tipo == "op_rifiutata":
            op, errore = m[1], m[2]
            spiegazione = {"permesso": "la chiave non lo permette", "non trovato": "la persona non è più nel foglio"}.get(errore, errore)
            messagebox.showwarning("Modifica non salvata", f"Una modifica ({op.get('f') or 'nuova iscrizione'}) non è stata salvata "
                                                           f"sull'app: {spiegazione}.")
            sync.sveglia(lista=True)
        elif tipo == "foto_sel":
            id_, dati = m[1], m[2]
            _foto_in_corso.discard(id_)
            try:
                Image.open(io.BytesIO(dati)).verify() if dati else None
                _foto_cache[id_] = dati or None
            except Exception:
                _foto_cache[id_] = None
            disegna_selezioni()
        elif tipo == "fatto":
            alla_fine, risultato, errore = m[1], m[2], m[3]
            alla_fine(risultato, errore)
        elif tipo == "seriale_persa":
            if ser is not None:
                try:
                    ser.close()
                except Exception:
                    pass
                ser = None
                aggiorna_spia_stato(False)
                messagebox.showerror("Fonometro", "Il fonometro si è scollegato.\nRicollegalo da Impostazioni.")
        elif tipo == "aggiornamento":
            if messagebox.askyesno("Aggiornamento disponibile", f"È disponibile la versione {m[1]}.\n"
                                                                "Vuoi aprire la pagina di download su GitHub?"):
                webbrowser.open(URL_RELEASES)
    if collegato():
        aggiorna_spia_app()
    root.after(25, ciclo_ui)


def controlla_aggiornamenti():
    try:
        r = requests.get(URL_VERSIONE_GITHUB, timeout=5)
        if r.status_code == 200:
            online = r.text.strip()
            if versione_tupla(online) > versione_tupla(VERSIONE_CORRENTE):
                ui_queue.put(("aggiornamento", online))
    except Exception as e:
        print("Controllo aggiornamenti non disponibile:", e)


# ============================================================
#  TABELLONE PUBBLICO
# ============================================================
finestra_pubblico = None
lbl_pubblico_pilota = None
lbl_pubblico_titolo = None
lbl_pubblico_db = None
lbl_pubblico_unita = None
pbar_pubblico = None
frame_live_pubblico = None
frame_podio_pubblico = None
podio_attivo = False
fase_podio = 0
vincitori_widgets = {}
logo_originale = None     # immagine del logo caricata una volta sola
logo_angolo_img = None
_medaglia_cache = {}


def immagine_medaglia(dim, numero=1):
    """Medaglia d'oro disegnata (le emoji su alcuni PC escono in bianco e nero)."""
    chiave = (dim, numero)
    if chiave in _medaglia_cache:
        return _medaglia_cache[chiave]
    s = 4
    W, H = dim * s, int(dim * 1.35) * s
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    nastro_h = H - W
    # nastro a V rosso e giallo
    d.polygon([(W * 0.18, 0), (W * 0.42, 0), (W * 0.62, nastro_h + W * 0.2), (W * 0.38, nastro_h + W * 0.2)], fill=C["red"])
    d.polygon([(W * 0.58, 0), (W * 0.82, 0), (W * 0.62, nastro_h + W * 0.2), (W * 0.38, nastro_h + W * 0.2)], fill=C["yel"])
    cy = nastro_h
    d.ellipse([0, cy, W - 1, cy + W - 1], fill="#b8860b")
    m = W * 0.07
    d.ellipse([m, cy + m, W - 1 - m, cy + W - 1 - m], fill="#ffc21a")
    m2 = W * 0.16
    d.ellipse([m2, cy + m2, W - 1 - m2, cy + W - 1 - m2], outline="#e0a800", width=max(2, s * 2))
    try:
        f = ImageFont.truetype(os.path.join(CARTELLA_FONT, "BarlowCondensed-ExtraBold.ttf"), int(W * 0.5))
    except Exception:
        try:
            f = ImageFont.truetype("arialbd.ttf", int(W * 0.45))
        except Exception:
            f = ImageFont.load_default()
    d.text((W / 2, cy + W / 2), str(numero), fill="#7a5600", font=f, anchor="mm")
    ph = ImageTk.PhotoImage(im.resize((dim, int(dim * 1.35)), Image.Resampling.LANCZOS))
    _medaglia_cache[chiave] = ph
    return ph


def tabellone_aperto():
    return bool(finestra_pubblico) and finestra_pubblico.winfo_exists()


def colora_tabellone(sf, fp, fd):
    frame_live_pubblico.configure(bg=sf)
    lbl_pubblico_db.configure(bg=sf, fg=fd)
    lbl_pubblico_unita.configure(bg=sf, fg=fd)
    lbl_pubblico_pilota.configure(bg=sf, fg=fp)
    lbl_pubblico_titolo.configure(bg=sf, fg=C["mut"] if sf == C["asf"] else "#ffffff")
    pbar_pubblico.configure(bg=sf)
    # su sfondo colorato la barra diventa bianca su fondo scuro, così si vede sempre
    pbar_pubblico.colore_fisso = None if sf == C["asf"] else "#ffffff"
    pbar_pubblico.sfondo_barra = C["card"] if sf == C["asf"] else mescola(sf, "#000000", 0.45)
    pbar_pubblico._ridisegna(True)


def tabellone_attesa():
    if tabellone_aperto() and not podio_attivo:
        lbl_pubblico_titolo.config(text="GARA SCARICHI")
        lbl_pubblico_pilota.config(text="IN ATTESA DEL PROSSIMO PILOTA")
        lbl_pubblico_db.config(text="--.-")
        colora_tabellone(C["asf"], C["mut"], C["yel"])
        pbar_pubblico.imposta(0)


def attiva_vista_pubblica(live=True):
    global fase_podio, podio_attivo
    if not tabellone_aperto():
        return
    if live:
        podio_attivo = False
        frame_podio_pubblico.pack_forget()
        frame_live_pubblico.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        root.unbind("<Return>")
        finestra_pubblico.unbind("<Return>")
        btn_podio_principale.imposta(testo="Mostra podio finale" if SCALA == 1 else "Podio", colore=C["exh"])
    else:
        podio_attivo = True
        frame_live_pubblico.pack_forget()
        frame_podio_pubblico.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        fase_podio = 0
        costruisci_super_podio_grafico()
        root.bind("<Return>", svela_prossimo_vincitore)
        finestra_pubblico.bind("<Return>", svela_prossimo_vincitore)
        btn_podio_principale.imposta(testo="Chiudi podio", colore=C["red"])


def costruisci_super_podio_grafico():
    vincitori_widgets.clear()
    for w in frame_podio_pubblico.winfo_children():
        w.destroy()
    sh = max(600, finestra_pubblico.winfo_height())
    tk.Label(frame_podio_pubblico, text="VINCITORI DI CATEGORIA", bg=C["asf"], fg=C["yel"],
             font=(F_NUM, -max(40, int(sh * 0.085)))).pack(pady=(int(sh * 0.05), 0))
    tk.Label(frame_podio_pubblico, text="GARA SCARICHI · REVVED UP REBELS", bg=C["asf"], fg=C["mut"],
             font=(F_COND, -max(14, int(sh * 0.03)), "bold")).pack()
    container = tk.Frame(frame_podio_pubblico, bg=C["asf"])
    container.pack(fill=tk.BOTH, expand=True, padx=int(sh * 0.06), pady=int(sh * 0.04))
    med = immagine_medaglia(int(sh * 0.14))
    for cat in CATEGORIE:
        sc = Scheda(container, raggio=28, pad=24, espandi=True)
        sc.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=int(sh * 0.025))
        fc = sc.dentro
        tk.Label(fc, text=NOME_CAT[cat].upper(), bg=C["card"], fg=C["mut"], font=(F_COND, -max(18, int(sh * 0.04)), "bold")).pack(pady=(int(sh * 0.02), 10))
        lm = tk.Label(fc, image=med, bg=C["card"])
        lm.image = med
        lm.pack(pady=6)
        tk.Label(fc, text="1° CLASSIFICATO", bg=C["card"], fg=C["yel"], font=(F_COND, -max(14, int(sh * 0.028)), "bold")).pack()
        lista = [r for r in classifica_cat(cat) if num_db(r.get("db"))]
        if lista:
            nome, db = nome_pilota(lista[0]).upper(), f"{num_db(lista[0].get('db')):.1f} dB"
            auto = str(lista[0].get("auto", "")).upper()
        else:
            nome, db, auto = "---", "--.- dB", ""
        lbl_nome = tk.Label(fc, text="", bg=C["card"], fg=C["ok"], font=(F_COND, -max(26, int(sh * 0.06)), "bold"),
                            wraplength=int(sh * 0.6), justify=tk.CENTER)
        lbl_nome.pack(pady=(int(sh * 0.03), 2))
        lbl_auto = tk.Label(fc, text="", bg=C["card"], fg=C["mut"], font=(F_COND, -max(16, int(sh * 0.032)), "bold"),
                            wraplength=int(sh * 0.6))
        lbl_auto.pack()
        lbl_db = tk.Label(fc, text="", bg=C["card"], fg=C["ink"], font=(F_NUM, -max(40, int(sh * 0.10))))
        lbl_db.pack(pady=8)
        vincitori_widgets[cat] = (lbl_nome, lbl_auto, lbl_db, nome, auto, db)
    tk.Label(frame_podio_pubblico, text="premi INVIO per svelare il prossimo", bg=C["asf"], fg=C["line"],
             font=(F_TXT, 11)).pack(pady=(0, 14))


def svela_prossimo_vincitore(event=None):
    global fase_podio
    if fase_podio < len(CATEGORIE):
        ln, la, ld, nome, auto, db = vincitori_widgets[CATEGORIE[fase_podio]]
        ln.config(text=nome)
        la.config(text=auto)
        ld.config(text=db)
        fase_podio += 1


def apri_tabellone_pubblico():
    global finestra_pubblico, lbl_pubblico_pilota, lbl_pubblico_db, pbar_pubblico, lbl_pubblico_titolo, lbl_pubblico_unita
    global frame_live_pubblico, frame_podio_pubblico, logo_originale
    if tabellone_aperto():
        finestra_pubblico.lift()
        return
    finestra_pubblico = tk.Toplevel(root)
    finestra_pubblico.title("Tabellone pubblico · Revved Up Rebels")
    finestra_pubblico.configure(bg=C["asf"])
    finestra_pubblico.geometry("1280x720+100+100")
    finestra_pubblico.is_fullscreen = False
    finestra_pubblico.geometria_precedente = "1280x720+100+100"
    if os.path.exists(percorso_icona):
        try:
            finestra_pubblico.iconbitmap(percorso_icona)
        except Exception:
            pass
    finestra_pubblico.after(30, lambda: barra_titolo_scura(finestra_pubblico))

    frame_live_pubblico = tk.Canvas(finestra_pubblico, bg=C["asf"], highlightthickness=0)
    frame_live_pubblico.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    frame_podio_pubblico = tk.Frame(finestra_pubblico, bg=C["asf"])

    lbl_pubblico_titolo = tk.Label(frame_live_pubblico, text="GARA SCARICHI", bg=C["asf"], fg=C["mut"])
    lbl_pubblico_pilota = tk.Label(frame_live_pubblico, text="IN ATTESA DEL PROSSIMO PILOTA", bg=C["asf"], fg=C["mut"],
                                   justify=tk.CENTER)
    lbl_pubblico_db = tk.Label(frame_live_pubblico, text="--.-", bg=C["asf"], fg=C["yel"])
    lbl_pubblico_unita = tk.Label(frame_live_pubblico, text="dB", bg=C["asf"], fg=C["yel"])
    pbar_pubblico = BarraDb(frame_live_pubblico, altezza=30, sfondo_barra=C["card"])
    ids = {}
    ultima_dim = [None]

    if logo_originale is None and os.path.exists(percorso_logo_angolo):
        try:
            logo_originale = Image.open(percorso_logo_angolo).convert("RGBA")
            logo_originale.thumbnail((600, 600), Image.Resampling.LANCZOS)  # più leggero da ridimensionare
        except Exception as e:
            print("Errore caricamento logo d'angolo:", e)

    def aggiorna_layout(event=None):
        global logo_angolo_img
        sw, sh = frame_live_pubblico.winfo_width(), frame_live_pubblico.winfo_height()
        if sw < 100 or sh < 100 or ultima_dim[0] == (sw, sh):
            return
        ultima_dim[0] = (sw, sh)
        cx = sw // 2
        lbl_pubblico_titolo.config(font=(F_COND, -max(14, int(sh * 0.045)), "bold"))
        lbl_pubblico_pilota.config(font=(F_COND, -max(20, int(sh * 0.095)), "bold"), wraplength=int(sw * 0.85))
        lbl_pubblico_db.config(font=(F_NUM, -max(60, int(sh * 0.36))))
        lbl_pubblico_unita.config(font=(F_NUM, -max(24, int(sh * 0.11))))
        pbar_pubblico.config(width=int(sw * 0.66), height=max(14, int(sh * 0.045)))
        for chiave, widget, x, y, anc in (("titolo", lbl_pubblico_titolo, cx, 0.15, tk.CENTER),
                                          ("pilota", lbl_pubblico_pilota, cx, 0.25, tk.CENTER),
                                          ("db", lbl_pubblico_db, cx - int(sh * 0.05), 0.55, tk.CENTER),
                                          ("unita", lbl_pubblico_unita, None, 0.66, tk.W),
                                          ("pbar", pbar_pubblico, cx, 0.84, tk.CENTER)):
            if chiave == "unita":
                finestra_pubblico.update_idletasks()
                x = cx - int(sh * 0.05) + lbl_pubblico_db.winfo_reqwidth() // 2 + 6
            if chiave in ids:
                frame_live_pubblico.coords(ids[chiave], x, int(sh * y))
            else:
                ids[chiave] = frame_live_pubblico.create_window(x, int(sh * y), window=widget, anchor=anc)
        if logo_originale is not None:
            dim = max(40, int(sh * 0.15))
            img = logo_originale.copy()
            img.thumbnail((dim, dim), Image.Resampling.LANCZOS)
            logo_angolo_img = ImageTk.PhotoImage(img)
            if "logo" in ids:
                frame_live_pubblico.itemconfig(ids["logo"], image=logo_angolo_img)
                frame_live_pubblico.coords(ids["logo"], sw - 30, 30)
            else:
                ids["logo"] = frame_live_pubblico.create_image(sw - 30, 30, image=logo_angolo_img, anchor=tk.NE)
        if podio_attivo:
            costruisci_super_podio_grafico()

    def riposiziona_unita(event=None):
        if "unita" in ids and ultima_dim[0]:
            sw, sh = ultima_dim[0]
            cx = sw // 2
            frame_live_pubblico.coords(ids["unita"], cx - int(sh * 0.05) + lbl_pubblico_db.winfo_reqwidth() // 2 + 6, int(sh * 0.66))

    lbl_pubblico_db.bind("<Configure>", riposiziona_unita)

    def toggle_fullscreen(event=None):
        sw_p, sh_p = root.winfo_screenwidth(), root.winfo_screenheight()
        if not finestra_pubblico.is_fullscreen:
            finestra_pubblico.geometria_precedente = finestra_pubblico.geometry()
            x = finestra_pubblico.winfo_x()
            finestra_pubblico.overrideredirect(True)
            if x >= sw_p:
                finestra_pubblico.geometry(f"{sw_p}x{sh_p}+{sw_p}+0")
            elif x < 0:
                finestra_pubblico.geometry(f"{sw_p}x{sh_p}+{-sw_p}+0")
            else:
                finestra_pubblico.geometry(f"{sw_p}x{sh_p}+0+0")
            finestra_pubblico.is_fullscreen = True
        else:
            finestra_pubblico.overrideredirect(False)
            finestra_pubblico.geometry(finestra_pubblico.geometria_precedente)
            finestra_pubblico.is_fullscreen = False
            finestra_pubblico.after(50, lambda: barra_titolo_scura(finestra_pubblico))
        finestra_pubblico.update_idletasks()
        aggiorna_layout()

    finestra_pubblico.bind("<F11>", toggle_fullscreen)
    finestra_pubblico.bind("<Escape>", lambda e: chiudi_tabellone_pubblico())
    frame_live_pubblico.bind("<Configure>", aggiorna_layout)
    finestra_pubblico.protocol("WM_DELETE_WINDOW", chiudi_tabellone_pubblico)

    btn_show.pack_forget()
    btn_podio_principale.pack(side=tk.RIGHT, padx=(10, 4))
    finestra_pubblico.update_idletasks()
    aggiorna_layout()
    if running and pilota_corrente:
        aggiorna_grafica_lancio_corrente(max_db_sessione)


def chiudi_tabellone_pubblico():
    global finestra_pubblico, podio_attivo
    podio_attivo = False
    root.unbind("<Return>")
    if tabellone_aperto():
        finestra_pubblico.destroy()
    finestra_pubblico = None
    btn_podio_principale.pack_forget()
    btn_show.pack(side=tk.RIGHT, padx=(10, 4))


def azione_podio_principale():
    if tabellone_aperto():
        if podio_attivo:
            attiva_vista_pubblica(live=True)
        else:
            finestra_pubblico.lift()
            attiva_vista_pubblica(live=False)
    else:
        apri_tabellone_pubblico()
        attiva_vista_pubblica(live=False)


btn_show.pack(side=tk.RIGHT, padx=(10, 4))


# ============================================================
#  AVVIO
# ============================================================
def importa_dati_vecchi():
    """Prima volta con la 2.x senza app: i piloti della 1.7 (classifica_raduno.csv) passano nel nuovo archivio."""
    if archivio["liste"].get("locale") or not os.path.exists(FILE_VECCHIO_CSV):
        return {}
    importati = {}
    try:
        with open(FILE_VECCHIO_CSV, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                cat = {"Auto Benzina": "Benzina", "Auto Diesel": "Diesel"}.get(row.get("Categoria", ""), "")
                if row.get("Categoria") == "Moto":
                    continue  # le moto arriveranno più avanti
                id_ = "LOC" + uuid.uuid4().hex[:9]
                d = num_db(row.get("Massimo dB"))
                importati[id_] = nuova_riga(id_, {"nome": row.get("Nome Pilota", ""), "targa": row.get("Targa/Modello", ""),
                                                  "alim": cat, "scarichi": True, "db": "" if not d else f"{d:.1f}"})
    except Exception as e:
        print("Import dati 1.7 non riuscito:", e)
    return importati


def avvio():
    global righe, eventi_lista, cfg_evento, ruolo, stato_rete
    if collegato():
        ruolo = archivio.get("ruolo") or "admin"
        stato_rete = "offline"  # finché il primo contatto non risponde
        eventi_lista = archivio.get("eventi", [])
    else:
        ruolo, stato_rete = "locale", "locale"
        config["evento"] = ""
    ev = evento_corrente()
    salvato = archivio["liste"].get(ev, {})
    righe = {r["id"]: r for r in salvato.get("rows", [])}
    cfg_evento = salvato.get("cfg", {})
    if not collegato() and not righe:
        righe = importa_dati_vecchi()
    for op in ops_in_coda():
        if op.get("e") == ev:
            applica_op(righe, op)
    reimposta_schede()
    aggiorna_combo_eventi()
    scegli_tendina(NOME_CAT[CATEGORIE[0]])
    aggiorna_tutto()
    sync.start()
    sync.sveglia(lista=True)
    threading.Thread(target=controlla_aggiornamenti, daemon=True).start()
    root.after(25, ciclo_ui)
    root.bind_all("<Key>", tasto_globale, add="+")


def alla_chiusura():
    if running and not messagebox.askyesno("Esci", "C'è un lancio in corso: se esci non viene salvato. Uscire?"):
        return
    if coda_op and not messagebox.askyesno("Esci", f"{len(coda_op)} modifiche non sono ancora arrivate all'app.\n"
                                                   "Partiranno alla prossima apertura del programma. Uscire?"):
        return
    salva_archivio()
    try:
        if ser and ser.is_open:
            ser.close()
    except Exception:
        pass
    root.destroy()


root.protocol("WM_DELETE_WINDOW", alla_chiusura)
avvio()
root.mainloop()

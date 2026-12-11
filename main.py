# -*- coding: utf-8 -*-
"""
GARA SCARICHI - REVVED UP REBELS - V2.0

Programma per PC della gara scarichi, unito alla parte staff dell'app Revved Up Rebels.
- Senza collegamento funziona da solo, come la 1.7 (dati salvati sul PC).
- Con il link dello staff dell'app lavora sul foglio Google dell'evento:
    chiave GARA      -> solo la gara scarichi (dB, numero di gara, categoria)
    chiave INGRESSO  -> solo gli ingressi (entrati, donazioni, iscrizioni al cancello)
    chiave ADMIN     -> tutto, compresa la gestione degli eventi
- Se manca internet continua a funzionare: le modifiche restano in coda e partono appena torna la rete.
"""
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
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
import ctypes
import urllib.parse
import webbrowser
import requests
from PIL import Image, ImageTk

# ============================================================
#  VERSIONE E AGGIORNAMENTI
# ============================================================
VERSIONE_CORRENTE = "2.0"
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
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("gara.scarichi.professional.v20")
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


# ============================================================
#  DATI
# ============================================================
config = leggi_json(FILE_CONFIG, {})
config.setdefault("conn", None)
config.setdefault("evento", "")
config.setdefault("porta", "COM3")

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
         "alim": "", "stato": ""}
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
#  FINESTRA PRINCIPALE
# ============================================================
root = tk.Tk()
root.title(f"GESTIONE GARA SCARICHI - REVVED UP REBELS - V{VERSIONE_CORRENTE}")
root.geometry("1240x780")
root.minsize(1000, 650)
root.configure(bg="#1C1C1E")

if os.path.exists(percorso_icona):
    try:
        root.iconbitmap(percorso_icona)
    except Exception as e:
        print("Errore caricamento icona .ico:", e)

style = ttk.Style()
style.theme_use("clam")
style.configure("TLabel", background="#1C1C1E", foreground="white", font=("Arial", 11))
style.configure("TFrame", background="#1C1C1E")
style.configure("TNotebook", background="#1C1C1E", borderwidth=0)
style.configure("TNotebook.Tab", background="#3A3A3C", foreground="white", font=("Arial", 11, "bold"), padding=(14, 6))
style.map("TNotebook.Tab", background=[("selected", "#FF9500")], foreground=[("selected", "white")])
style.configure("Treeview", background="#2C2C2E", foreground="white", fieldbackground="#2C2C2E", rowheight=26, font=("Arial", 11))
style.configure("Treeview.Heading", background="#3A3A3C", foreground="white", font=("Arial", 10, "bold"))
style.map("Treeview", background=[("selected", "#007AFF")])
style.configure("Custom.Horizontal.TProgressbar", background="#FFCC00", troughcolor="#2C2C2E", thickness=15)
style.configure("Pubblico.Horizontal.TProgressbar", background="#34C759", troughcolor="#1C1C1E", thickness=30)


def bottone(parent, testo, colore, comando, **kw):
    opz = dict(text=testo, bg=colore, fg="white", font=("Arial", 10, "bold"), activebackground=colore,
               activeforeground="white", relief=tk.FLAT, padx=10, pady=4, command=comando, cursor="hand2")
    opz.update(kw)
    return tk.Button(parent, **opz)


# ---------------- BARRA IN ALTO ----------------
frame_top = tk.Frame(root, bg="#2C2C2E")
frame_top.pack(fill=tk.X, padx=10, pady=(8, 4))

bottone(frame_top, "⚙️ IMPOSTAZIONI", "#4A4A4C", lambda: apri_finestra_impostazioni()).pack(side=tk.LEFT, padx=(10, 8), pady=10)

canvas_spia = tk.Canvas(frame_top, width=18, height=18, bg="#2C2C2E", highlightthickness=0)
canvas_spia.pack(side=tk.LEFT, padx=(4, 2))
disegno_spia = canvas_spia.create_oval(2, 2, 16, 16, fill="#FF3B30", outline="#9A1F18", width=2)
lbl_status = tk.Label(frame_top, text="FONOMETRO OFF", bg="#2C2C2E", fg="#FF3B30", font=("Arial", 10, "bold"))
lbl_status.pack(side=tk.LEFT, padx=(0, 12))

canvas_app = tk.Canvas(frame_top, width=18, height=18, bg="#2C2C2E", highlightthickness=0)
canvas_app.pack(side=tk.LEFT, padx=(4, 2))
disegno_app = canvas_app.create_oval(2, 2, 16, 16, fill="#8E8E93", outline="#555", width=2)
lbl_app = tk.Label(frame_top, text="SOLO PC", bg="#2C2C2E", fg="#8E8E93", font=("Arial", 10, "bold"))
lbl_app.pack(side=tk.LEFT, padx=(0, 12))

tk.Label(frame_top, text="EVENTO:", bg="#2C2C2E", fg="#8E8E93", font=("Arial", 10, "bold")).pack(side=tk.LEFT)
combo_evento = ttk.Combobox(frame_top, state="readonly", font=("Arial", 10), width=30)
combo_evento.pack(side=tk.LEFT, padx=6)

btn_show = bottone(frame_top, "🖥️ APRI TABELLONE PUBBLICO", "#673AB7", lambda: apri_tabellone_pubblico())
btn_podio_principale = bottone(frame_top, "🏆 MOSTRA PODIO FINALE", "#FF9500", lambda: azione_podio_principale())

notebook_main = ttk.Notebook(root)
notebook_main.pack(fill=tk.BOTH, expand=True, padx=10, pady=(4, 10))

# ============================================================
#  SCHEDA GARA
# ============================================================
tab_gara = tk.Frame(notebook_main, bg="#1C1C1E")

frame_sinistra = tk.Frame(tab_gara, bg="#1C1C1E", width=470)
frame_sinistra.pack(side=tk.LEFT, fill=tk.BOTH, padx=5, pady=5)
frame_sinistra.pack_propagate(False)

box_prova = tk.Frame(frame_sinistra, bg="#000000", pady=10, padx=15, bd=1, relief=tk.SOLID)
box_prova.pack(fill=tk.BOTH, expand=True, pady=5)

lbl_pilota_attivo = tk.Label(box_prova, text="NESSUN PILOTA IN PIAZZOLA", bg="#000000", fg="white", font=("Arial", 12, "bold"))
lbl_pilota_attivo.pack(pady=(5, 2))

combo_piloti_prova = ttk.Combobox(box_prova, state="readonly", font=("Arial", 11))
combo_piloti_prova.pack(fill=tk.X, pady=(0, 8))
ids_combo_piloti = []

lbl_db_live = tk.Label(box_prova, text="--.-", bg="#000000", fg="#34C759", font=("Arial", 65, "bold"))
lbl_db_live.pack(pady=2)

pbar_operatore = ttk.Progressbar(box_prova, style="Custom.Horizontal.TProgressbar", orient="horizontal", mode="determinate", maximum=MAX_BARRA)
pbar_operatore.pack(fill=tk.X, padx=10, pady=2)

lbl_db_max = tk.Label(box_prova, text="0.0 dB", bg="#000000", fg="#FFCC00", font=("Arial", 24, "bold"))
lbl_db_max.pack(pady=4)

btn_start_prova = bottone(box_prova, "START MISURAZIONE", "#34C759", lambda: gestione_prova(), font=("Arial", 12, "bold"))
btn_start_prova.pack(fill=tk.X, pady=4)

btn_annulla_lancio = bottone(box_prova, "⚠️ ANNULLA / RESETTA LANCIO", "#FF9500", lambda: annulla_lancio_corrente(), font=("Arial", 11, "bold"))
btn_annulla_lancio.pack(fill=tk.X, pady=2)

box_speaker = tk.LabelFrame(frame_sinistra, text=" 📢 MONITOR SPEAKER - RECORD ASSOLUTO ", bg="#1C1C1E", fg="#FFCC00",
                            font=("Arial", 10, "bold"), padx=15, pady=10)
box_speaker.pack(fill=tk.X, side=tk.BOTTOM, pady=10)
lbl_rec_assoluto_val = tk.Label(box_speaker, text="--.- dB", bg="#1C1C1E", fg="#FF3B30", font=("Arial", 28, "bold"))
lbl_rec_assoluto_val.pack(side=tk.RIGHT, padx=10)
lbl_rec_assoluto_info = tk.Label(box_speaker, text="Nessun lancio registrato", bg="#1C1C1E", fg="white",
                                 font=("Arial", 11, "italic"), justify=tk.LEFT)
lbl_rec_assoluto_info.pack(side=tk.LEFT, fill=tk.X, expand=True)

frame_destra = tk.Frame(tab_gara, bg="#2C2C2E", bd=2, relief=tk.SUNKEN)
frame_destra.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=5, pady=5)

# tendina classifica per categoria
frame_container_tendina = tk.Frame(frame_destra, bg="#2C2C2E")
frame_container_tendina.pack(fill=tk.X, padx=10, pady=(10, 5))
tendina_visibile = True


def toggle_tendina():
    global tendina_visibile
    if tendina_visibile:
        content_tendina_frame.pack_forget()
        btn_toggle_tendina.config(text="▶ APRI CLASSIFICA PER CATEGORIA")
    else:
        content_tendina_frame.pack(fill=tk.X, pady=5)
        btn_toggle_tendina.config(text="▼ CHIUDI CLASSIFICA PER CATEGORIA")
    tendina_visibile = not tendina_visibile


btn_toggle_tendina = tk.Button(frame_container_tendina, text="▼ CHIUDI CLASSIFICA PER CATEGORIA", bg="#3A3A3C", fg="#FFCC00",
                               font=("Arial", 10, "bold"), anchor="w", padx=10, pady=5, relief=tk.FLAT, command=toggle_tendina)
btn_toggle_tendina.pack(fill=tk.X)
content_tendina_frame = tk.Frame(frame_container_tendina, bg="#2C2C2E", bd=1, relief=tk.SOLID, padx=5, pady=5)
content_tendina_frame.pack(fill=tk.X, pady=5)
categoria_tendina_var = tk.StringVar(value=NOME_CAT["Benzina"])
combo_tendina_cat = ttk.Combobox(content_tendina_frame, textvariable=categoria_tendina_var,
                                 values=[NOME_CAT[c] for c in CATEGORIE], state="readonly", font=("Arial", 10))
combo_tendina_cat.pack(fill=tk.X, padx=5, pady=5)
tree_tendina_top3 = ttk.Treeview(content_tendina_frame, columns=("Pos", "Pilota", "dB"), show="headings", height=4)
for c, t, w in (("Pos", "POS", 50), ("Pilota", "PILOTA", 240), ("dB", "RECORD", 100)):
    tree_tendina_top3.heading(c, text=t)
    tree_tendina_top3.column(c, width=w, anchor=tk.W if c == "Pilota" else tk.CENTER)
tree_tendina_top3.pack(fill=tk.X, padx=5, pady=(0, 5))

notebook_cat = ttk.Notebook(frame_destra)
notebook_cat.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)


def crea_tabella_categoria(parent):
    frame = ttk.Frame(parent)
    tree = ttk.Treeview(frame, columns=("Num", "Pilota", "Auto", "dB"), show="headings", height=10)
    for c, t, w, a in (("Num", "N°", 50, tk.CENTER), ("Pilota", "PILOTA", 170, tk.W),
                       ("Auto", "AUTO / TARGA", 190, tk.W), ("dB", "MAX RECORD", 100, tk.CENTER)):
        tree.heading(c, text=t)
        tree.column(c, width=w, anchor=a)
    sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    sb.pack(side=tk.RIGHT, fill=tk.Y)
    tree.tag_configure("vuoto", foreground="#8E8E93")
    return frame, tree


alberi_cat = {}
for cat in CATEGORIE + [""]:
    fr, tr = crea_tabella_categoria(notebook_cat)
    notebook_cat.add(fr, text=f"  {NOME_CAT[cat].upper()}  ")
    alberi_cat[cat] = tr

frame_comandi_classifica = tk.Frame(frame_destra, bg="#2C2C2E")
frame_comandi_classifica.pack(fill=tk.X, padx=10, pady=10)
btn_aggiungi_pilota = bottone(frame_comandi_classifica, "📝 AGGIUNGI PILOTA", "#34C759", lambda: apri_finestra_registrazione(True))
btn_modifica = bottone(frame_comandi_classifica, "✏️ MODIFICA dB", "#007AFF", lambda: modifica_db_manuale())
btn_categoria = bottone(frame_comandi_classifica, "⛽ CATEGORIA", "#5856D6", lambda: cambia_categoria())
btn_numero = bottone(frame_comandi_classifica, "#️⃣ N° GARA", "#5856D6", lambda: cambia_numero_gara())
btn_togli_gara = bottone(frame_comandi_classifica, "❌ TOGLI DALLA GARA", "#FF3B30", lambda: togli_dalla_gara())

# ============================================================
#  SCHEDA INGRESSI
# ============================================================
tab_ingressi = tk.Frame(notebook_main, bg="#1C1C1E")
frame_ing_top = tk.Frame(tab_ingressi, bg="#1C1C1E")
frame_ing_top.pack(fill=tk.X, padx=10, pady=10)
tk.Label(frame_ing_top, text="🔎 Cerca:", bg="#1C1C1E", fg="white", font=("Arial", 11, "bold")).pack(side=tk.LEFT)
cerca_var = tk.StringVar()
entry_cerca = tk.Entry(frame_ing_top, textvariable=cerca_var, font=("Arial", 13), width=28)
entry_cerca.pack(side=tk.LEFT, padx=8)
bottone(frame_ing_top, "✖", "#4A4A4C", lambda: (cerca_var.set(""), entry_cerca.focus_set())).pack(side=tk.LEFT)
lbl_conteggi = tk.Label(frame_ing_top, text="", bg="#1C1C1E", fg="#FFCC00", font=("Arial", 12, "bold"))
lbl_conteggi.pack(side=tk.RIGHT, padx=10)

frame_ing_lista = tk.Frame(tab_ingressi, bg="#1C1C1E")
frame_ing_lista.pack(fill=tk.BOTH, expand=True, padx=10)
tree_ingressi = ttk.Treeview(frame_ing_lista, columns=("Nome", "Auto", "Targa", "Entrato", "Pagato", "Scarichi", "Stato"),
                             show="headings")
for c, t, w, a in (("Nome", "NOME", 220, tk.W), ("Auto", "AUTO", 200, tk.W), ("Targa", "TARGA", 110, tk.CENTER),
                   ("Entrato", "ENTRATO", 110, tk.CENTER), ("Pagato", "DONAZIONE", 110, tk.CENTER),
                   ("Scarichi", "GARA SCARICHI", 120, tk.CENTER), ("Stato", "STATO", 140, tk.CENTER)):
    tree_ingressi.heading(c, text=t)
    tree_ingressi.column(c, width=w, anchor=a)
sb_ing = ttk.Scrollbar(frame_ing_lista, orient="vertical", command=tree_ingressi.yview)
tree_ingressi.configure(yscrollcommand=sb_ing.set)
tree_ingressi.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
sb_ing.pack(side=tk.RIGHT, fill=tk.Y)
tree_ingressi.tag_configure("dentro", foreground="#34C759")
tree_ingressi.tag_configure("fuori", foreground="#8E8E93")

frame_ing_cmd = tk.Frame(tab_ingressi, bg="#1C1C1E")
frame_ing_cmd.pack(fill=tk.X, padx=10, pady=10)
bottone(frame_ing_cmd, "✅ ENTRATO SÌ/NO", "#34C759", lambda: toggle_ingresso("entrato"), font=("Arial", 11, "bold"), pady=8).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
bottone(frame_ing_cmd, "💶 DONAZIONE SÌ/NO", "#007AFF", lambda: toggle_ingresso("pagato"), font=("Arial", 11, "bold"), pady=8).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
bottone(frame_ing_cmd, "🔊 GARA SCARICHI SÌ/NO", "#FF9500", lambda: toggle_ingresso("scarichi"), font=("Arial", 11, "bold"), pady=8).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
bottone(frame_ing_cmd, "➕ ISCRIVI AL CANCELLO", "#5856D6", lambda: apri_finestra_registrazione(False), font=("Arial", 11, "bold"), pady=8).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
tk.Label(tab_ingressi, text="Doppio clic su una persona = segna entrato / non entrato", bg="#1C1C1E", fg="#8E8E93",
         font=("Arial", 9, "italic")).pack(pady=(0, 6))

# ============================================================
#  SCHEDA EVENTI (solo amministratore)
# ============================================================
tab_eventi = tk.Frame(notebook_main, bg="#1C1C1E")
frame_ev_lista = tk.Frame(tab_eventi, bg="#1C1C1E")
frame_ev_lista.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=10, pady=10)
tree_eventi = ttk.Treeview(frame_ev_lista, columns=("Nome", "Data", "Iscritti", "Stato"), show="headings")
for c, t, w, a in (("Nome", "EVENTO", 260, tk.W), ("Data", "DATA", 100, tk.CENTER),
                   ("Iscritti", "ISCRITTI", 80, tk.CENTER), ("Stato", "ISCRIZIONI", 140, tk.CENTER)):
    tree_eventi.heading(c, text=t)
    tree_eventi.column(c, width=w, anchor=a)
tree_eventi.pack(fill=tk.BOTH, expand=True)
tree_eventi.tag_configure("arch", foreground="#8E8E93")
frame_ev_btn = tk.Frame(frame_ev_lista, bg="#1C1C1E")
frame_ev_btn.pack(fill=tk.X, pady=8)
bottone(frame_ev_btn, "➕ NUOVO EVENTO", "#34C759", lambda: nuovo_evento()).pack(side=tk.LEFT, padx=3)
bottone(frame_ev_btn, "▶ LAVORA SU QUESTO EVENTO", "#FF9500", lambda: usa_evento_selezionato()).pack(side=tk.LEFT, padx=3)

frame_ev_form = tk.LabelFrame(tab_eventi, text=" ✏️ DATI EVENTO ", bg="#2C2C2E", fg="#FFCC00", font=("Arial", 11, "bold"), padx=15, pady=10)
frame_ev_form.pack(side=tk.RIGHT, fill=tk.Y, padx=10, pady=10)
ev_campi = {}


def riga_form(etichetta, chiave, larghezza=32, nota=""):
    tk.Label(frame_ev_form, text=etichetta, bg="#2C2C2E", fg="white", font=("Arial", 10, "bold")).pack(anchor=tk.W, pady=(6, 1))
    e = tk.Entry(frame_ev_form, font=("Arial", 11), width=larghezza)
    e.pack(anchor=tk.W, fill=tk.X)
    if nota:
        tk.Label(frame_ev_form, text=nota, bg="#2C2C2E", fg="#8E8E93", font=("Arial", 8, "italic")).pack(anchor=tk.W)
    ev_campi[chiave] = e


riga_form("Nome", "nome")
riga_form("Data", "data", nota="formato AAAA-MM-GG, es. 2026-12-20")
riga_form("Ora", "ora", nota="es. dalle 17:00")
riga_form("Luogo", "luogo")
tk.Label(frame_ev_form, text="Ingresso", bg="#2C2C2E", fg="white", font=("Arial", 10, "bold")).pack(anchor=tk.W, pady=(6, 1))
ev_pag = ttk.Combobox(frame_ev_form, state="readonly", values=["gratis", "donazione", "quota"], font=("Arial", 10))
ev_pag.pack(anchor=tk.W, fill=tk.X)
riga_form("Donazione ingresso (€)", "prezzo", 10)
riga_form("Donazione gara scarichi (€)", "prezzoScarichi", 10)
riga_form("Posti massimi (0 = senza limite)", "maxIscritti", 10)
ev_aperte = tk.BooleanVar()
ev_archiviato = tk.BooleanVar()
tk.Checkbutton(frame_ev_form, text="Iscrizioni aperte", variable=ev_aperte, bg="#2C2C2E", fg="white", selectcolor="#1C1C1E",
               activebackground="#2C2C2E", activeforeground="white", font=("Arial", 10, "bold")).pack(anchor=tk.W, pady=(8, 0))
tk.Checkbutton(frame_ev_form, text="Archiviato (evento passato)", variable=ev_archiviato, bg="#2C2C2E", fg="white", selectcolor="#1C1C1E",
               activebackground="#2C2C2E", activeforeground="white", font=("Arial", 10, "bold")).pack(anchor=tk.W)
tk.Label(frame_ev_form, text="Classifica gara sull'app", bg="#2C2C2E", fg="white", font=("Arial", 10, "bold")).pack(anchor=tk.W, pady=(8, 1))
ev_classifica = tk.StringVar(value="off")
fr_cl = tk.Frame(frame_ev_form, bg="#2C2C2E")
fr_cl.pack(anchor=tk.W)
for val, txt in (("off", "Nascosta"), ("live", "LIVE"), ("fine", "Risultati finali")):
    tk.Radiobutton(fr_cl, text=txt, value=val, variable=ev_classifica, bg="#2C2C2E", fg="white", selectcolor="#1C1C1E",
                   activebackground="#2C2C2E", activeforeground="white", font=("Arial", 10)).pack(side=tk.LEFT)
btn_salva_evento = bottone(frame_ev_form, "💾 SALVA EVENTO", "#007AFF", lambda: salva_evento_form(), font=("Arial", 11, "bold"), pady=8)
btn_salva_evento.pack(fill=tk.X, pady=(14, 0))
evento_in_modifica = None


# ============================================================
#  AGGIORNAMENTO GRAFICA
# ============================================================
def reimposta_schede():
    """La chiave decide cosa si vede."""
    schede = {"admin": [(tab_gara, "  🔊 GARA SCARICHI  "), (tab_ingressi, "  🚗 INGRESSI  "), (tab_eventi, "  📅 EVENTI  ")],
              "gara": [(tab_gara, "  🔊 GARA SCARICHI  ")],
              "ingresso": [(tab_ingressi, "  🚗 INGRESSI  ")],
              "locale": [(tab_gara, "  🔊 GARA SCARICHI  "), (tab_ingressi, "  🚗 INGRESSI  ")]}.get(ruolo, [])
    attuali = list(notebook_main.tabs())
    volute = [str(t) for t, _ in schede]
    if attuali == volute:
        return
    for t in attuali:
        notebook_main.forget(t)
    for t, testo in schede:
        notebook_main.add(t, text=testo)
    # bottoni della gara secondo i permessi
    for b in (btn_aggiungi_pilota, btn_modifica, btn_categoria, btn_numero, btn_togli_gara):
        b.pack_forget()
    if ruolo in ("admin", "locale"):
        btn_aggiungi_pilota.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
    for b in (btn_modifica, btn_categoria, btn_numero):
        b.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
    if ruolo in ("admin", "locale"):
        btn_togli_gara.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)


_ultima_spia = [None]


def aggiorna_spia_app():
    n = len(coda_op)
    if stato_rete == "locale":
        colore, testo = "#8E8E93", "SOLO PC"
    elif stato_rete == "chiave":
        colore, testo = "#FF3B30", "CHIAVE NON VALIDA"
    elif stato_rete == "offline":
        colore, testo = "#FF3B30", f"APP OFFLINE ({n} in attesa)" if n else "APP OFFLINE"
    elif n:
        colore, testo = "#FFCC00", f"INVIO... ({n})"
    else:
        etichetta = {"admin": "ADMIN", "gara": "GARA", "ingresso": "INGRESSI"}.get(ruolo, "")
        colore, testo = "#34C759", f"APP OK · {etichetta}"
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
    lbl_pilota_attivo.config(text="NESSUN PILOTA IN PIAZZOLA")
    lbl_db_max.config(text="0.0 dB", fg="#FFCC00")
    aggiorna_tutto()
    sync.sveglia(lista=True)


def ricostruisci_albero(tree, elementi):
    """Ricostruisce una tabella senza perdere la persona selezionata."""
    sel = tree.selection()
    vista = tree.yview()[0]
    tree.delete(*tree.get_children())
    for iid, valori, tag in elementi:
        tree.insert("", tk.END, iid=iid, values=valori, tags=(tag,) if tag else ())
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
    # conteggio sulle linguette
    for i, cat in enumerate(CATEGORIE + [""]):
        n = len(alberi_cat[cat].get_children())
        notebook_cat.tab(i, text=f"  {NOME_CAT[cat].upper()} ({n})  ")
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
        medaglia = {1: "🥇", 2: "🥈", 3: "🥉"}.get(pos, f"{pos}°")
        el.append((r["id"], (medaglia, nome_pilota(r), fmt_db(d)), ""))
        pos += 1
    ricostruisci_albero(tree_tendina_top3, el)


combo_tendina_cat.bind("<<ComboboxSelected>>", aggiorna_tendina_principale)


def aggiorna_record_assoluto_speaker():
    misurati = [r for r in piloti_gara() if num_db(r.get("db"))]
    if not misurati:
        lbl_rec_assoluto_info.config(text="Nessun lancio registrato" if piloti_gara() else "Nessun pilota in gara", fg="#8E8E93")
        lbl_rec_assoluto_val.config(text="--.- dB")
        return
    top = max(misurati, key=lambda r: num_db(r.get("db")))
    cat = NOME_CAT.get(alim_norm(top.get("alim")), "")
    lbl_rec_assoluto_info.config(text=f"{nome_pilota(top)}\n[{top.get('auto') or top.get('targa')}] - {cat}", fg="#34C759")
    lbl_rec_assoluto_val.config(text=fmt_db(num_db(top.get("db"))))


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
                  f"✅ {r.get('ora', '')}".strip() if r.get("entrato") else "—",
                  "💶 SÌ" if r.get("pagato") else "—",
                  "🔊 SÌ" if r.get("scarichi") else "—", st)
        tag = "fuori" if stato in STATI_FUORI_GARA else ("dentro" if r.get("entrato") else "")
        el.append((r["id"], valori, tag))
    ricostruisci_albero(tree_ingressi, el)
    valide = [r for r in righe.values() if str(r.get("stato", "")) not in STATI_FUORI_GARA]
    lbl_conteggi.config(text=f"Iscritti {len(valide)}  ·  Entrati {sum(1 for r in valide if r.get('entrato'))}  ·  "
                             f"Donazioni {sum(1 for r in valide if r.get('pagato'))}  ·  Gara {sum(1 for r in valide if r.get('scarichi'))}")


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
    aggiorna_spia_app()
    salva_file_locali()


# ============================================================
#  FILE SUL PC (classifica, backup, testo per i social)
# ============================================================
def salva_file_locali():
    try:
        righe_csv = ["Nome Pilota,Targa/Modello,Categoria,Massimo dB"]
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
        lbl_pilota_attivo.config(text=f"IN PROVA: {nome_pilota(r)} [{r.get('auto') or r.get('targa')}]")
        lbl_db_max.config(text="0.0 dB", fg="#FFCC00")
        lbl_db_live.config(text="0.0")
        pbar_operatore["value"] = 0
        while not seriale_queue.empty():
            seriale_queue.get_nowait()
        if ser and ser.is_open:
            try:
                ser.reset_input_buffer()
            except Exception:
                pass
        else:
            messagebox.showwarning("Fonometro", "Il fonometro non è collegato: la misurazione parte, ma non arriveranno valori.\n"
                                                "Collegalo da ⚙️ IMPOSTAZIONI.")
        running = True
        combo_piloti_prova.config(state="disabled")
        btn_start_prova.config(text="STOP E SALVA LANCIO", bg="#FF3B30", activebackground="#FF3B30")
        aggiorna_grafica_lancio_corrente(0.0)
    else:
        running = False
        combo_piloti_prova.config(state="readonly")
        btn_start_prova.config(text="START MISURAZIONE", bg="#34C759", activebackground="#34C759")
        lbl_db_live.config(text="--.-")
        tabellone_attesa()
        r = righe.get(pilota_corrente)
        if r is not None:
            attuale = num_db(r.get("db")) or 0.0
            if max_db_sessione > attuale:
                imposta(pilota_corrente, "db", f"{max_db_sessione:.1f}")
                avviso = ""
                if not alim_norm(r.get("alim")):
                    avviso = "\n\n⚠️ Il pilota è SENZA CATEGORIA: non entra nel podio.\nAssegnala con ⛽ CATEGORIA."
                messagebox.showinfo("Nuovo Record!", f"Record di {nome_pilota(r)}: {max_db_sessione:.1f} dB!{avviso}")
        lbl_pilota_attivo.config(text="NESSUN PILOTA IN PIAZZOLA")


def aggiorna_grafica_lancio_corrente(valore_db):
    lbl_db_max.config(text=f"{valore_db:.1f} dB", fg="#FF3B30" if valore_db >= SOGLIA_ARANCIO else "#FFCC00")
    if not tabellone_aperto() or podio_attivo or not pilota_corrente or pilota_corrente not in righe:
        return
    lbl_pubblico_pilota.config(text=f"IN PIAZZOLA:\n{nome_pilota(righe[pilota_corrente])}")
    lbl_pubblico_db.config(text=f"{valore_db:.1f} dB")
    pbar_pubblico["value"] = valore_db
    if valore_db >= SOGLIA_ROSSO:
        sf, fp, fd = "#FF3B30", "#FFFFFF", "#FFFFFF"
    elif valore_db >= SOGLIA_ARANCIO:
        sf, fp, fd = "#FF9500", "#FFFFFF", "#FFFFFF"
    else:
        sf, fp, fd = "#000000", "#34C759", "#FFCC00"
    frame_live_pubblico.configure(bg=sf)
    lbl_pubblico_db.configure(bg=sf, fg=fd)
    lbl_pubblico_pilota.configure(bg=sf, fg=fp)


def annulla_lancio_corrente():
    global max_db_sessione
    if not pilota_corrente or pilota_corrente not in righe:
        messagebox.showwarning("Nessun Lancio", "Non c'è nessun pilota in piazzola da annullare!")
        return
    r = righe[pilota_corrente]
    if running:
        if not messagebox.askyesno("Annulla Lancio", f"Azzero il lancio in corso di {nome_pilota(r)}?"):
            return
    else:
        if not messagebox.askyesno("Annulla Lancio", f"Cancello il record di {nome_pilota(r)} ({fmt_db(num_db(r.get('db')))})?\n"
                                                     "Il pilota potrà ripetere la prova."):
            return
        imposta(pilota_corrente, "db", "")
    max_db_sessione = 0.0
    lbl_db_live.config(text="0.0" if running else "--.-")
    pbar_operatore["value"] = 0
    aggiorna_grafica_lancio_corrente(0.0)
    messagebox.showinfo("Annullato", "Lancio azzerato! Il pilota può ripetere la prova.")


def id_selezionato_classifica():
    tree = alberi_cat[(CATEGORIE + [""])[notebook_cat.index(notebook_cat.select())]]
    sel = tree.selection()
    if not sel or sel[0] not in righe:
        messagebox.showwarning("Seleziona Pilota", "Clicca su un pilota nella classifica a destra.")
        return None
    return sel[0]


def modifica_db_manuale():
    id_ = id_selezionato_classifica()
    if not id_:
        return
    r = righe[id_]
    nuovo = simpledialog.askfloat("Correzione Manuale", f"Record dB per {nome_pilota(r)}:\n(0 = cancella il record)",
                                  initialvalue=num_db(r.get("db")) or 0.0, minvalue=0.0, maxvalue=180.0, parent=root)
    if nuovo is None:
        return
    imposta(id_, "db", "" if nuovo == 0 else f"{nuovo:.1f}")


def cambia_categoria():
    id_ = id_selezionato_classifica()
    if not id_:
        return
    r = righe[id_]
    win = tk.Toplevel(root)
    win.title("Categoria")
    win.configure(bg="#2C2C2E")
    win.resizable(False, False)
    win.transient(root)
    win.grab_set()
    tk.Label(win, text=f"Categoria di {nome_pilota(r)}", bg="#2C2C2E", fg="#FFCC00", font=("Arial", 12, "bold")).pack(padx=20, pady=(15, 10))
    for cat in CATEGORIE:
        bottone(win, NOME_CAT[cat].upper(), "#FF9500" if alim_norm(r.get("alim")) == cat else "#4A4A4C",
                lambda c=cat: (imposta(id_, "alim", c), win.destroy()), font=("Arial", 11, "bold"), pady=8).pack(fill=tk.X, padx=20, pady=3)
    tk.Label(win, text="", bg="#2C2C2E").pack(pady=4)


def cambia_numero_gara():
    id_ = id_selezionato_classifica()
    if not id_:
        return
    r = righe[id_]
    n = simpledialog.askstring("Numero di gara", f"Numero di gara per {nome_pilota(r)}:", initialvalue=r.get("num", ""), parent=root)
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
            messagebox.showwarning("Seleziona", "Clicca prima su una persona della lista.")
            return
        id_ = sel[0]
    r = righe[id_]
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
    win = tk.Toplevel(root)
    win.title("Registrazione")
    win.configure(bg="#2C2C2E")
    win.resizable(False, False)
    win.transient(root)
    win.grab_set()
    titolo = "📝 NUOVO PILOTA IN GARA" if per_gara else "➕ ISCRIZIONE AL CANCELLO"
    tk.Label(win, text=titolo, bg="#2C2C2E", fg="#FFCC00", font=("Arial", 12, "bold")).pack(pady=(15, 10))
    box = tk.Frame(win, bg="#2C2C2E", padx=20, pady=5)
    box.pack(fill=tk.BOTH, expand=True)
    campi = {}
    for chiave, etichetta in (("nome", "Nome"), ("cognome", "Cognome"), ("auto", "Auto / Modello"), ("targa", "Targa"), ("num", "N° gara (facoltativo)")):
        tk.Label(box, text=etichetta + ":", bg="#2C2C2E", fg="white", font=("Arial", 11, "bold")).pack(anchor=tk.W, pady=(4, 1))
        e = tk.Entry(box, font=("Arial", 12), width=30)
        e.pack(fill=tk.X)
        campi[chiave] = e
    gara_var = tk.BooleanVar(value=per_gara)
    if not per_gara:
        tk.Checkbutton(box, text="Partecipa alla gara scarichi", variable=gara_var, bg="#2C2C2E", fg="white", selectcolor="#1C1C1E",
                       activebackground="#2C2C2E", activeforeground="white", font=("Arial", 10, "bold")).pack(anchor=tk.W, pady=(8, 0))
    entrato_var = tk.BooleanVar(value=True)
    tk.Checkbutton(box, text="Già entrato", variable=entrato_var, bg="#2C2C2E", fg="white", selectcolor="#1C1C1E",
                   activebackground="#2C2C2E", activeforeground="white", font=("Arial", 10, "bold")).pack(anchor=tk.W)
    tk.Label(box, text="Categoria gara:", bg="#2C2C2E", fg="white", font=("Arial", 11, "bold")).pack(anchor=tk.W, pady=(8, 1))
    combo_cat = ttk.Combobox(box, values=[NOME_CAT[c] for c in CATEGORIE], state="readonly", font=("Arial", 11))
    combo_cat.current(0)
    combo_cat.pack(fill=tk.X)
    campi["nome"].focus_set()

    def registra():
        dati = {k: e.get().strip() for k, e in campi.items()}
        dati["targa"] = dati["targa"].upper()
        if not dati["nome"] or not (dati["targa"] or dati["auto"]):
            messagebox.showwarning("Campi Mancanti", "Inserisci almeno il Nome e l'Auto o la Targa!", parent=win)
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

    bottone(box, "➕ AGGIUNGI", "#34C759", registra, font=("Arial", 11, "bold"), pady=8).pack(fill=tk.X, pady=(15, 10))
    win.bind("<Return>", lambda e: registra())


# ============================================================
#  EVENTI (amministratore)
# ============================================================
def evento_da_id(id_):
    return next((e for e in eventi_lista if e.get("id") == id_), None)


def compila_form_evento(e):
    global evento_in_modifica
    evento_in_modifica = e.get("id") if e else None
    frame_ev_form.config(text=" ✏️ DATI EVENTO " if e else " ➕ NUOVO EVENTO ")
    e = e or {}
    for k, w in ev_campi.items():
        w.delete(0, tk.END)
        v = e.get(k, "")
        w.insert(0, "" if v in (None, 0) and k != "nome" else str(v))
    ev_pag.set(e.get("pag", "donazione"))
    ev_aperte.set(not e.get("chiuse", False))
    ev_archiviato.set(bool(e.get("archiviato", False)))
    ev_classifica.set(e.get("classifica", "off"))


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
    conn = dict(config["conn"])
    btn_salva_evento.config(state="disabled", text="SALVO...")

    def finito(j, errore):
        global eventi_lista
        btn_salva_evento.config(state="normal", text="💾 SALVA EVENTO")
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
#  IMPOSTAZIONI: FONOMETRO E COLLEGAMENTO APP
# ============================================================
def aggiorna_spia_stato(connesso, testo_porta=""):
    if connesso:
        canvas_spia.itemconfig(disegno_spia, fill="#34C759", outline="#1E7E34")
        lbl_status.config(text=f"FONOMETRO ({testo_porta})", fg="#34C759")
    else:
        canvas_spia.itemconfig(disegno_spia, fill="#FF3B30", outline="#9A1F18")
        lbl_status.config(text="FONOMETRO OFF", fg="#FF3B30")


def apri_finestra_impostazioni():
    win = tk.Toplevel(root)
    win.title("Impostazioni")
    win.configure(bg="#2C2C2E")
    win.resizable(False, False)
    win.transient(root)
    win.grab_set()

    # --- fonometro ---
    tk.Label(win, text="🔊 FONOMETRO", bg="#2C2C2E", fg="#FFCC00", font=("Arial", 12, "bold")).pack(pady=(15, 6))
    fr = tk.Frame(win, bg="#2C2C2E")
    fr.pack(padx=30)
    tk.Label(fr, text="Porta COM:", bg="#2C2C2E", fg="white", font=("Arial", 11)).pack(side=tk.LEFT, padx=5)
    porte = [p.device for p in serial.tools.list_ports.comports()] or [config.get("porta", "COM3")]
    combo_com = ttk.Combobox(fr, values=porte, state="readonly", font=("Arial", 10), width=10)
    combo_com.pack(side=tk.LEFT, padx=5)
    combo_com.set(config.get("porta") if config.get("porta") in porte else porte[0])
    aperta = bool(ser and ser.is_open)
    btn_com = bottone(win, "DISCONNETTI" if aperta else "CONNETTI", "#FF3B30" if aperta else "#34C759", None,
                      font=("Arial", 11, "bold"), width=18, pady=6)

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
            btn_com.config(text="CONNETTI", bg="#34C759", activebackground="#34C759")
            return
        try:
            ser = serial.Serial(porta, 115200, timeout=1)
            threading.Thread(target=thread_lettura_seriale, args=(ser,), daemon=True).start()
            aggiorna_spia_stato(True, porta)
            btn_com.config(text="DISCONNETTI", bg="#FF3B30", activebackground="#FF3B30")
        except Exception:
            aggiorna_spia_stato(False)
            messagebox.showerror("Errore COM", f"Impossibile accedere alla porta {porta}.", parent=win)

    btn_com.config(command=connessione_com)
    btn_com.pack(pady=10)

    # --- app ---
    ttk.Separator(win).pack(fill=tk.X, padx=20, pady=8)
    tk.Label(win, text="📱 COLLEGAMENTO APP REVVED UP REBELS", bg="#2C2C2E", fg="#FFCC00", font=("Arial", 12, "bold")).pack(pady=(4, 4))
    lbl_info = tk.Label(win, bg="#2C2C2E", fg="white", font=("Arial", 10), justify=tk.LEFT, wraplength=420)
    lbl_info.pack(padx=25)
    entry_link = tk.Entry(win, font=("Arial", 10), width=55)
    fr_btn = tk.Frame(win, bg="#2C2C2E")

    def ridisegna():
        entry_link.pack_forget()
        fr_btn.pack_forget()
        for w in fr_btn.winfo_children():
            w.destroy()
        if collegato():
            etichetta = {"admin": "AMMINISTRATORE (tutto)", "gara": "GARA (solo gara scarichi)",
                         "ingresso": "INGRESSI (solo ingressi)"}.get(ruolo, "in verifica...")
            lbl_info.config(text=f"Collegato. Chiave: {etichetta}\nModifiche in attesa di invio: {len(coda_op)}")
            fr_btn.pack(pady=12)
            bottone(fr_btn, "SCOLLEGA", "#FF3B30", scollega, font=("Arial", 11, "bold"), pady=6).pack(side=tk.LEFT, padx=4)
        else:
            lbl_info.config(text="Incolla il link dello staff dell'app (quello che apri sul telefono).\n"
                                 "La chiave del link decide cosa può fare il programma: GARA, INGRESSI o ADMIN.")
            entry_link.pack(padx=25, pady=6)
            fr_btn.pack(pady=(4, 12))
            bottone(fr_btn, "📋 INCOLLA", "#4A4A4C", incolla, font=("Arial", 11, "bold"), pady=6).pack(side=tk.LEFT, padx=4)
            bottone(fr_btn, "COLLEGA", "#34C759", collega, font=("Arial", 11, "bold"), pady=6).pack(side=tk.LEFT, padx=4)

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
        lbl_info.config(text="Verifico la chiave...")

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
                messagebox.showinfo("Collegamento", "Collegato! I dati della gara fatta solo sul PC restano nel file "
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

    ridisegna()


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
    # valori del fonometro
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
        pbar_operatore["value"] = min(ultimo, MAX_BARRA)
        aggiorna_grafica_lancio_corrente(max_db_sessione)
    # messaggi degli altri thread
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
                messagebox.showerror("Fonometro", "Il fonometro si è scollegato!\nRicollegalo da ⚙️ IMPOSTAZIONI.")
        elif tipo == "aggiornamento":
            if messagebox.askyesno("Aggiornamento Disponibile", f"È disponibile la versione {m[1]}!\n"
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
lbl_pubblico_db = None
pbar_pubblico = None
frame_live_pubblico = None
frame_podio_pubblico = None
podio_attivo = False
fase_podio = 0
vincitori_widgets = {}
logo_originale = None     # immagine del logo caricata una volta sola
logo_angolo_img = None


def tabellone_aperto():
    return bool(finestra_pubblico) and finestra_pubblico.winfo_exists()


def tabellone_attesa():
    if tabellone_aperto() and not podio_attivo:
        lbl_pubblico_pilota.config(text="ATTESA PROVA...", bg="#000000", fg="#8E8E93")
        lbl_pubblico_db.config(text="--.- dB", bg="#000000", fg="#FFCC00")
        frame_live_pubblico.configure(bg="#000000")
        pbar_pubblico["value"] = 0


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
        btn_podio_principale.config(text="🏆 MOSTRA PODIO FINALE", bg="#FF9500", activebackground="#FF9500")
    else:
        podio_attivo = True
        frame_live_pubblico.pack_forget()
        frame_podio_pubblico.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        fase_podio = 0
        costruisci_super_podio_grafico()
        root.bind("<Return>", svela_prossimo_vincitore)
        finestra_pubblico.bind("<Return>", svela_prossimo_vincitore)
        btn_podio_principale.config(text="❌ CHIUDI PODIO", bg="#FF3B30", activebackground="#FF3B30")


def costruisci_super_podio_grafico():
    vincitori_widgets.clear()
    for w in frame_podio_pubblico.winfo_children():
        w.destroy()
    tk.Label(frame_podio_pubblico, text="🏆 VINCITORI ASSOLUTI DI CATEGORIA 🏆", bg="#1C1C1E", fg="#FFCC00",
             font=("Arial", 32, "bold")).pack(pady=(40, 10))
    tk.Label(frame_podio_pubblico, text="premi INVIO per svelare il prossimo", bg="#1C1C1E", fg="#3A3A3C",
             font=("Arial", 11)).pack()
    container = tk.Frame(frame_podio_pubblico, bg="#1C1C1E")
    container.pack(fill=tk.BOTH, expand=True, padx=40, pady=20)
    for cat in CATEGORIE:
        fc = tk.Frame(container, bg="#2C2C2E", bd=3, relief=tk.RAISED, padx=20, pady=30)
        fc.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=20)
        tk.Label(fc, text=NOME_CAT[cat].upper(), bg="#2C2C2E", fg="#8E8E93", font=("Arial", 18, "bold")).pack(pady=(0, 25))
        tk.Label(fc, text="🥇", bg="#2C2C2E", font=("Arial", 70)).pack(pady=10)
        tk.Label(fc, text="1° CLASSIFICATO", bg="#2C2C2E", fg="#FFCC00", font=("Arial", 12, "bold")).pack()
        lista = [r for r in classifica_cat(cat) if num_db(r.get("db"))]
        if lista:
            nome, db = nome_pilota(lista[0]).upper(), fmt_db(num_db(lista[0].get("db")))
            auto = str(lista[0].get("auto", "")).upper()
        else:
            nome, db, auto = "---", "--.- dB", ""
        lbl_nome = tk.Label(fc, text="", bg="#2C2C2E", fg="#34C759", font=("Arial", 24, "bold"), wraplength=340, justify=tk.CENTER)
        lbl_nome.pack(pady=(30, 4))
        lbl_auto = tk.Label(fc, text="", bg="#2C2C2E", fg="#8E8E93", font=("Arial", 14, "bold"), wraplength=340)
        lbl_auto.pack()
        lbl_db = tk.Label(fc, text="", bg="#2C2C2E", fg="#FFFFFF", font=("Arial", 40, "bold"))
        lbl_db.pack(pady=10)
        vincitori_widgets[cat] = (lbl_nome, lbl_auto, lbl_db, nome, auto, db)


def svela_prossimo_vincitore(event=None):
    global fase_podio
    if fase_podio < len(CATEGORIE):
        ln, la, ld, nome, auto, db = vincitori_widgets[CATEGORIE[fase_podio]]
        ln.config(text=nome)
        la.config(text=auto)
        ld.config(text=db)
        fase_podio += 1


def apri_tabellone_pubblico():
    global finestra_pubblico, lbl_pubblico_pilota, lbl_pubblico_db, pbar_pubblico
    global frame_live_pubblico, frame_podio_pubblico, logo_originale
    if tabellone_aperto():
        finestra_pubblico.lift()
        return
    finestra_pubblico = tk.Toplevel(root)
    finestra_pubblico.title("TABELLONE PUBBLICO - REVVED UP REBELS")
    finestra_pubblico.configure(bg="#000000")
    finestra_pubblico.geometry("1280x720+100+100")
    finestra_pubblico.is_fullscreen = False
    finestra_pubblico.geometria_precedente = "1280x720+100+100"
    if os.path.exists(percorso_icona):
        try:
            finestra_pubblico.iconbitmap(percorso_icona)
        except Exception:
            pass

    frame_live_pubblico = tk.Canvas(finestra_pubblico, bg="#000000", highlightthickness=0)
    frame_live_pubblico.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    frame_podio_pubblico = tk.Frame(finestra_pubblico, bg="#1C1C1E")

    lbl_pubblico_pilota = tk.Label(frame_live_pubblico, text="ATTESA PROVA...", bg="#000000", fg="#8E8E93", justify=tk.CENTER)
    lbl_pubblico_db = tk.Label(frame_live_pubblico, text="--.- dB", bg="#000000", fg="#FFCC00")
    pbar_pubblico = ttk.Progressbar(frame_live_pubblico, style="Pubblico.Horizontal.TProgressbar", orient="horizontal",
                                    mode="determinate", maximum=MAX_BARRA)
    ids = {}
    ultima_dim = [None]

    # il logo si legge dal disco una volta sola; al ridimensionamento si rimpicciolisce solo in memoria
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
        lbl_pubblico_pilota.config(font=("Arial", max(14, int(sh * 0.055)), "bold"))
        lbl_pubblico_db.config(font=("Arial", max(30, int(sh * 0.20)), "bold"))
        style.configure("Pubblico.Horizontal.TProgressbar", thickness=max(10, int(sh * 0.04)))
        pbar_pubblico.config(length=int(sw * 0.6))
        for chiave, widget, y in (("pilota", lbl_pubblico_pilota, 0.25), ("db", lbl_pubblico_db, 0.50), ("pbar", pbar_pubblico, 0.82)):
            if chiave in ids:
                frame_live_pubblico.coords(ids[chiave], cx, int(sh * y))
            else:
                ids[chiave] = frame_live_pubblico.create_window(cx, int(sh * y), window=widget, anchor=tk.CENTER)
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
        finestra_pubblico.update_idletasks()
        aggiorna_layout()

    finestra_pubblico.bind("<F11>", toggle_fullscreen)
    finestra_pubblico.bind("<Escape>", lambda e: chiudi_tabellone_pubblico())
    frame_live_pubblico.bind("<Configure>", aggiorna_layout)
    finestra_pubblico.protocol("WM_DELETE_WINDOW", chiudi_tabellone_pubblico)

    btn_show.pack_forget()
    btn_podio_principale.pack(side=tk.RIGHT, padx=10)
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
    btn_show.pack(side=tk.RIGHT, padx=10)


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


btn_show.pack(side=tk.RIGHT, padx=10)


# ============================================================
#  AVVIO
# ============================================================
def importa_dati_vecchi():
    """Prima volta con la 2.0 senza app: i piloti della 1.7 (classifica_raduno.csv) passano nel nuovo archivio."""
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
    aggiorna_tutto()
    sync.start()
    sync.sveglia(lista=True)
    threading.Thread(target=controlla_aggiornamenti, daemon=True).start()
    root.after(25, ciclo_ui)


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

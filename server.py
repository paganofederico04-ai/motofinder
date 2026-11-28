#!/usr/bin/env python3
"""MotoFinder AI - backend. Usa solo la libreria standard di Python 3.9+.

Cosa fa:
- ogni INTERVAL_MIN minuti cerca annunci tramite le fonti configurate
- tiene solo quelli che sembrano moto danneggiate, non funzionanti o da restaurare
- salva tutto in SQLite senza duplicati
- invia un avviso Telegram quando un nuovo annuncio corrisponde a un alert
- espone una API REST per l'app (vedi README.md)
"""
import base64, json, os, re, sqlite3, sys, threading, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.getenv("PORT", "8000"))
INTERVAL = int(os.getenv("INTERVAL_MIN", "15")) * 60
DB = os.getenv("DB_PATH", "motofinder.db")
EBAY_ID, EBAY_SECRET = os.getenv("EBAY_CLIENT_ID"), os.getenv("EBAY_CLIENT_SECRET")
TG_TOKEN, TG_CHAT = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
NTFY_TOPIC = os.getenv("NTFY_TOPIC")
NTFY_SERVER = os.getenv("NTFY_SERVER", "https://ntfy.sh")

KEYWORDS = ["incidentata", "sinistrata", "non funzionante", "non marciante", "motore rotto",
            "da restaurare", "per ricambi", "caduta", "da sistemare", "danni carrozzeria"]

# Parole che rivelano un danno anche quando il venditore non scrive "incidentata"
DAMAGE = [(r"incident|sinistr|caduta|cadut|scivolat", "incidentata"),
          (r"non (funzion|march|parte|si avvia)|non parte|ferma da", "non funzionante"),
          (r"motore (rotto|da rifare|grippato|bloccato)|bielle|grippat", "motore"),
          (r"restaur|da sistemare|da rimettere|ruggine", "da restaurare"),
          (r"ricambi|demolizione", "per ricambi"),
          (r"forcella piegata|telaio|manubrio storto|carena rott|danni", "danni visibili"),
          (r"radiat|senza document", "documenti da verificare")]


def tags(text):
    t = text.lower()
    return [tag for rx, tag in DAMAGE if re.search(rx, t)]


# ---------- database ----------
def sql(query, args=()):
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    try:
        cur = c.execute(query, args)
        c.commit()
        return [dict(r) for r in cur.fetchall()] if cur.description else cur.lastrowid
    finally:
        c.close()


def init_db():
    c = sqlite3.connect(DB)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS listings(id INTEGER PRIMARY KEY, source TEXT, ext_id TEXT, title TEXT,
      price REAL, url TEXT, location TEXT, image TEXT, descr TEXT, tags TEXT, first_seen REAL,
      UNIQUE(source, ext_id));
    CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, name TEXT, marca TEXT, pmax REAL, q TEXT);
    """)
    c.commit(); c.close()


# ---------- fonti ----------
class Mock:
    """Fonte finta per provare tutto senza chiavi. Annunci inventati."""
    name = "mock"

    def fetch(self, kw):
        return [dict(ext_id="m1", title="Yamaha MT-07 2016 incidentata", price=900, url="https://example.com/1",
                     location="Roma", image="", descr="Caduta, forcella piegata, faro rotto. Documenti in regola."),
                dict(ext_id="m2", title="Honda CB 500 F", price=1100, url="https://example.com/2",
                     location="Napoli", image="", descr="Non parte più, ferma da due anni."),
                dict(ext_id="m3", title="Ducati Monster 2018 perfetta", price=5200, url="https://example.com/3",
                     location="Milano", image="", descr="Tagliandata, come nuova.")]


class Ebay:
    """API ufficiale eBay Browse. Servono le chiavi su developer.ebay.com."""
    name = "ebay"
    tok, exp = None, 0

    def token(self):
        if self.tok and time.time() < self.exp:
            return self.tok
        auth = base64.b64encode(f"{EBAY_ID}:{EBAY_SECRET}".encode()).decode()
        data = urllib.parse.urlencode({"grant_type": "client_credentials",
                                       "scope": "https://api.ebay.com/oauth/api_scope"}).encode()
        r = urllib.request.Request("https://api.ebay.com/identity/v1/oauth2/token", data=data,
                                   headers={"Authorization": "Basic " + auth,
                                            "Content-Type": "application/x-www-form-urlencoded"})
        d = json.load(urllib.request.urlopen(r, timeout=20))
        self.tok, self.exp = d["access_token"], time.time() + d["expires_in"] - 60
        return self.tok

    def fetch(self, kw):
        qs = urllib.parse.urlencode({"q": "moto " + kw, "limit": 50, "filter": "itemLocationCountry:IT"})
        r = urllib.request.Request("https://api.ebay.com/buy/browse/v1/item_summary/search?" + qs,
                                   headers={"Authorization": "Bearer " + self.token(),
                                            "X-EBAY-C-MARKETPLACE-ID": "EBAY_IT"})
        items = json.load(urllib.request.urlopen(r, timeout=20)).get("itemSummaries", [])
        return [dict(ext_id=i["itemId"], title=i.get("title", ""),
                     price=float(i.get("price", {}).get("value", 0)), url=i.get("itemWebUrl", ""),
                     location=(i.get("itemLocation") or {}).get("city", ""),
                     image=(i.get("image") or {}).get("imageUrl", ""), descr=i.get("shortDescription", ""))
                for i in items]


# ---------- ricerca e avvisi ----------
SILENT = False  # vero al primo giro, per non inviare centinaia di avvisi sui vecchi annunci


def notify(msg, url=""):
    if SILENT:
        return
    if NTFY_TOPIC:
        h = {"Click": url} if url.startswith("http") else {}
        try:
            urllib.request.urlopen(urllib.request.Request(f"{NTFY_SERVER}/{NTFY_TOPIC}", data=msg.encode("utf-8"),
                                                         headers=h), timeout=15)
        except Exception as e:
            print("ntfy non raggiungibile:", e)
    elif TG_TOKEN and TG_CHAT:
        data = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": msg}).encode()
        try:
            urllib.request.urlopen(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=data, timeout=15)
        except Exception as e:
            print("Telegram non raggiungibile:", e)
    else:
        print("[AVVISO]", msg)


def check_alerts(it):
    text = (it["title"] + " " + it.get("descr", "")).lower()
    for a in sql("SELECT * FROM alerts"):
        if a["marca"] and a["marca"].lower() not in text: continue
        if a["pmax"] and it["price"] > a["pmax"]: continue
        if a["q"] and a["q"].lower() not in text: continue
        notify(f"{a['name'] or 'Alert'}: {it['title']} a {it['price']:.0f} € ({it['location']})\n{it['url']}", it["url"])
        return


def ingest(src, kw):
    n = 0
    for it in src.fetch(kw):
        tg = tags(it["title"] + " " + it.get("descr", ""))
        if not tg or sql("SELECT 1 FROM listings WHERE source=? AND ext_id=?", (src.name, it["ext_id"])):
            continue
        sql("INSERT INTO listings(source,ext_id,title,price,url,location,image,descr,tags,first_seen) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)", (src.name, it["ext_id"], it["title"], it["price"], it["url"],
                                            it["location"], it["image"], it.get("descr", ""), ",".join(tg), time.time()))
        check_alerts(it)
        n += 1
    return n


def worker(src):
    while True:
        total = 0
        for kw in KEYWORDS:
            try:
                total += ingest(src, kw)
            except Exception as e:
                print(f"Errore su '{kw}':", e)
        print(time.strftime("%H:%M"), f"ciclo {src.name}: {total} nuovi annunci")
        time.sleep(INTERVAL)


# ---------- API REST ----------
class H(BaseHTTPRequestHandler):
    def out(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in (("Content-Type", "application/json; charset=utf-8"), ("Access-Control-Allow-Origin", "*"),
                     ("Access-Control-Allow-Methods", "GET,POST,DELETE,OPTIONS"),
                     ("Access-Control-Allow-Headers", "Content-Type")):
            self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)

    def do_OPTIONS(self): self.out({})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = dict(urllib.parse.parse_qsl(u.query))
        if u.path == "/api/listings":
            s, a = "SELECT * FROM listings WHERE 1=1", []
            if p.get("marca"): s += " AND lower(title) LIKE ?"; a.append(f"%{p['marca'].lower()}%")
            if p.get("q"): s += " AND lower(title||' '||descr) LIKE ?"; a.append(f"%{p['q'].lower()}%")
            if p.get("tag"): s += " AND tags LIKE ?"; a.append(f"%{p['tag']}%")
            if p.get("pmin"): s += " AND price>=?"; a.append(float(p["pmin"]))
            if p.get("pmax"): s += " AND price<=?"; a.append(float(p["pmax"]))
            if p.get("new") == "1": s += " AND first_seen>?"; a.append(time.time() - 86400)
            self.out(sql(s + " ORDER BY first_seen DESC LIMIT 200", a))
        elif u.path == "/api/stats":
            self.out({"annunci": sql("SELECT COUNT(*) n FROM listings")[0]["n"],
                      "nuovi_24h": sql("SELECT COUNT(*) n FROM listings WHERE first_seen>?", (time.time() - 86400,))[0]["n"],
                      "alert": sql("SELECT COUNT(*) n FROM alerts")[0]["n"]})
        elif u.path == "/api/alerts":
            self.out(sql("SELECT * FROM alerts"))
        else:
            self.out({"errore": "non trovato"}, 404)

    def do_POST(self):
        if self.path != "/api/alerts": return self.out({"errore": "non trovato"}, 404)
        try:
            d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or "{}")
            i = sql("INSERT INTO alerts(name,marca,pmax,q) VALUES(?,?,?,?)",
                    (d.get("name", ""), d.get("marca", ""), float(d.get("pmax") or 0), d.get("q", "")))
            self.out({"id": i}, 201)
        except (ValueError, json.JSONDecodeError):
            self.out({"errore": "dati non validi"}, 400)

    def do_DELETE(self):
        m = re.fullmatch(r"/api/alerts/(\d+)", self.path)
        if not m: return self.out({"errore": "non trovato"}, 404)
        sql("DELETE FROM alerts WHERE id=?", (int(m.group(1)),)); self.out({"ok": True})

    def log_message(self, *a): pass


def run_once(src):
    """Un solo giro di ricerca, poi esce. Pensato per GitHub Actions (gratis)."""
    global SILENT
    init_db()
    sql("DELETE FROM alerts")
    for a in json.loads(os.getenv("ALERTS") or "[]"):
        sql("INSERT INTO alerts(name,marca,pmax,q) VALUES(?,?,?,?)",
            (a.get("name", ""), a.get("marca", ""), float(a.get("pmax") or 0), a.get("q", "")))
    SILENT = sql("SELECT COUNT(*) n FROM listings")[0]["n"] == 0
    total = 0
    for kw in KEYWORDS:
        try:
            total += ingest(src, kw)
        except Exception as e:
            print(f"Errore su '{kw}':", e)
    print(f"Giro completato: {total} nuovi annunci" + (" (primo giro, nessun avviso inviato)" if SILENT else ""))


if __name__ == "__main__":
    src = Ebay() if EBAY_ID and EBAY_SECRET else Mock()
    if "--once" in sys.argv:
        run_once(src)
        sys.exit(0)
    init_db()
    print(f"Fonte attiva: {src.name} | intervallo: {INTERVAL // 60} min | porta: {PORT}")
    threading.Thread(target=worker, args=(src,), daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()

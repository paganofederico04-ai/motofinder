# MotoFinder AI – backend

Server che cerca annunci di moto danneggiate ogni 15 minuti, li salva senza duplicati e ti avvisa su Telegram.
Usa solo Python 3.9 o successivo: non serve installare nulla.

## Avvio in prova (senza chiavi)

```
python3 server.py
```

Parte con una fonte finta di annunci inventati, per vedere tutto funzionare. Apri `http://localhost:8000/api/stats`.

## Avvio reale con eBay

1. Registrati su developer.ebay.com e crea un'applicazione "Production": ottieni Client ID e Client Secret.
2. Avvia così:

```
export EBAY_CLIENT_ID="..."
export EBAY_CLIENT_SECRET="..."
python3 server.py
```

Con 10 parole chiave ogni 15 minuti si fanno circa 960 chiamate al giorno, sotto il limite standard di eBay.

## Avvisi Telegram (gratuiti)

1. Su Telegram scrivi a @BotFather, crea un bot e copia il token.
2. Scrivi qualcosa al tuo bot, poi apri `https://api.telegram.org/bot<TOKEN>/getUpdates` e copia il `chat id`.
3. Aggiungi `export TELEGRAM_BOT_TOKEN="..."` e `export TELEGRAM_CHAT_ID="..."` prima dell'avvio.

## Avvisi con ntfy (gratis, senza Telegram)

Se non puoi creare un bot Telegram, usa ntfy: nessuna registrazione.

1. Installa l'app **ntfy** (Android, iPhone) oppure apri https://ntfy.sh dal browser.
2. Scegli un nome di canale lungo e impossibile da indovinare, per esempio `motofinder-k7x2q9-roma`. Chi conosce il nome può leggere gli avvisi, quindi non usare nomi semplici.
3. Nell'app premi "+" e iscriviti a quel canale.
4. In GitHub aggiungi il Secret `NTFY_TOPIC` con lo stesso nome. Se `NTFY_TOPIC` c'è, il programma usa ntfy al posto di Telegram.

## Versione a costo zero (senza server a pagamento)

Il server può girare gratis su GitHub Actions, che lo avvia da solo ogni 15 minuti. Non serve tenere acceso nulla.

1. Crea un account gratuito su github.com e un repository **pubblico** (gratis senza limiti di minuti).
2. Carica dentro il contenuto di questa cartella, compresa la cartella nascosta `.github`.
3. In Settings > Secrets and variables > Actions aggiungi come **Secrets**: `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
4. Nella scheda **Variables** aggiungi `ALERTS` con i tuoi alert, per esempio:
   `[{"name":"Yamaha economiche","marca":"yamaha","pmax":1500},{"name":"Honda","marca":"honda"}]`
5. Nella scheda Actions avvia a mano il workflow "MotoFinder" una volta. Il primo giro salva gli annunci già presenti senza avvisarti; dal secondo in poi ricevi solo i nuovi.

Cose da sapere:
- GitHub non garantisce la puntualità: il giro può arrivare con qualche minuto di ritardo.
- In un repository pubblico i giri automatici si spengono dopo 60 giorni senza attività: basta una modifica qualsiasi al repository o riattivarli a mano dalla scheda Actions.
- Non mettere mai chiavi o password nel codice: solo nei Secrets.
- Con un repository privato i minuti gratuiti sono 2.000 al mese: ogni 15 minuti non bastano, scegli ogni 30 minuti (`*/30`).
- Gratis anche in locale: puoi lanciare `python3 server.py` sul tuo computer, ma gli avvisi arrivano solo mentre è acceso.

## Variabili opzionali

`PORT` (8000), `INTERVAL_MIN` (15), `DB_PATH` (motofinder.db).

## API

| Metodo | Percorso | Uso |
|---|---|---|
| GET | `/api/listings` | Elenco annunci. Filtri: `marca`, `q`, `tag`, `pmin`, `pmax`, `new=1` |
| GET | `/api/stats` | Annunci totali, nuovi nelle ultime 24 ore, alert attivi |
| GET | `/api/alerts` | Alert salvati |
| POST | `/api/alerts` | Crea alert: `{"name":"...","marca":"yamaha","pmax":1500,"q":"caduta"}` |
| DELETE | `/api/alerts/<id>` | Elimina un alert |

## Altre fonti

Per Subito, Moto.it e Facebook Marketplace non ho incluso nulla: non hanno API pubbliche e leggerli in automatico viola in genere i loro termini d'uso. Usa gli avvisi che offrono loro e importa i link nell'app. Per aggiungere una fonte autorizzata basta una classe con un metodo `fetch(kw)` come `Ebay` in `server.py`.

## Mettere online (per avere avvisi 24 ore su 24)

Il server deve restare sempre acceso. Un piccolo server cloud (VPS) costa circa 4-6 € al mese. Per avviarlo come servizio usa `systemd` o `docker`; per esporre l'API usa HTTPS (Caddy o nginx) e aggiungi una chiave di accesso prima di renderla pubblica.

## Limiti attuali

- Il riconoscimento dei danni è a parole chiave sul testo, non guarda le foto.
- L'API non ha ancora login: va usata solo in locale o dietro una protezione.

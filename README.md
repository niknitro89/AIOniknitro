# AIOniknitro

Un unico addon Stremio e un unico pannello per le funzioni di **ext-search** e **cataloghiext**. Un solo processo Python gestisce cataloghi, ricerca release, metadati e configurazione.

## Funzioni

- Cataloghi film/serie con tutte le regole di cataloghiext: parole obbligatorie/alternative/escluse, sezioni EXT MOVIES/TV/ALL, qualità, seeders, storico, associazioni TMDB e dieci criteri di ordinamento con anteprima.
- Ricerca release EXT diretta oppure attraverso Torznab; più connessioni Prowlarr, Jackett e altri endpoint Torznab. Indexer selezionabili per ciascun catalogo.
- Filtri ext-search per lingua richiesta/preferita/esclusa, formato, risoluzione, dimensione e seeders; priorità configurabili, deduplicazione per infohash e dettagli di codec/audio/bitrate.
- Ricerca automatica quando apri un titolo da TOP Streaming, AIO Metadata o altri cataloghi Stremio. Per ID IMDb basta installare il manifest; per ID personalizzati puoi collegare un provider meta. **Non importa i cataloghi degli altri addon.**
- Manifest personale, pannello autenticato, dominio HTTPS configurabile e copia negli appunti con fallback HTTP.
- Chiave AllDebrid cifrata e test di connessione, come nella versione sorgente di ext-search. Non genera ancora link debrid e non verifica la cache AllDebrid.
- Riavvio Docker automatico, tentativi di aggiornamento dopo 1–5 minuti e controllo locale di salute del processo.

## Installazione

```sh
git clone https://github.com/niknitro89/AIOniknitro.git
cd AIOniknitro
python3 setup.py
docker compose --profile direct up -d --build
```

Apri `http://IP_DEL_SERVER:7020`. La password amministratore è nel file `.env` creato dal setup. Minimo 16 caratteri. Salva TMDB in **Connessioni**, configura **Indexer** e **Filtri release**, poi copia il manifest dalla pagina **Stremio**.

Se hai già FlareSolverr sullo Zima, usa `python3 setup.py --zima` e `docker compose -f compose.yaml -f compose.zima.yaml up -d --build`. Questa modalità riutilizza il container esistente, senza avviarne un altro. Il setup non sovrascrive un `.env` esistente.

Per avere l'app gestibile dalla dashboard, importa `zimaos/compose.yaml` e personalizza password, porta, rete e percorsi prima dell'avvio. L'immagine GHCR viene costruita dal workflow della repository; se non è disponibile o non è pubblica, costruisci localmente con il comando precedente.

## Prowlarr e altri siti

In **Indexer**, aggiungi una connessione Prowlarr con indirizzo base e API key. Salva e premi **Leggi indexer salvati**. Indica gli ID desiderati; lasciando vuoto vengono usati tutti gli indexer torrent abilitati per la ricerca release. Per selezionare un indexer nei cataloghi, inserisci esplicitamente il suo ID.

I siti e le loro credenziali si configurano nel Prowlarr esistente. AIOniknitro interroga la sua API e non avvia una seconda copia di Prowlarr. In alternativa aggiungi direttamente uno o più endpoint Torznab/Jackett completi. Puoi riutilizzare anche il proxy Torznab EXT di ext-search; disattiva EXT diretto se vuoi evitare richieste duplicate.

## Titoli aperti da altri addon

I cataloghi esterni restano installati in Stremio. AIOniknitro espone `stream` per film e serie: un ID IMDb come `tt1234567`, oppure `tt1234567:1:2`, viene riconosciuto tramite Cinemeta. In **Addon esterni** puoi aggiungere il manifest configurato di AIO Metadata o di un altro provider che esponga `meta`, per risolvere anche ID personalizzati. La compatibilità dipende dall'ID inviato dal catalogo e dai metadati disponibili; non tutti gli ID proprietari sono automaticamente traducibili.

Per le serie sono ammesse release che indicano esplicitamente l'episodio richiesto. I pacchetti di stagione non vengono presentati come episodi arbitrari. I torrent privati che richiedono tracker autenticati/file specifici non sono garantiti con il solo infohash.

## Migrazione senza perdere dati

Vedi [migrazione e ZimaOS](docs/zimaos.md). Lo strumento `migrate.py` copia il database usando il backup SQLite e importa i filtri di ext-search e la chiave AllDebrid cifrata. Richiede il precedente APP_SECRET per decifrarla. Non modifica gli originali e rifiuta destinazioni non vuote.

Non fermare definitivamente i vecchi addon prima di aver provato il nuovo manifest. Prowlarr, FlareSolverr, il tunnel e i provider metadati riutilizzati devono restare disponibili. Il risparmio è la fusione dei due servizi addon, non l'eliminazione dei servizi esterni necessari.

## Dati e limiti

- SQLite, cache, cataloghi e chiave locale `integrations.key` sono in `/data`. Fai il backup dell'intera directory; perdere la chiave impedisce di decifrare le integrazioni.
- Le credenziali delle nuove integrazioni sono cifrate a riposo e oscurate nelle API del pannello. La configurazione ereditata TMDB/Torznab mantiene il formato SQLite originale: proteggi sempre il volume dati.
- Il manifest contiene un token privato di lettura/ricerca. Non pubblicarlo e non committare database, `.env`, backup o chiavi.
- Le ricerche restituiscono torrent P2P, non file video scaricati dal server. Supporta magnet, redirect a magnet e metadati `.torrent` v1. Non è un servizio debrid.
- **Solo debrid pronti** esclude i torrent con disponibilità non verificata. **Nascondi in attesa** non esclude torrent P2P senza stato di attesa noto. La versione originaria salvava queste preferenze senza verificare la cache.
- EXT può bloccare la ricerca o cambiare HTML. Pagine ripetute e scansioni incomplete sono segnalate senza cancellare l'ultimo catalogo valido a configurazione invariata.
- Le ricerche dipendono dai tempi delle sorgenti e del challenge browser. I risultati sono limitati e le richieste Stremio hanno cache breve e concorrenza massima di tre ricerche.
- Il watchdog rileva server HTTP non responsivo o thread di aggiornamento terminato; non ogni possibile blocco di thread ancora vivi. La riaccensione fisica dopo blackout richiede la relativa impostazione BIOS.

## Sviluppo

Python 3.12+ e `cryptography` per conservare le integrazioni cifrate. Nessun servizio Redis, Node o database esterno richiesto in produzione.

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
node --check app/static/app.js
node --check app/static/integrations.js
node --test tests/test_clipboard.cjs
```

L'interfaccia segue [AntiSlopUI](https://github.com/Vanszs/AntiSlopUI), con tema scuro, controlli nativi e font locale. [Verifiche UI](docs/ui-audit.md).

Basato sui progetti dell'autore [cataloghiext](https://github.com/niknitro89/cataloghiext) e [ext-search](https://github.com/niknitro89/ext-search). Metadati da TMDB e Cinemeta. This product uses the TMDB API but is not endorsed or certified by TMDB.

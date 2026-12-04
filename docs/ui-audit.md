# Audit AIOniknitro — 4 dicembre 2026

AntiSlopUI applicato al pannello unificato, mantenendo i token scuri di cataloghiext.

| Verifica | Esito | Evidenza |
|---|---|---|
| Colori viola/indaco vietati | PASS | `app/static/style.css`: palette antracite e verde chiaro ereditata |
| Testo gradiente | PASS | CSS senza gradienti |
| Font display distinto | PASS | Bricolage locale per titoli, Segoe UI per testo |
| Contrasti | PASS | Stessi token verificati nel pannello originario; controllo numerico riportato sotto |
| Larghezze e gerarchia | PASS | Barra a tutta larghezza, catalogo con elenco laterale, impostazioni a sezioni |
| Griglie ripetitive a tre colonne | PASS | Liste di sorgenti e form a due colonne |
| Raggi coerenti | PASS | Controlli 6px, contenitori 8px |
| Hover e icone | PASS | Solo colore/bordo; nessun hover con scala, nessun effetto vetro o icona emoji |
| Testi e metriche | PASS | Quantità da API, nessuna statistica inventata; NO-PROOF |
| Dati di esempio | N-A | Nessun grafico o metrica campione nell'interfaccia |
| Landmarks e lingua | PASS | Un header, nav, main e footer; lang=it |
| Controlli reali | PASS | button, input, select, anchor nativi |
| Dialoghi | PASS | Anteprima ereditata con dialog nativo e chiusura Escape |
| Select e tastiera | PASS | Select nativi, nessun combobox custom |
| Pulsanti solo icona | PASS | Comandi ordinamento ereditati con aria-label |
| Segreti e HTML | PASS | Risposte delle chiavi oscurate; contenuti dinamici passati a esc() o textContent |
| Fetch dati | PASS | Richieste esplicite da eventi e polling stato; nessun framework/effect waterfall |
| Alt immagini | PASS | Anteprime ereditate con alt; icona servita come risorsa |
| Focus | PASS | Outline contrastato :focus-visible |
| Etichette | PASS | Campi e checkbox avvolti da label |
| Validazione | PASS | Errori inline e aria-invalid; esclusa dal salvataggio globale la ricerca indipendente |
| Stato oltre al colore | PASS | Conferme testuali e messaggi di errore |
| Movimento ridotto | PASS | prefers-reduced-motion ereditato, nessuna animazione aggiunta |
| Mobile e desktop | PASS | 8 sezioni a 375/768/1440px: nessun overflow orizzontale |
| Salvataggio | PASS | Aggiunta sorgente dal browser, salvataggio confermato e dati renderizzati |
| Clipboard | PASS | Confronto esatto clipboard/manifest nel browser locale; 8 test Node per fallback HTTPS/HTTP |
| Errori console | PASS | Nessun errore nelle navigazioni delle 8 sezioni |
| Identità visiva | WARN-BRAND-SWAP | Struttura derivata intenzionalmente dal pannello cataloghiext, nome AIOniknitro e compiti specifici |

Nessun P0 aperto. Le prove UI usano un database di test separato, non dati o credenziali dello Zima.

- #e5e8e5 su #181a1b: 14.14:1.

- #aeb8b7 su #292d2e: 6.85:1.

- #20281a su #c8ee8c: 11.64:1.

- #ffb4a9 su #202324: 9.31:1.

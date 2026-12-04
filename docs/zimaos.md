# Migrazione e installazione ZimaOS

## Nuova app gestita

Importa `zimaos/compose.yaml` nella dashboard. Prima verifica:

- password amministratore di almeno 16 caratteri;
- porta host libera (predefinita 7020);
- bind `/DATA/AppData/aioniknitro/data:/data`, scrivibile dall'utente 1000:1000;
- rete Docker esterna condivisa con FlareSolverr (nel modello `extto-torznab-proxy_default`);
- indirizzi Prowlarr raggiungibili dal container: `localhost` indica il container stesso, non lo Zima.

Non conservare il database sotto `/var/lib/casaos/apps`: il salvataggio dal gestore può ricreare quella struttura. L'icona è servita da `/icon.svg`; configura nei metadati dell'app un URL raggiungibile dal browser. Il modello usa l'icona pubblica della repository.

## Copia delle impostazioni

Installa le dipendenze in un ambiente Python dedicato e prepara una directory nuova. Esempio (adatta i percorsi):

```sh
python migrate.py --catalog-db /percorso/catalog.sqlite --ext-settings /percorso/settings.json --secret-file /percorso/app-secret.txt --destination /DATA/AppData/aioniknitro/data
sudo chown -R 1000:1000 /DATA/AppData/aioniknitro/data
```

Il file segreto deve contenere soltanto il vecchio APP_SECRET, con permessi 600. Non inserire il segreto direttamente nella riga di comando e non caricarlo in GitHub. Se non importi ext-search puoi omettere `--ext-settings` e `--secret-file`. Il backup SQLite legge l'originale senza modificarlo; puoi anche fermare temporaneamente il vecchio addon durante la copia.

La migrazione conserva configurazione, cataloghi, cache e filtri. L'URL pubblico viene svuotato: imposta esplicitamente il nuovo dominio in Connessioni. Le connessioni EXT Torznab che prima erano variabili del container ext-search vanno inserite in Indexer con la relativa chiave. La password del nuovo pannello viene dall'ambiente del nuovo container.

Le preferenze AllDebrid vengono conservate. Se il vecchio filtro era Solo pronti, la nuova ricerca P2P rimane vuota finché scegli Mostra tutti: AIOniknitro non dichiara pronto un torrent senza una verifica debrid.

## Passaggio al nuovo addon

1. Avvia AIOniknitro su una porta libera e verifica accesso, cataloghi e una ricerca release.
2. Collega il tunnel al nuovo servizio e salva l'URL HTTPS nel pannello.
3. Installa il nuovo manifest in Stremio e prova film ed episodi anche da cataloghi esterni.
4. Solo dopo la verifica, ferma i vecchi servizi addon. Conserva i loro dati per tornare indietro. Non spegnere Prowlarr, FlareSolverr o i provider riutilizzati.

Il Compose usa `restart: always`. Abilita Docker all'avvio dello Zima; per il ritorno dopo blackout controlla anche Restore on AC Power Loss nel BIOS. Non usare `docker compose down -v` sui dati da conservare.

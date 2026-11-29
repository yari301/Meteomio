# MeteoMio

Meteo **personale e privato**, pensato per iPhone (PWA). Raccoglie previsioni, osservazioni, radar e
satellite da fonti diverse, calcola **col codice** consenso e divergenze, e usa un'AI gratuita solo per
*interpretare* quei numeri (l'AI non è una fonte di dati e non può introdurre numeri suoi).

> **Stato onesto, in tre righe.** Il codice è scritto e collaudato con dati **sintetici** (66 test del
> collector, 40 controlli del frontend in Chromium a 390×844, offline compreso). **Nessuna fonte reale è
> mai stata interrogata da qui** (l'ambiente di sviluppo non raggiunge i server meteo). Il primo passo
> dopo l'installazione è il workflow **Verifica fonti**, che prova ogni endpoint dal vivo. La lista di ciò
> che non funziona o è incerto è in fondo: leggila prima di fidarti dell'app.

## Come funziona

```
GitHub Actions (cron ogni 30 min)            GitHub Pages
  collector/ ──► Open-Meteo (più modelli), MET Norway, METAR, [ARPA], RainViewer, DPC, EUMETSAT
      │          ogni fonte è isolata: se una cade, le altre vanno avanti
      ├─► consenso (mediana pesata, dispersione, accordo, divergenze) per 3h/24h/72h/7g
      ├─► storico a rotazione (60 gg) + confronto con le osservazioni ──► pesi per fonte
      ├─► 1 chiamata AI (Gemini → Groq → OpenRouter) sui soli numeri già calcolati, output validato
      └─► data/latest.json ───────────────────────────────────────────►  site/ (PWA, JS puro, Leaflet locale)
```

* **Perché GitHub Actions + Pages**: zero server, zero costi, gira anche a telefono spento, e le chiavi
  stanno in GitHub Secrets (mai nel codice). L'alternativa più "privata" è Cloudflare Pages + Cloudflare
  Access (non implementata, vedi Privacy).
* **Stato persistente** nel branch `data` (un solo commit riscritto a ogni ciclo: il repo non cresce).
* **Frontend**: legge `data/latest.json`. Se è più vecchio di 90 minuti (o manca) chiede **Open-Meteo
  direttamente dal browser** e lo scrive a chiare lettere (una sola fonte, nessun consenso, nessuna AI).
  Se anche quello fallisce mostra "non disponibile" e l'ora dell'ultimo dato buono. Non inventa mai valori.
* **"Aggiornato X min fa"** diventa rosso oltre 60 minuti.

## Installazione dal solo iPhone

Checklist passo-passo: **[docs/INSTALLAZIONE_IPHONE.md](docs/INSTALLAZIONE_IPHONE.md)**.
Con un computer: decomprimi `meteomio.zip`, `git init`, `git push` su un repo pubblico, poi dal punto 6 della checklist.

### Secrets (Settings → Secrets and variables → Actions → New repository secret)

| Nome esatto | A cosa serve | Dove si ottiene |
|---|---|---|
| `METNO_CONTACT` | Obbligatorio per MET Norway (User-Agent con contatto). Una tua email o un URL. | Lo scegli tu |
| `GEMINI_API_KEY` | AI principale | Google AI Studio → https://aistudio.google.com/apikey ("Create or view a Gemini API Key") |
| `GROQ_API_KEY` | AI di riserva | https://console.groq.com/keys |
| `OPENROUTER_API_KEY` | AI di riserva (modelli `:free`) | https://openrouter.ai/keys |

Ne basta **una** delle tre chiavi AI. Senza nessuna chiave l'app funziona uguale, senza verdetto AI
(e lo dice). Non ho potuto verificare dalla documentazione che i piani gratuiti siano ancora attivi né quali
siano i limiti attuali: controllalo nelle rispettive console.

## Luoghi e cime (`config/places.json`)

Modificabile da iPhone con l'editor web di GitHub (matita sul file). Ogni luogo:

```json
{"id": "esempio-cima", "label": "Nome da mostrare", "lat": 0.00, "lon": 0.00, "elevation_m": 0,
 "metar": [], "arpa_query": null, "arpa_sensor_ids": null}
```

(valori a zero = **segnaposto da sostituire con i tuoi**: l'app non li ha mai usati).

* `elevation_m` è la quota **vera** del punto: viene passata a Open-Meteo (`elevation`) e a MET Norway
  (`altitude`), così la temperatura è corretta per la quota e non per la griglia del modello.
* `metar`: codici ICAO delle stazioni da usare come osservazione (solo luoghi vicini a un aeroporto);
  per le cime lascia `[]`: resta il consenso dei modelli, senza osservazione.
* `ai_place`: il luogo per cui si chiede il verdetto AI (uno solo, per restare a 1 chiamata AI per ciclo).
* Ogni luogo in più aggiunge ~50 KB a `latest.json` e ~8 chiamate a Open-Meteo per ciclo.
* Un tuo commit su `config/` fa partire subito una raccolta.

## Privacy: livello reale

* Il piano gratuito di GitHub pubblica Pages **solo da repository pubblici** (verificato nella
  documentazione GitHub). Quindi il sito e il branch `data` sono **pubblici**.
* Il file `robots.txt` e il `noindex` chiedono ai motori di ricerca di non indicizzare: **non sono un
  controllo d'accesso**. L'indirizzo (`https://<utente>.github.io/meteomio/`) non è segreto: chi conosce
  il tuo nome utente e il nome del repo lo trova, e `latest.json` è leggibile da chiunque.
* Cosa contiene `latest.json`: meteo, nome e coordinate dei luoghi (2 decimali, ~1 km). Nessuna chiave,
  nessun dato personale. Di default Desio è il centro del comune, non casa tua: scegli coordinate
  analoghe per ogni luogo che non vuoi rendere preciso.
* Ai provider AI vanno solo i numeri del consenso, senza coordinate, e al massimo due immagini
  (radar e satellite) della zona attorno al luogo: la regione si capisce dalle immagini, le coordinate no.
* **Per alzare il livello**: Cloudflare Pages + Cloudflare Access (login prima di vedere il sito). Non è
  implementato e non ho verificato condizioni e limiti attuali del piano gratuito. In pratica: stesso
  `site/`, ma pubblicato altrove con accesso protetto, e `latest.json` letto da un posto non pubblico.

## Cron: ritardi e spegnimento

* `*/30` è "al meglio": GitHub può ritardare i cron anche di decine di minuti o saltarne uno. Il frontend
  lo rende visibile (età in rosso > 60 min, ripiego su Open-Meteo > 90 min).
* GitHub **disattiva i workflow pianificati dei repo pubblici dopo 60 giorni senza attività**
  (documentazione GitHub; non definisce cosa conta come "attività"). Il workflow chiama
  `gh api -X PUT .../workflows/collect.yml/enable` a ogni run come mitigazione: **non ho verificato che
  azzeri il contatore**. Se un giorno la pagina mostra dati vecchi: Actions → Raccolta meteo → *Enable
  workflow* e *Run workflow*.

## Sviluppo e test

```
pip install -r requirements-dev.txt
python -m pytest -q                         # 66 test: parsing, fonte che cade, AI non disponibile, ciclo completo
python -m tests.frontend_check OUT_DIR      # collaudo frontend (serve Chromium + Playwright)
python -m collector.probe --out probe       # prova gli endpoint DAL VIVO (serve rete: lo fa il workflow)
python -m collector.run --data-dir state    # un ciclo di raccolta
```

I dati dei test sono **sintetici** costruiti dai formati documentati: servono a provare il codice, non a
dimostrare che le API reali rispondano così. Il frontend mostra un banner rosso quando `meta.synthetic` è vero.

## Cosa NON funziona o è incerto (senza abbellire)

**Mai verificato dal vivo**
1. Nessuna chiamata reale è stata fatta in fase di sviluppo: niente JSON reale, niente log reali di ciclo. Tutti i formati vengono dalla documentazione; il primo run può rivelare campi diversi. Ordine giusto: *Verifica fonti* → correggere → *Raccolta meteo*.
2. I nomi dei modelli Open-Meteo (`icon_d2`, `ecmwf_ifs025`, `meteofrance_arome_france_hd`, `meteoswiss_icon_ch2`…) e dei layer EUMETSAT sono **candidati**: quelli sbagliati compaiono come "non disponibile" senza fermare gli altri.
3. **ARPA Lombardia è spenta** finché non imposti `arpa_sensor_ids`: gli id dei dataset vengono da codice di terzi, e unità e fuso orario dei timestamp non sono confermati. Il report di *Verifica fonti* propone i sensori più vicini.
4. **DWD e NASA GIBS** sono solo sondati dal report, **non integrati** nell'app (GIBS è giornaliero, non tempo reale).
5. Radar DPC: il livello `radar:vmi` è confermato dalla documentazione, `radar:sri` no; la documentazione DPC avverte che le API sono cambiate il 12 gennaio 2026. Il supporto EPSG:3857 dei layer EUMETSAT non è verificato: il satellite potrebbe non apparire.
6. Mappa base CARTO scura: termini d'uso non verificati. CORS di Open-Meteo dal browser (il ripiego) non verificato dal vivo; lo prova il report.
7. Versioni delle GitHub Actions usate (`checkout@v4`, `setup-python@v5`, `upload-pages-artifact@v3`, `deploy-pages@v4`, `upload-artifact@v4`) non verificate come ancora correnti.
8. Il keepalive contro lo stop dopo 60 giorni è una mitigazione non verificata (vedi Cron).

**Limiti di progetto**
9. **Pesi per affidabilità**: restano **uguali** finché non ci sono ≥30 campioni per orizzonte (settimane di storico). Il bootstrap dalla *Historical Forecast API* di Open-Meteo **non è implementato** (c'è il gancio, nessuno lo alimenta). La schermata *Affidabilità* all'inizio è vuota.
10. La verifica "ha piovuto sì/no" confronta il tempo presente del METAR (istantaneo) con la pioggia oraria prevista: misura grossolana. Orizzonti oltre 72 h non vengono verificati.
11. Le previsioni di quasi tutti i modelli passano da **un'unica API (Open-Meteo)**: se Open-Meteo cade, cadono insieme. L'unica fonte di previsione indipendente è MET Norway.
12. L'AI può sbagliare nel merito. I controlli verificano schema, lunghezza, id di fonte e che ogni numero citato sia nell'input; il controllo di coerenza segnala solo contraddizioni evidenti col consenso. Il verdetto AI è solo per `ai_place`.
13. "Massimo 1 chiamata AI per ciclo" vale quando tutto va bene: se un provider fallisce, il ripiego ne chiama un altro (fino a 3). Un verdetto non valido viene scartato, senza seconda generazione.
14. Le osservazioni reali sono solo METAR (aeroporti vicini, non il tuo giardino). "Open-Meteo current" è una stima del modello e viene etichettata come tale.
15. Mappa: sul telefono si sposta con **due dita** (per non bloccare lo scroll); offline resta vuota (i tile non sono in cache); se il JSON è vecchio i frame radar sono vecchi (la nota lo segnala, ma non li rileggo dal browser).

**Collaudo**
16. Il frontend è stato provato solo in Chromium emulato a 390×844, con tile e risposta Open-Meteo **finti** per le prove: non su Safari/iPhone reale. Installazione in Home e comportamento della cache offline su iOS non verificati.

**Non fatto**
17. **Fase 2** (notifiche Telegram, stima dell'arrivo della pioggia dal moto degli echi radar): **non iniziata**, come richiesto, finché la fase 1 non è provata sul campo.

## Attribuzioni

Open-Meteo.com (CC BY 4.0) · MET Norway (CC BY 4.0) · NOAA aviationweather.gov · RainViewer ·
Radar-DPC, Dipartimento della Protezione Civile (CC BY-SA 4.0) · © EUMETSAT · mappa © OpenStreetMap,
© CARTO · Leaflet (BSD-2, in `site/vendor/leaflet`). Uso personale; non è un servizio meteo ufficiale e non
va usato per decisioni di sicurezza.

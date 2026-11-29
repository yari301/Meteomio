# Installazione dal solo iPhone

Tempo: ~25 minuti. Serve un account GitHub gratuito e Safari. Alcune pagine (Settings, Actions) sono più
complete in Safari con **aA → Richiedi sito desktop** (consiglio mio, non verificato su ogni schermata).

## A. Mettere i file su GitHub

Da iPhone non si carica una cartella intera, quindi si carica **un solo zip** e un workflow lo scompatta.

1. **Crea il repository.** github.com/new → nome `meteomio` → **Public** (Pages gratuito lo richiede) →
   spunta **Add a README file** → *Create repository*.
2. **Salva `meteomio.zip`** dalla chat nell'app *File*.
3. **Carica lo zip.** Nel repo: *Add file → Upload files* → scegli `meteomio.zip` → *Commit changes*.
4. **Crea l'installatore.** *Add file → Create new file* → nel campo nome scrivi
   `.github/workflows/installa.yml` (le `/` creano le cartelle) → incolla il testo di `installa.yml`
   (te lo mando in chat; è anche in `docs/installa.yml` nello zip) → *Commit changes*.
5. **Eseguilo.** Tab **Actions** → se appare "I understand my workflows…" tocca il pulsante verde →
   scegli **Installa** → *Run workflow* → attendi la spunta verde (~30 s).
   Nella radice del repo compaiono le cartelle del progetto e tre file `collect.yml`, `probe.yml`, `tests.yml`.
   (GitHub non permette al workflow di creare file dentro `.github/workflows`: li sposti tu ai punti 8 e 10.)

## B. Attivare Pages e le chiavi

6. **Pages.** *Settings → Pages → Build and deployment → Source:* **GitHub Actions**.
7. **Secrets.** *Settings → Secrets and variables → Actions → New repository secret*, uno per riga:
   `METNO_CONTACT` (tua email o URL), `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`.
   Dove ottenere le chiavi gratuite: vedi tabella nel README. Basta una chiave AI; `METNO_CONTACT` serve per MET Norway.

## C. Verificare le fonti, poi partire

8. **Sposta `probe.yml`.** Apri `probe.yml` nel repo → matita (Edit) → tocca l'**inizio** del campo nome e
   scrivi `.github/workflows/` davanti a `probe.yml` (risulta `.github/workflows/probe.yml`) → *Commit changes*.
9. **Verifica fonti.** Actions → **Verifica fonti** → *Run workflow* (spunta *ai_test* per provare le chiavi AI)
   → attendi → apri il run → in fondo trovi il report (ogni endpoint: ok / errore / formato).
   **Mandami `tuoutente/meteomio`**: il report è anche nel branch `probe` (`report.md`) e, essendo il repo
   pubblico, lo leggo io e correggo `config/sources.json` e i parser sui formati reali.
10. **Sposta `collect.yml`** come al punto 8 (facoltativo: anche `tests.yml`). Il commit avvia da solo il primo
    ciclo; altrimenti Actions → **Raccolta meteo** → *Run workflow*.
11. **Controlla.** Il riepilogo del run elenca ogni fonte (✅/❌). L'indirizzo del sito è
    `https://TUOUTENTE.github.io/meteomio/` (anche in Settings → Pages e nello step "Pubblica su Pages").

## D. Installare l'app

12. Safari → apri l'indirizzo → **Condividi → Aggiungi alla schermata Home** → *Aggiungi*.
    Apri sempre dall'icona in Home (schermo intero, cache offline).

## Se qualcosa non va

* **Deploy Pages fallisce** ("Not Found" / "Get Pages site failed"): manca il punto 6.
* **"Verifica fonti" non compare**: `probe.yml` non è in `.github/workflows/` (punto 8); il nome del file deve essere esatto.
* **Nell'app "Nessun dato dal server"**: il primo ciclo non è ancora finito, o è fallito: guarda Actions.
* **Una fonte ❌ `not_found` / HTTP 400**: nome del modello/layer sbagliato; non blocca le altre. Mandami il report.
* **Dati vecchi dopo settimane/mesi**: GitHub può aver spento il cron dopo 60 giorni senza attività:
  Actions → Raccolta meteo → *Enable workflow* → *Run workflow*.
* **Cambiare luoghi**: modifica `config/places.json` dall'editor web (vedi README); il commit riavvia la raccolta.

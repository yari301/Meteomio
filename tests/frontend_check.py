"""SOLO SVILUPPO — collaudo del frontend in Chromium (Playwright) a 390x844, con dati SINTETICI.

Cosa prova: errori in console, overflow orizzontale, tap target >= 44 px, grafici e cursore, schede,
cambio luogo, mappa (tile = immagini finte di test, NON radar vero), animazione, offline (service worker),
dati vecchi con ripiego su Open-Meteo (risposta finta nel formato documentato), latest.json assente.
NON prova: radar/satellite/basemap reali, Open-Meteo reale, Safari/iPhone reale.

Uso: python -m tests.frontend_check OUT_DIR
"""
import io
import json
from datetime import datetime, timezone
import re
import shutil
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

from tests.make_synthetic_latest import main as make_synth
from tests.synth import NOW

ROOT = Path(__file__).resolve().parent.parent
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("  OK   " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail else ""))


def png(color, size=256):
    b = io.BytesIO()
    Image.new("RGBA", (size, size), color).save(b, "PNG")
    return b.getvalue()


RADAR_STUB = png((60, 200, 255, 120))
BASE_STUB = png((22, 32, 44, 255))


def open_meteo_mock(lat):
    """Risposta FINTA nel formato documentato di Open-Meteo (timeformat=unixtime). Solo per provare il ripiego."""
    t0 = NOW - NOW % 86400 - 3600  # mezzanotte locale circa
    hours = [t0 + 3600 * i for i in range(7 * 24)]
    return {"latitude": lat, "longitude": 9.2, "elevation": 200.0, "utc_offset_seconds": 3600,
            "current": {"time": NOW, "temperature_2m": 9.1, "relative_humidity_2m": 81, "precipitation": 0.0, "wind_speed_10m": 7.0,
                        "wind_gusts_10m": 15.0, "surface_pressure": 1013.2, "cloud_cover": 80},
            "hourly": {"time": hours,
                       "temperature_2m": [8 + 5 * ((i % 24) / 24) for i in range(len(hours))],
                       "precipitation": [0.4 if i % 30 < 3 else 0.0 for i in range(len(hours))],
                       "wind_speed_10m": [6 + (i % 7) for i in range(len(hours))],
                       "wind_gusts_10m": [14 + (i % 9) for i in range(len(hours))],
                       "cloud_cover": [70] * len(hours), "freezing_level_height": [2500] * len(hours), "snowfall": [0.0] * len(hours)},
            "minutely_15": {"time": [NOW - NOW % 900 + 900 * i for i in range(48)], "precipitation": [0.1 if 4 <= i < 7 else 0.0 for i in range(48)]}}


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def main(out):
    out = Path(out)
    serve = out / "serve"
    shots = out / "shots"
    for d in (serve, shots):
        shutil.rmtree(d, ignore_errors=True)
    shots.mkdir(parents=True)
    shutil.copytree(ROOT / "site", serve)
    make_synth(serve / "data")
    shutil.copy(ROOT / "config" / "places.json", serve / "data" / "places.json")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(serve)))
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}/"

    # i tile finti: gli host del JSON sintetico puntano a un percorso /stub/ intercettato dal test
    p = serve / "data" / "latest.json"
    doc = json.loads(p.read_text())
    doc["maps"]["rainviewer"]["host"] = base + "stub/rv"
    doc["maps"]["dpc_radar"]["wms"] = base + "stub/dpc"
    doc["maps"]["eumetsat"]["wms"] = base + "stub/wms"
    p.write_text(json.dumps(doc))

    def setup_ctx(browser, now_offset_s=300, open_meteo="ok"):
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
                                  locale="it-IT", timezone_id="Europe/Rome",
                                  user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
        ctx.route(re.compile(r"/stub/"), lambda r: r.fulfill(status=200, content_type="image/png", body=RADAR_STUB))
        ctx.route(re.compile(r"cartocdn\.com"), lambda r: r.fulfill(status=200, content_type="image/png", body=BASE_STUB))
        if open_meteo == "ok":
            ctx.route(re.compile(r"api\.open-meteo\.com"), lambda r: r.fulfill(status=200, content_type="application/json", headers={"access-control-allow-origin": "*"},
                                                                                 body=json.dumps(open_meteo_mock(45.62))))
        else:
            ctx.route(re.compile(r"api\.open-meteo\.com"), lambda r: r.abort())
        return ctx

    def new_page(ctx, now_offset_s, errors):
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
        page.on("console", lambda m: errors.append("console." + m.type + ": " + m.text) if m.type == "error" else None)
        page.clock.install(time=datetime.fromtimestamp(NOW + now_offset_s, tz=timezone.utc))
        return page

    with sync_playwright() as pw:
        browser = pw.chromium.launch()

        # ------------------------------------------------------------------ A. caso normale
        print("A. dati sintetici freschi (5 min), iPhone 390x844")
        errors = []
        ctx = setup_ctx(browser)
        page = new_page(ctx, 300, errors)
        page.goto(base)
        page.wait_for_selector("#sec-now .temp-big")
        page.wait_for_timeout(1200)
        txt = lambda sel: page.inner_text(sel)
        check("banner dati sintetici visibile", "SINTETICI" in txt("#banners"))
        check("aggiornato 5 min fa, non rosso", "5 min fa" in txt("#sec-now .upd") and page.locator("#sec-now .upd.old").count() == 0, txt("#sec-now .upd"))
        check("temperatura osservata mostrata (METAR sintetico)", "8.8" in txt("#sec-now .temp-big"), txt("#sec-now .temp-big"))
        check("etichetta osservato + stazioni", "osservato" in txt("#sec-now") and "LIMC" in txt("#sec-now"))
        check("verdetto AI presente", "Confidenza 70/100" in txt("#sec-now"))
        check("7 righe giorno", page.locator("#sec-days .day").count() == 7, str(page.locator("#sec-days .day").count()))
        check("tabella confronto con riga non disponibile (fonte rotta)", "non disponibile" in txt("#sec-compare") and "Consenso" in txt("#sec-compare"))
        check("banner fonti non disponibili", "non disponibile nell'ultimo ciclo" in txt("#banners"))
        check("affidabilità: messaggio dati insufficienti", "Non ancora calcolabile" in txt("#sec-reliab"))
        check("stato: elenco fonti", page.locator("#sec-status .st").count() >= 10, str(page.locator("#sec-status .st").count()))
        sw = page.evaluate("navigator.serviceWorker.ready.then(r => !!r.active)")
        check("service worker attivo", sw is True)
        sw_cached = page.evaluate("caches.keys().then(k => k.length)")
        check("cache del service worker popolata", sw_cached >= 1)

        sw_w = page.evaluate("document.documentElement.scrollWidth")
        check("nessun overflow orizzontale", sw_w <= 390, f"scrollWidth={sw_w}")
        small = page.evaluate("""() => [...document.querySelectorAll('button, select, input[type=range], summary, a')]
            .filter(e => e.offsetParent !== null).map(e => { const r = e.getBoundingClientRect(); return [e.tagName + ':' + (e.textContent||e.id||'').trim().slice(0,20), Math.round(r.width), Math.round(r.height)]; })
            .filter(x => x[2] < 44 || x[1] < 44)""")
        check("tap target >= 44 px", not small, str(small[:8]))

        # cursore sul grafico orario
        page.locator("#sec-hours .chart-wrap").nth(1).scroll_into_view_if_needed()
        box = page.locator("#sec-hours .chart-wrap").nth(1).bounding_box()
        before = page.locator("#sec-hours .readout").nth(1).inner_text()
        page.touchscreen.tap(box["x"] + box["width"] * 0.6, box["y"] + 60)
        after = page.locator("#sec-hours .readout").nth(1).inner_text()
        check("il cursore del grafico cambia il valore letto", before != after, f"{before[:40]} -> {after[:40]}")
        page.locator("#sec-hours .chart-wrap").nth(0).scroll_into_view_if_needed()
        box0 = page.locator("#sec-hours .chart-wrap").nth(0).bounding_box()
        page.touchscreen.tap(box0["x"] + box0["width"] * 0.5, box0["y"] + 30)
        check("barre pioggia 15 min: lettura per fonte", "consenso" in page.locator("#sec-hours .readout").nth(0).inner_text())

        # schede confronto
        page.get_by_role("tab", name="72 ore").click()
        check("scheda confronto 72 ore", page.locator("#sec-compare [aria-selected=true]").inner_text() == "72 ore")
        page.get_by_role("tab", name="7 giorni").first.click()   # scheda del confronto (la prima con questo nome nel confronto)
        # montagna: cambio luogo
        page.select_option("#placeSel", "resegone")
        page.wait_for_timeout(300)
        check("cambio luogo: quota 1875 m", "1875" in txt("#sec-now .place-name") and "1875" in txt("#sec-mountain"))
        check("AI solo per il luogo principale", "calcolata solo per Desio" in txt("#sec-now"))
        check("zero termico vs quota", "rispetto alla quota" in txt("#sec-mountain"))
        page.select_option("#placeSel", "desio")

        # mappa
        page.locator("#sec-map").scroll_into_view_if_needed()
        page.wait_for_timeout(800)
        modes = page.locator("#mapModes button").all_inner_texts()
        check("modalità mappa presenti", len(modes) >= 3, str(modes))
        page.locator("#mapModes button", has_text="RainViewer").click()
        page.wait_for_timeout(500)
        check("tile caricati (finti di test)", page.locator("#map img.leaflet-tile-loaded").count() > 0, str(page.locator("#map img.leaflet-tile-loaded").count()))
        s0 = page.input_value("#mapSlider")
        page.click("#mapPlay")
        page.wait_for_timeout(2500)
        s1 = page.input_value("#mapSlider")
        check("animazione: il frame cambia", s0 != s1, f"{s0}->{s1}")
        page.click("#mapPlay")
        page.locator("#mapModes button", has_text="Sat").first.click()
        page.wait_for_timeout(400)
        check("satellite selezionabile", page.locator("#mapModes [aria-selected=true]").inner_text().startswith("Sat"))
        page.locator("#mapModes button", has_text="Radar VMI").click()
        page.wait_for_timeout(400)
        check("nota mappa con orario ultimo frame", "ultimo frame" in txt("#mapNote"), txt("#mapNote")[:90])

        page.evaluate("window.scrollTo(0,0)")
        page.wait_for_timeout(200)
        full = shots / "A_full.png"
        page.screenshot(path=str(full), full_page=True)
        im = Image.open(full)
        step = 1700
        for i, y in enumerate(range(0, im.height, step)):
            im.crop((0, y, im.width, min(im.height, y + step))).save(shots / f"A_part{i + 1}.png")
        check("errori in console/pageerror", not errors, "; ".join(errors[:4]))
        print(f"   altezza pagina {im.height // 2} px css")

        # ------------------------------------------------------------------ B. offline
        print("B. offline (stesso contesto, service worker attivo)")
        ctx.set_offline(True)
        errors_b = []
        page.on("console", lambda m: errors_b.append(m.text) if m.type == "error" else None)
        page.reload()
        page.wait_for_selector("#sec-now .temp-big", timeout=20000)
        page.wait_for_timeout(1000)
        check("offline: la pagina si apre", True)
        check("offline: banner 'Offline'", "Offline" in txt("#banners"), txt("#banners")[:120])
        check("offline: dati dell'ultimo ciclo", "8.8" in txt("#sec-now .temp-big"))
        page.screenshot(path=str(shots / "B_offline_top.png"))
        ctx.set_offline(False)
        ctx.close()

        # ------------------------------------------------------------------ C. dati vecchi + ripiego Open-Meteo
        print("C. dati del server vecchi di 3 h, ripiego su Open-Meteo (risposta FINTA nel formato documentato)")
        errors_c = []
        ctx = setup_ctx(browser)
        page = new_page(ctx, 3 * 3600, errors_c)
        page.goto(base)
        page.wait_for_selector("#sec-now .temp-big")
        page.wait_for_timeout(1500)
        check("vecchi: banner rosso età", "vecchi di" in txt("#banners"), txt("#banners")[:200])
        check("ripiego: l'ora mostrata è quella della lettura diretta (fresca), non quella del file vecchio", "letto" in txt("#sec-now .upd") and page.locator("#sec-now .upd .ago.old").count() == 0, txt("#sec-now .upd"))
        check("ripiego: banner Open-Meteo diretto", "Open-Meteo diretto dal browser" in txt("#banners"))
        check("ripiego: niente AI", "non calcolata" in txt("#sec-now"))
        check("ripiego: giorni calcolati dall'orario", page.locator("#sec-days .day").count() >= 6, str(page.locator("#sec-days .day").count()))
        check("ripiego: confronto non disponibile", "nulla da confrontare" in txt("#sec-compare"))
        page.screenshot(path=str(shots / "C_stale_top.png"))
        check("vecchi+ripiego: errori in console", not errors_c, "; ".join(errors_c[:4]))
        ctx.close()

        print("C2. dati vecchi e Open-Meteo irraggiungibile")
        ctx = setup_ctx(browser, open_meteo="abort")
        page = new_page(ctx, 3 * 3600, [])
        page.goto(base)
        page.wait_for_selector("#sec-now .temp-big")
        page.wait_for_timeout(1500)
        check("Open-Meteo giù: 'aggiornato' del file vecchio in rosso", page.locator("#sec-now .upd .ago.old").count() == 1, txt("#sec-now .upd"))
        check("Open-Meteo giù: banner di errore, niente dati inventati", "Open-Meteo diretto non disponibile" in txt("#banners"), txt("#banners")[:240])
        ctx.close()

        # ------------------------------------------------------------------ D. latest.json assente
        print("D. latest.json assente")
        ctx = setup_ctx(browser, open_meteo="abort")
        ctx.route(re.compile(r"data/latest\.json"), lambda r: r.fulfill(status=404, body="nope"))
        errors_d = []
        page = new_page(ctx, 300, errors_d)
        page.goto(base)
        page.wait_for_selector("#banners .banner")
        page.wait_for_timeout(1500)
        check("senza dati: 'Nessun dato dal server'", "Nessun dato dal server" in txt("#banners"), txt("#banners")[:160])
        check("senza dati: nessuna temperatura inventata", txt("#sec-now .temp-big").strip().startswith("—"), txt("#sec-now .temp-big"))
        page.screenshot(path=str(shots / "D_nodata.png"))
        ctx.close()
        browser.close()

    srv.shutdown()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\nRISULTATO: {len(RESULTS) - len(bad)}/{len(RESULTS)} controlli ok")
    for n, _, d in bad:
        print("  FALLITO:", n, d)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))

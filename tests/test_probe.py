"""Il probe contro il server FINTO: verifica che il codice giri (non che i formati reali coincidano)."""
from pathlib import Path

from collector import probe as P
from collector.sources import maps, metar, metno, openmeteo


def test_probe_functions_run_against_fake(api, tmp_path, monkeypatch):
    monkeypatch.setattr(openmeteo, "BASE", api.url + "/om")
    monkeypatch.setattr(metar, "BASE", api.url + "/metar")
    monkeypatch.setattr(metno, "BASE", api.url + "/metno")
    monkeypatch.setattr(maps, "RAINVIEWER", api.url + "/rv")
    rep = P.Report(tmp_path)
    om = rep.run("om", P.probe_om_model, rep, "icon_d2")
    assert om["ok"] and om["detail"]["orizzonte_h_con_temperatura"] == 48 and om["detail"]["minutely_15_non_nulli"] == 48
    assert (tmp_path / "samples" / "openmeteo_icon_d2.json").exists()
    me = rep.run("metar", P.probe_metar, rep)
    assert me["ok"] and "LIMC" in me["detail"]["stazioni"] and me["detail"]["parser_ok_su"] == "3/3"
    mn = rep.run("metno", P.probe_metno, rep, "me@example.org")
    assert mn["ok"] and "air_temperature" in mn["detail"]["campi_instant"]
    rv = rep.run("rv", P.probe_rainviewer, rep)
    assert rv["ok"] and rv["detail"]["frame_passati"] == 6
    dpc = rep.run("dpc", P.probe_wms_time, rep, "dpc", api.url + "/dpc", "1.1.1", ["radar:vmi", "radar:sri"], "radar|vmi|sri")
    assert dpc["ok"] and dpc["detail"]["candidati"]["radar:vmi"]["passo_s"] == 300
    assert "non trovato" in str(dpc["detail"]["candidati"]["radar:sri"]) or "not_found" in str(dpc["detail"]["candidati"]["radar:sri"])
    rep.save()
    assert "Esito" in (tmp_path / "report.md").read_text() and (tmp_path / "report.json").exists()


def test_probe_records_failures_without_crashing(api, tmp_path, monkeypatch):
    monkeypatch.setattr(openmeteo, "BASE", api.url + "/om")
    api.fail["/om"] = "500"
    rep = P.Report(tmp_path)
    r = rep.run("om", P.probe_om_model, rep, "icon_d2")
    assert not r["ok"] and "server" in r["error"]

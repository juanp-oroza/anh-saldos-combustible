# -*- coding: utf-8 -*-
"""Pruebas sin internet: python -m pytest tests -q"""
import datetime as dt
import json
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import saldos  # noqa: E402

SALDO = {"decCodigo": 1, "strMensaje": "OK", "oResultado": [
    {"id": 2289, "nombre": "GAS CENTRO S.R.L.", "direccion": "LA PAZ OFICINA: 71234567 ZONA: X", "lat": -16.49, "lng": -68.13,
     "saldo_estado": "bajo", "saldo_litros": 0, "con_venta": False, "updated_at": "2026-12-23T09:21:51.95839"}]}


class Resp:
    def __init__(self, cuerpo, codigo=200):
        self.text, self.status_code, self.headers = cuerpo, codigo, {"Content-Type": "text/html"}

    def json(self):
        return json.loads(self.text)


@pytest.fixture
def aislado(tmp_path, monkeypatch):
    for k, v in dict(FOTOS=tmp_path / "data" / "saldos_historico", ESTACIONES=tmp_path / "data" / "estaciones.csv",
                     STATUS=tmp_path / "status_saldos.json").items():
        monkeypatch.setattr(saldos, k, v)
    monkeypatch.setattr(saldos.time, "sleep", lambda *_: None)
    return tmp_path


def test_foto(aislado, monkeypatch):
    monkeypatch.setattr(requests.Session, "get", lambda self, url, **k: Resp(json.dumps(SALDO)))
    reloj = [dt.datetime(2026, 12, 23, 10, 21, 51, tzinfo=saldos.TZ)]
    monkeypatch.setattr(saldos, "ahora", lambda: reloj[0])
    assert saldos.main() == 0 and saldos.main() == 0  # misma hora: no duplica
    foto = saldos.leer_csv(saldos.FOTOS / "2026-12-23.csv")
    assert len(foto) == 4 and list(foto[0]) == saldos.CAMPOS_FOTO and foto[0]["edad_horas"] == "1.0"
    reloj[0] += dt.timedelta(hours=3)
    assert saldos.main() == 0 and len(saldos.leer_csv(saldos.FOTOS / "2026-12-23.csv")) == 8
    estaciones = saldos.leer_csv(saldos.ESTACIONES)
    assert len(estaciones) == 1 and "71234567" not in saldos.ESTACIONES.read_text(encoding="utf-8-sig")


@pytest.mark.parametrize("caso,texto", [(403, "403"), (503, "503"), ("html", "no devolvio JSON"), ("ssl", "SSL")])
def test_bloqueos_no_se_esquivan(aislado, monkeypatch, caso, texto):
    n = []

    def get(self, url, **k):
        n.append(k.get("verify"))
        if caso == "ssl":
            raise requests.exceptions.SSLError("certificado")
        return Resp("<html>verifica que eres humano</html>", 200 if caso == "html" else caso)
    monkeypatch.setattr(requests.Session, "get", get)
    assert saldos.main() == 1
    st = json.loads(saldos.STATUS.read_text(encoding="utf-8"))
    assert st["estado"] == "error" and texto in st["mensaje_error"]
    assert not saldos.FOTOS.exists() and len(n) <= 3 and False not in n


def test_fotos_faltantes(monkeypatch):
    monkeypatch.setattr(saldos, "ahora", lambda: dt.datetime(2026, 12, 25, 6, 30, tzinfo=saldos.TZ))
    corrida = lambda h, estado="ok", m=None: {"fecha_consulta": f"2026-12-24T{h}:00-04:00", "estado": estado, "mensaje_error": m}
    lista = [corrida("06:20"), corrida("10:50"), corrida("12:10", "error", "HTTP 403"), corrida("18:30"), corrida("21:09")]
    f = saldos.fotos_faltantes(lista, "2026-12-24T00:00:00-04:00")
    assert [x["programada"][11:16] for x in f] == ["15:07", "12:07"]
    assert "HTTP 403" in f[1]["motivo"] and "GitHub" in f[0]["motivo"]

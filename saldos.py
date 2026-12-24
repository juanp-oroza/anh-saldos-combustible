# -*- coding: utf-8 -*-
"""Foto de los saldos de combustible por estacion de servicio en Bolivia.

    python saldos.py            # toma la foto y la guarda en data/
    python saldos.py --subir    # ademas hace commit y push

Consulta la API publica del mapa "Donde hay combustible?" de la Agencia Nacional de Hidrocarburos (ANH)
y agrega una foto a data/saldos_historico/AAAA-MM-DD.csv (fecha de La Paz). Corre en la PC del autor y, de respaldo, en GitHub Actions.
Si la API niega el acceso o pide verificacion humana, no se esquiva: se anota en status_saldos.json y se termina.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import logging
import os
import random
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import requests

AQUI = Path(__file__).resolve().parent
FOTOS, ESTACIONES = AQUI / "data" / "saldos_historico", AQUI / "data" / "estaciones.csv"
STATUS = AQUI / "status_saldos.json"
API = "https://abastecimiento.prod.anh.gob.bo/api/estaciones"
TZ = dt.timezone(dt.timedelta(hours=-4))  # America/La_Paz, sin horario de verano

PRODUCTOS = {0: "Gasolina", 1: "Diésel", 2: "Gasolina Premium", 3: "Diésel ULS"}
DEPARTAMENTOS = {1: "Chuquisaca", 2: "La Paz", 3: "Cochabamba", 4: "Oruro", 5: "Potosí",
                 6: "Tarija", 7: "Santa Cruz", 8: "Beni", 9: "Pando"}
HORAS_FOTO, MINUTO_FOTO = (6, 9, 12, 15, 18, 21), 7  # las que no deben faltar; GitHub puede agregar otras
TOLERANCIA = dt.timedelta(minutes=60)  # antes o despues del horario
CAMPOS_FOTO = ["fecha_consulta", "id_estacion", "tipo_combustible", "departamento", "saldo_litros", "estado",
               "con_venta", "fecha_actualizacion", "edad_horas"]
CLAVE_FOTO = ("fecha_consulta", "id_estacion", "tipo_combustible")
CAMPOS_ESTACION = ["id_estacion", "nombre", "departamento", "direccion", "latitud", "longitud",
                   "primera_vez_visto", "ultima_vez_visto"]
INTENTOS = 3               # 1 intento y 2 reintentos por consulta
LIMITE = (15, 40)          # segundos para conectar y para responder
MAX_SEGUNDOS = 8 * 60      # el workflow corta a los 10 minutos: asi alcanza a guardar el motivo
MAX_DIAS_DATO = 2
MAX_CORRIDAS = 400         # corridas que recuerda status_saldos.json: un mes entre la PC y GitHub
PAUSA = (1.0, 3.0)

log = logging.getLogger("saldos")


class ErrorApi(RuntimeError):
    """La API no dio datos utilizables."""


def ahora() -> dt.datetime:
    return dt.datetime.now(TZ).replace(microsecond=0)


def limpio(s) -> str:
    return re.sub(r"\s+", " ", str(s or "").replace("\xa0", " ")).strip()


def sin_celular(s) -> str:
    """Alguna direccion trae un celular adentro: no se publica."""
    return limpio(re.sub(r"(?<!\d)[67]\d{7}(?!\d)", "", limpio(s)))


def escribir(ruta: Path, texto: str, codificacion: str = "utf-8") -> None:
    """A un temporal y luego se renombra, para no dejar archivos a medias."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(ruta.name + ".tmp")
    tmp.write_bytes(texto.encode(codificacion))
    os.replace(tmp, ruta)


def leer_csv(ruta: Path) -> list[dict]:
    if not ruta.exists():
        return []
    with ruta.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def escribir_csv(ruta: Path, campos: list[str], filas: list[dict]) -> None:
    b = io.StringIO()
    w = csv.DictWriter(b, campos, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    w.writerows(filas)
    escribir(ruta, b.getvalue(), "utf-8-sig")


# ------------------------------------------------------------------ API

def pedir(sesion: requests.Session, depto: int, producto: int, fin: float) -> dict:
    error = None
    for i in range(INTENTOS):
        if time.monotonic() > fin:
            raise ErrorApi(f"se acabo el tiempo ({error or 'consultas lentas'})")
        time.sleep(random.uniform(*PAUSA))
        try:
            r = sesion.get(API, params={"departamento": depto, "producto": producto}, timeout=LIMITE)
        except requests.exceptions.SSLError as e:
            raise ErrorApi(f"certificado SSL no valido: {e}") from e
        except requests.exceptions.RequestException as e:
            error = f"{type(e).__name__}: {e}"
        else:
            if r.status_code == 200:
                try:
                    return r.json()
                except ValueError as e:
                    raise ErrorApi(f"no devolvio JSON sino {r.headers.get('Content-Type')}: {limpio(r.text)[:200]}") from e
            error = f"HTTP {r.status_code}"
            if r.status_code < 500 and r.status_code not in (408, 425, 429):
                raise ErrorApi(error)
        if i < INTENTOS - 1:
            espera = 3 * 2 ** i + random.uniform(0, 2)
            log.warning("Intento %d/%d fallo (%s); reintento en %.0f s", i + 1, INTENTOS, error, espera)
            time.sleep(espera)
    raise ErrorApi(f"sin respuesta tras {INTENTOS} intentos ({error})")


def en_bolivia(lat, lng) -> bool:
    return lat is not None and lng is not None and -23.5 <= lat <= -9 and -70.5 <= lng <= -57


def leer(datos: dict, depto: int, producto: int) -> list[dict]:
    """Codigo -1 = ese departamento no tiene el producto."""
    if datos.get("decCodigo") == -1:
        return []
    if datos.get("decCodigo") != 1 or not isinstance(datos.get("oResultado"), list):
        raise ErrorApi(f"la API respondio {datos.get('decCodigo')}: {limpio(datos.get('strMensaje'))}")
    filas = []
    for e in datos["oResultado"]:
        ok = en_bolivia(e.get("lat"), e.get("lng"))
        filas.append({"id_estacion": str(e["id"]), "nombre": limpio(e.get("nombre")), "direccion": sin_celular(e.get("direccion")),
                      "departamento": DEPARTAMENTOS[depto], "latitud": e["lat"] if ok else None,
                      "longitud": e["lng"] if ok else None, "tipo_combustible": PRODUCTOS[producto],
                      "saldo_litros": e.get("saldo_litros"), "estado": limpio(e.get("saldo_estado")) or None,
                      "con_venta": e.get("con_venta"), "fecha_actualizacion": (e.get("updated_at") or "")[:19] or None})
    return filas


def consultar(avisar) -> tuple[list[dict], int]:
    """Todos los departamentos y productos. Si una consulta falla, falla entera: no hay fotos a medias."""
    try:
        import truststore
        truststore.inject_into_ssl()
    except ImportError as e:
        log.info("Sin truststore (%s); se usan los certificados de certifi", e)
    sesion, filas, n = requests.Session(), [], 0
    sesion.headers["User-Agent"] = "Mozilla/5.0 (compatible; anh-saldos/1.0; uso academico)"
    fin = time.monotonic() + MAX_SEGUNDOS
    for producto in PRODUCTOS:
        for depto in DEPARTAMENTOS:
            nuevas = leer(pedir(sesion, depto, producto, fin), depto, producto)
            n += 1
            if not nuevas and producto in (0, 1):
                avisar(f"sin estaciones de {PRODUCTOS[producto]} en {DEPARTAMENTOS[depto]}")
            filas += nuevas
    if not filas:
        raise ErrorApi("la API no devolvio ninguna estacion")
    fresco = max((f["fecha_actualizacion"] or "" for f in filas), default="")[:10]
    if not fresco or (ahora().date() - dt.date.fromisoformat(fresco)).days > MAX_DIAS_DATO:
        avisar(f"el dato mas nuevo de la API es del {fresco or 's/f'}")
    return filas, n


# ------------------------------------------------------------------ salidas

def edad_horas(consulta: str, actualizacion: str | None) -> float | None:
    """Horas entre el ultimo dato de la estacion y la consulta. La API da hora de La Paz, sin zona."""
    if not actualizacion:
        return None
    delta = dt.datetime.fromisoformat(consulta) - dt.datetime.fromisoformat(actualizacion).replace(tzinfo=TZ)
    return round(max(0.0, delta.total_seconds() / 3600), 2)  # puede actualizarse mientras se consulta


def guardar_foto(filas: list[dict], sello: dt.datetime) -> int:
    consulta, ruta = sello.isoformat(), FOTOS / f"{sello:%Y-%m-%d}.csv"
    previas = leer_csv(ruta)
    vistas, nuevas = {tuple(f[k] for k in CLAVE_FOTO) for f in previas}, []
    for f in filas:
        f = {**f, "fecha_consulta": consulta, "edad_horas": edad_horas(consulta, f["fecha_actualizacion"])}
        clave = tuple(str(f[k]) for k in CLAVE_FOTO)
        if clave not in vistas:
            vistas.add(clave)
            nuevas.append(f)
    escribir_csv(ruta, CAMPOS_FOTO, previas + nuevas)
    return len(nuevas)


def guardar_estaciones(filas: list[dict], sello: dt.datetime) -> None:
    """Catalogo: una fila por estacion. Las que dejan de aparecer se conservan."""
    hoy, todas = sello.date().isoformat(), {e["id_estacion"]: e for e in leer_csv(ESTACIONES)}
    for f in filas:
        previa = todas.get(f["id_estacion"], {})
        datos = {k: f[k] for k in CAMPOS_ESTACION if f.get(k) not in (None, "")}
        todas[f["id_estacion"]] = {**previa, **datos, "ultima_vez_visto": hoy,
                                   "primera_vez_visto": previa.get("primera_vez_visto") or hoy}
    escribir_csv(ESTACIONES, CAMPOS_ESTACION, sorted(todas.values(), key=lambda e: int(e["id_estacion"])))


def fotos_faltantes(corridas: list[dict], desde: str) -> list[dict]:
    """Horarios sin una foto a TOLERANCIA o menos, con su motivo. Cada uno se evalua cuando vence su tolerancia."""
    ya = ahora()
    inicio = max(dt.datetime.fromisoformat(desde), ya - dt.timedelta(days=30))
    tomadas = [(dt.datetime.fromisoformat(c["fecha_consulta"]), c) for c in corridas]
    faltan, dia = [], inicio.date()
    while dia <= ya.date():
        for h in HORAS_FOTO:
            hora = dt.datetime(dia.year, dia.month, dia.day, h, MINUTO_FOTO, tzinfo=TZ)
            if hora < inicio or hora + TOLERANCIA >= ya:
                continue
            cerca = [c for t, c in tomadas if abs(t - hora) <= TOLERANCIA]
            if any(c["estado"] != "error" for c in cerca):
                continue
            if cerca:
                motivo = f"fallo: {cerca[0]['mensaje_error']}"
            else:
                motivo = f"sin foto a {TOLERANCIA.seconds // 60} minutos o menos"
                buenas = [t for t, c in tomadas if c["estado"] != "error"]
                if buenas:
                    motivo += f"; la mas cercana es de {min(buenas, key=lambda t: abs(t - hora)):%Y-%m-%d %H:%M}"
            faltan.append({"programada": hora.isoformat(), "motivo": motivo})
        dia += dt.timedelta(days=1)
    return faltan[::-1]


# ------------------------------------------------------------------ git

def git(*args: str) -> str:
    """Nunca pide credenciales en pantalla: si faltan, falla."""
    entorno = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_EDITOR": "true"}
    try:
        p = subprocess.run(["git", *args], cwd=AQUI, env=entorno, capture_output=True, timeout=120, encoding="utf-8",
                           errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"git {args[0]}: {type(e).__name__}") from e
    if p.returncode:
        raise RuntimeError(f"git {args[0]}: {limpio(p.stderr or p.stdout)[-300:]}")
    return p.stdout.strip()


def traer() -> None:
    """Trae lo ultimo del repo. Si la PC y GitHub guardaron a la vez, las fotos se unen (.gitattributes, merge=union)."""
    try:
        git("pull", "--rebase", "--autostash", "-X", "theirs", "origin", "main")
    except RuntimeError:
        if any((AQUI / ".git" / d).exists() for d in ("rebase-merge", "rebase-apply")):
            git("rebase", "--abort")
        raise


def subir() -> None:
    git("add", "--", "data", "status_saldos.json")
    if git("diff", "--cached", "--name-only"):
        git("commit", "-q", "-m", f"Saldos {ahora():%Y-%m-%d %H:%M}")
    for intento in range(3):
        traer()
        try:
            git("push", "-q", "origin", "HEAD:main")
            return
        except RuntimeError as e:
            if intento == 2:
                raise
            log.warning("Push rechazado, se reintenta: %s", e)
            time.sleep(5)


def leer_status() -> dict:
    try:
        return json.loads(STATUS.read_text(encoding="utf-8")) if STATUS.exists() else {}
    except ValueError as e:
        log.warning("status_saldos.json estaba danado y se rehace: %s", e)
        return {}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Foto de los saldos de combustible de la ANH")
    p.add_argument("--subir", action="store_true", help="hacer commit y push de la foto")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    inicio, avisos, filas, n, error = ahora(), [], [], 0, None
    try:
        filas, n = consultar(avisos.append)
    except Exception as e:
        log.exception("Fallo la consulta")
        error = f"{type(e).__name__}: {limpio(e)[:400]}"
    if (AQUI / ".git").exists():
        try:
            traer()  # justo antes de escribir, para no chocar con la otra maquina
        except RuntimeError as e:
            log.warning("No se pudo traer lo ultimo del repo; se guarda igual: %s", e)
    try:
        if error:
            raise ErrorApi(error)
        nuevas = guardar_foto(filas, inicio)
        guardar_estaciones(filas, inicio)
        log.info("Foto %s: %d filas de %d estaciones", inicio.isoformat(), nuevas, len({f["id_estacion"] for f in filas}))
    except Exception as e:
        if not error:
            log.exception("Fallo al guardar la foto")
            error = f"{type(e).__name__}: {limpio(e)[:400]}"
        filas = []
    for a in avisos:
        log.warning(a)
    estado = "error" if error else "parcial" if avisos else "ok"
    mensaje = error or "; ".join(avisos)[:500] or None
    previo = leer_status()
    corridas = ([{"fecha_consulta": inicio.isoformat(), "estado": estado, "registros": len(filas), "mensaje_error": mensaje,
                  "origen": os.environ.get("GITHUB_EVENT_NAME") or "pc"}] + previo.get("corridas", []))[:MAX_CORRIDAS]
    desde = previo.get("programado_desde") or inicio.isoformat()
    escribir(STATUS, json.dumps({
        "ultima_ejecucion_inicio": inicio.isoformat(), "ultima_ejecucion_fin": ahora().isoformat(),
        "estado": estado, "registros_obtenidos": len(filas),
        "fecha_dato_mas_reciente": max((f["fecha_actualizacion"] for f in filas if f["fecha_actualizacion"]),
                                       default=previo.get("fecha_dato_mas_reciente")),
        "campos_faltantes_o_nulos": [k for k in ("saldo_litros", "estado", "fecha_actualizacion")
                                     if any(f[k] in (None, "") for f in filas)],
        "mensaje_error": mensaje, "estaciones": len({f["id_estacion"] for f in filas}),
        "por_combustible": dict(Counter(f["tipo_combustible"] for f in filas)), "consultas": n,
        "programado_desde": desde, "fotos_faltantes": fotos_faltantes(corridas, desde), "corridas": corridas,
    }, ensure_ascii=False, indent=2) + "\n")
    log.info("Fin: %s, %d registros", estado, len(filas))
    if args.subir:
        try:
            subir()
            log.info("Subido a GitHub")
        except RuntimeError as e:
            log.error("La foto quedo guardada, pero no se pudo subir; se sube con la proxima: %s", e)
            return 1 if error else 2
    return 1 if error else 0


if __name__ == "__main__":
    sys.exit(main())

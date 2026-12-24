# Saldos de combustible por estación de servicio en Bolivia

**Fotos periódicas de los litros de gasolina y diésel disponibles en cada estación de servicio de Bolivia, según la Agencia
Nacional de Hidrocarburos (ANH), tomadas automáticamente varias veces al día.**

La ANH muestra el saldo del momento en su mapa [¿Dónde hay combustible?](https://abastecimiento.prod.anh.gob.bo/), pero ese mapa
no ofrece el historial. Este proyecto guarda cada consulta para poder estudiar el abastecimiento en el tiempo.

| | |
|---|---|
| **Cobertura** | Los 9 departamentos; 594 estaciones al 23-dic-2026 |
| **Desde** | 23 de diciembre de 2026 |
| **Frecuencia** | 06:07, 09:07, 12:07, 15:07, 18:07 y 21:07 (hora de La Paz), más las que agregue GitHub Actions |
| **Combustibles** | Gasolina, Diésel, Gasolina Premium, Diésel ULS |
| **Autor** | Juan Pablo Oroza Zambrana |

## Archivos

| Archivo | Unidad de observación | Contenido |
|---|---|---|
| `data/saldos_historico/AAAA-MM-DD.csv` | foto × estación × combustible | Todas las fotos de ese día |
| `data/estaciones.csv` | estación | Nombre, departamento, dirección y coordenadas |
| `status_saldos.json` | corrida | Resultado de las últimas 400 y, en `fotos_faltantes`, los horarios sin foto a 60 minutos o menos, con su motivo |

### Diccionario de las fotos

| Variable | Descripción |
|---|---|
| `fecha_consulta` | Momento en que empezó la foto, con zona horaria. Todas las filas de una foto comparten este valor |
| `id_estacion` | Identificador de la ANH; se une con `estaciones.csv` |
| `tipo_combustible` | Gasolina, Diésel, Gasolina Premium o Diésel ULS |
| `departamento` | Departamento de la estación |
| `saldo_litros` | Litros disponibles, tal como los publica la ANH |
| `estado` | Clasificación de la ANH: `bajo`, `medio` o `alto` |
| `con_venta` | `True` si la ANH la marca con venta en ese momento |
| `fecha_actualizacion` | Último dato que la ANH tiene de esa estación (hora de La Paz) |
| `edad_horas` | Horas entre `fecha_actualizacion` y `fecha_consulta` |

La clave es `fecha_consulta` + `id_estacion` + `tipo_combustible`.

## Ejemplo

```python
from pathlib import Path
import pandas as pd

fotos = pd.concat(pd.read_csv(f) for f in Path("data/saldos_historico").glob("*.csv"))
fotos["fecha_consulta"] = pd.to_datetime(fotos["fecha_consulta"])
recientes = fotos[fotos.edad_horas <= 24]          # descarta estaciones con datos viejos
sin_saldo = recientes.saldo_litros.eq(0).groupby(
    [recientes.fecha_consulta, recientes.departamento, recientes.tipo_combustible]).mean()
print(sin_saldo)                                   # proporción de estaciones en cero
```

## Limitaciones

- **Filtra por `edad_horas`.** Hay estaciones cuyo último dato es de hace meses, incluso de 2025, y siguen apareciendo.
- **Los errores de la fuente no se corrigen.** El 23-dic-2026, por ejemplo, una estación de Cochabamba figuraba con más de un
  millón de litros.
- **Las fotos no están igualmente espaciadas.** Las seis fijas las toma la PC del autor, si está disponible. GitHub Actions
  agrega otras como respaldo, a horas irregulares, porque atrasa o se salta corridas. Usa siempre `fecha_consulta`.
- **Una foto tarda cerca de un minuto y medio**, así que las estaciones no se leen en el mismo instante.
- Si falla una consulta, se reintenta dos veces; si sigue fallando, esa foto no se guarda, para no publicar datos a medias.
- Ante cualquier diferencia, prevalece lo que publica la ANH.

## Uso

```
pip install -r requirements.txt
python saldos.py            # toma la foto
python saldos.py --subir    # además hace commit y push
```

Hace 36 consultas, con pausas de 1 a 3 segundos. Pruebas sin internet: `pip install pytest` y `python -m pytest tests -q`.

## Licencia

- Código: MIT.
- Datos (`data/`): CC BY 4.0, citando al autor y a la ANH como fuente original.

Proyecto independiente, no afiliado a la ANH.

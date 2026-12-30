"""
Compras del BCRA en el MLC: genera un gráfico por rueda con 2 columnas
(mes actual y mes anterior) más indicadores del día, y lo abre en el navegador.

Uso:
  python grafico_bcra.py                         -> genera con el último mes disponible
  python grafico_bcra.py --mes 2026-09           -> abre directamente en ese mes
  python grafico_bcra.py --cargar 2026-10-30 85 --reservas 50300
                                                 -> guarda el dato del día (aún no publicado en la API) y genera
  python grafico_bcra.py --riesgo 741           -> guarda el riesgo país de hoy (si la fuente todavía no lo publicó)
  python grafico_bcra.py --borrar 2026-10-30     -> elimina un dato cargado a mano
  python grafico_bcra.py --no-abrir              -> genera el HTML sin abrir el navegador (útil programado)

Requiere solo Python 3.8+ (sin librerías externas).
"""
import argparse, datetime as dt, json, math, os, ssl, sys, urllib.parse, urllib.request, urllib.error, webbrowser

API = "https://api.bcra.gob.ar/estadisticas/v4.0/Monetarias/{id}?desde={desde}&limit=3000"
VAR_COMPRAS, VAR_RESERVAS = 78, 1
RIESGO_URL = "https://api.argentinadatos.com/v1/finanzas/indices/riesgo-pais"  # no lo publica el BCRA
RIESGO_AMBITO = "https://mercados.ambito.com//riesgopais/historico-general/{desde}/{hasta}"  # trae el cierre del mismo día
VAR_MINORISTA, VAR_TAMAR, VAR_BADLAR = 4, 44, 7  # TAMAR y BADLAR de bancos privados, TNA
VAR_MAYORISTA, VAR_PISO, VAR_TECHO = 5, 1187, 1188   # tipo de cambio mayorista y bandas cambiarias
SERIES_URL = "https://apis.datos.gob.ar/series/api/series/?ids={ids}&limit=5000&format=json"
IPC_GBA = "148.3_INIVELGBA_DICI_M_21"  # IPC nivel general GBA, base dic 2016
ALIMENTOS = [  # precios medios INDEC, GBA
    ("huevos", "Huevos (docena)", "105.1_I2HG_2016_M_23"),
    ("pollo", "Pollo entero (kg)", "348.1_GBA_POLLO_KG__19"),
    ("asado", "Asado (kg)", "105.1_I2A_2016_M_14"),
    ("nalga", "Nalga (kg)", "105.1_I2N_2016_M_14"),
    ("picada", "Carne picada común (kg)", "105.1_I2CPC_2016_M_27"),
    ("leche", "Leche en sachet (litro)", "105.1_I2LFES_2016_M_35"),
    ("aceite", "Aceite de girasol (1,5 l)", "105.1_I2AG_2016_M_23"),
]
INICIO_BANDAS = "2025-04-14"
DOLARES_URL = "https://api.argentinadatos.com/v1/cotizaciones/dolares/{casa}"  # MEP, CCL y blue
BASE = os.path.dirname(os.path.abspath(__file__))
MANUAL = os.path.join(BASE, "datos_manuales.json")
SALIDA = os.path.join(BASE, "grafico_bcra.html")
CONFIG = os.path.join(BASE, "config.json")
HIST_LOCAL = os.path.join(BASE, "historial_bonos.json")
DOLARES_BONOS = {}  # fecha -> (MEP, CCL) implícitos en el AL30
BLUE_ARCHIVO = os.path.join(BASE, "historial_blue.json")
DOLARAPI_BLUE = "https://dolarapi.com/v1/dolares/blue"  # API pública, se actualiza durante el día


def blue_actual(hoy):
    """Blue del momento (DolarAPI). Guarda el último valor de cada día para poder comparar contra el día anterior."""
    try:
        with open(BLUE_ARCHIVO, encoding="utf-8") as f:
            hist = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        hist = {}
    x = get_json(DOLARAPI_BLUE)
    ts = dt.datetime.fromisoformat(x["fechaActualizacion"].replace("Z", "+00:00")).astimezone(dt.timezone(dt.timedelta(hours=-3)))
    f = ts.date().isoformat()
    if ts.date().weekday() < 5:
        hist[f] = float(x["venta"])
    hist = dict(sorted((k, v) for k, v in hist.items() if k > (hoy - dt.timedelta(days=90)).isoformat()))
    with open(BLUE_ARCHIVO, "w", encoding="utf-8") as fo:
        json.dump(hist, fo, ensure_ascii=False, indent=1)
    return f, float(x["venta"]), hist  # cierres que guarda el script para bonos sin histórico en data912

# Valores por defecto de config.json (se crea solo la primera vez; después editás ese archivo)
CONFIG_DEFECTO = {
    "escenarios": {
        "_ayuda": "precio_0 y precio_100 son tus precios objetivo con 0 % y 100 % de probabilidad. "
                  "fuente: bono (data912), yahoo (ticker de Yahoo Finance) o merval_usd (Merval / CCL). "
                  "precio (solo bonos): limpio_ccl, sucio_ccl, limpio_mep o sucio_mep. "
                  "escala (Merval): multiplica el Merval en dólares CCL para llevarlo a la unidad de tus objetivos.",
        "filas": [0, 20, 30, 45, 50, 100],
        "activos": [
            {"nombre": "GD38", "fuente": "bono", "simbolo": "GD38", "precio": "limpio_ccl", "precio_0": 85.59, "precio_100": 45.0},
            {"nombre": "GD35", "fuente": "bono", "simbolo": "GD35", "precio": "limpio_ccl", "precio_0": 83.08, "precio_100": 45.0},
            {"nombre": "Merval", "fuente": "merval_usd", "simbolo": "MSCI Merval", "escala": 1, "precio_0": 82, "precio_100": 20}
        ]
    },
    "preocupaciones": {
            "_ayuda": "Porcentaje de menciones de cada problema en la encuesta ESPOP de la UdeSA (pregunta de respuesta múltiple). No tiene datos abiertos: cuando salga una medición nueva, agregá el mes en 'meses' y el valor en cada tema (None si no se publicó).",
            "fuente": "ESPOP, Universidad de San Andrés (según informes y notas de prensa)",
            "meses": [
                    "2025-09",
                    "2026-05",
                    "2026-07",
                    "2026-08",
                    "2026-09",
                    "2026-10"
            ],
            "temas": {
                    "Falta de trabajo": [
                            31,
                            37,
                            38,
                            39,
                            39,
                            39
                    ],
                    "Bajos salarios": [
                            34,
                            37,
                            35,
                            36,
                            36,
                            35
                    ],
                    "Corrupción": [
                            35,
                            36,
                            38,
                            34,
                            29,
                            30
                    ],
                    "Pobreza": [
                            None,
                            30,
                            27,
                            30,
                            29,
                            31
                    ],
                    "Inseguridad": [
                            28,
                            26,
                            None,
                            None,
                            None,
                            24
                    ],
                    "Los políticos": [
                            None,
                            26,
                            None,
                            None,
                            None,
                            22
                    ],
                    "Inflación": [
                            None,
                            22,
                            17,
                            None,
                            None,
                            19
                    ]
            }
    },
    "mora_estimada": {
        "_ayuda": "Adelantos privados de la mora (por ejemplo de la consultora 1816 con la Central de Deudores) para los meses "
                  "que el BCRA todavía no publicó. Se muestran como estimados y se ignoran solos cuando sale el dato oficial.",
        "2026-09": {"total": 7.50, "familias": 12.2, "empresas": 3.82, "fuente": "1816 en base a la Central de Deudores"}
    },
    "ipc_manual": {
        "_ayuda": "Inflación del INDEC para usar el mismo día que se publica, antes de que la cargue la API del BCRA "
                  "(suele tardar uno o dos días). Cuando la API la tiene, este dato se ignora solo.",
        "2026-10": {"mensual": 2.2, "interanual": 33.1}
    },
    "precios_relativos": {
        "_ayuda": "Gráfico de ajuste de precios relativos: mes base (AAAA-MM) y gasto mensual de hoy del hogar de referencia.",
        "base": "2023-11",
        "gasto_hogar": 2000000
    },
    "rendimientos": {
        "_ayuda": "Gráfico de rendimientos del año en pesos. T15E7: precio de cierre del último día hábil del año anterior "
                  "(por cada 100 de valor nominal), porque la fuente no tiene su histórico. Si queda en null, no se muestra.",
        "T15E7_precio_base": None
    },
    "icg_manual": {
        "_ayuda": "Índice de Confianza en el Gobierno de la UTDT para los meses que ya publicó la universidad pero datos.gob.ar "
                  "todavía no cargó (suele tardar semanas). Cuando la serie oficial lo trae, este dato se ignora solo.",
        "2026-11": 2.04
    },
    "jubilacion": {
        "_ayuda": "haber_manual: haber mínimo de los meses que ANSES ya anunció pero datos.gob.ar todavía no cargó (se ignora "
                  "solo cuando llega). bono: monto del bono extraordinario desde cada mes (sigue vigente hasta que cambie).",
        "haber_manual": {"2026-11": 444158.46},
        "bono": {"2023-12": 55000, "2024-03": 70000}
    },
    "semaforo_manual": {
        "_ayuda": "Datos del semáforo ya publicados por la fuente pero todavía no cargados en datos.gob.ar. Clave: nombre del indicador tal como aparece en el tablero; se ignoran solos cuando llega el dato oficial.",
        "Confianza del consumidor (UTDT)": {"2026-11": 40.99}
    },
    "reeleccion": {
        "_ayuda": "Riesgo país esperado si Milei es reelecto (riesgo_gana) y si pierde (riesgo_pierde). "
                  "La probabilidad implícita se interpola entre ambos. Valores calibrados con la serie de FMyA.",
        "riesgo_gana": 215,
        "riesgo_pierde": 1390
    },
    "reservas_netas": {
        "_ayuda": "bis_mult_sedesa y la fecha salen del balance semanal del BCRA; actualizalos a mano. "
                  "oro_onzas_millones: tenencia de oro del BCRA en millones de onzas troy.",
        "swap_cnh_millones": 130000,
        "bis_mult_sedesa": 2611,
        "bis_fecha": "2026-10-07",
        "oro_onzas_millones": 1.98,
        "base": {"fecha": "2023-12-31", "brutas": 23071, "encajes": 9303, "swap": 18237,
                 "bis": 4924, "oro": 4099, "base_monetaria": 35171884}
    }
}
BONOS_URL = "https://data912.com/live/arg_bonds"
YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{t}?range=5d&interval=1d"
CNY_URL = "https://api.frankfurter.app/latest?from=USD&to=CNY"
ORO_URL = "https://api.gold-api.com/price/XAU"
HIST_BONO_URL = "https://data912.com/historical/bonds/{t}"
SPARK_URL = "https://query1.finance.yahoo.com/v8/finance/spark?symbols={s}&range=ytd&interval=1d"
BONOS = [("Globales (ley Nueva York)", ["GD29", "GD30", "GD35", "GD38", "GD41", "GD46"]),
         ("Bonares (ley argentina)", ["AL29", "AL30", "AL35", "AE38", "AL41"]),
         ("Bonares 2026 (AO / AN)", ["AN29", "AO27", "AO28", "AO29"])]
UST_URL = "https://query1.finance.yahoo.com/v8/finance/spark?symbols=%5EIRX,%5EFVX,%5ETNX,%5ETYX&range=5d&interval=1d"


# ---------- Flujos de fondos de los bonos (por cada 100 nominales originales) ----------
def _sumar_meses(d, n, dia):
    import calendar
    y = d.year + (d.month - 1 + n) // 12
    m = (d.month - 1 + n) % 12 + 1
    return dt.date(y, m, min(dia, calendar.monthrange(y, m)[1]))


def _escalon(tramos):
    """tramos: [(hasta_fecha, tasa_anual)] -> función tasa(fecha de pago)."""
    def f(d):
        for hasta, t in tramos:
            if d <= hasta:
                return t
        return tramos[-1][1]
    return f


_D = dt.date
_CUPONES = {
    "29": _escalon([(_D(2099, 1, 1), 0.01)]),
    "30": _escalon([(_D(2021, 7, 9), 0.00125), (_D(2023, 7, 9), 0.005), (_D(2027, 7, 9), 0.0075), (_D(2099, 1, 1), 0.0175)]),
    "35": _escalon([(_D(2021, 7, 9), 0.00125), (_D(2022, 7, 9), 0.01125), (_D(2023, 7, 9), 0.015), (_D(2024, 7, 9), 0.03625),
                    (_D(2027, 7, 9), 0.04125), (_D(2028, 7, 9), 0.0475), (_D(2099, 1, 1), 0.05)]),
    "38": _escalon([(_D(2021, 7, 9), 0.00125), (_D(2022, 7, 9), 0.02), (_D(2023, 7, 9), 0.03875), (_D(2024, 7, 9), 0.0425), (_D(2099, 1, 1), 0.05)]),
    "41": _escalon([(_D(2021, 7, 9), 0.00125), (_D(2022, 7, 9), 0.025), (_D(2029, 7, 9), 0.035), (_D(2099, 1, 1), 0.04875)]),
    "46": _escalon([(_D(2021, 7, 9), 0.00125), (_D(2022, 7, 9), 0.01125), (_D(2023, 7, 9), 0.015), (_D(2024, 7, 9), 0.03625),
                    (_D(2027, 7, 9), 0.04125), (_D(2028, 7, 9), 0.04375), (_D(2099, 1, 1), 0.05)]),
}
_AMORT = {  # (desde, hasta, % por cuota) en fechas 9-ene / 9-jul
    "29": [(_D(2025, 1, 9), _D(2029, 7, 9), 10)],
    "30": [(_D(2024, 7, 9), _D(2024, 7, 9), 4), (_D(2025, 1, 9), _D(2030, 7, 9), 8)],
    "35": [(_D(2031, 1, 9), _D(2035, 7, 9), 10)],
    "38": [(_D(2027, 7, 9), _D(2038, 1, 9), 100 / 22)],
    "41": [(_D(2028, 1, 9), _D(2041, 7, 9), 100 / 28)],
    "46": [(_D(2025, 1, 9), _D(2046, 7, 9), 100 / 44)],
}
_VTO = {"29": _D(2029, 7, 9), "30": _D(2030, 7, 9), "35": _D(2035, 7, 9), "38": _D(2038, 1, 9), "41": _D(2041, 7, 9), "46": _D(2046, 7, 9)}
_NUEVOS = {"AO27": (_D(2027, 10, 29), 0.06, 1), "AO28": (_D(2028, 10, 31), 0.06, 1),
           "AO29": (_D(2029, 10, 31), 0.06, 1), "AN29": (_D(2029, 11, 30), 0.065, 6)}  # vto, cupón, meses entre pagos


def flujos_bono(t):
    """Lista de (fecha, cupón, amortización, residual antes del pago)."""
    if t in _NUEVOS:
        vto, cup, meses = _NUEVOS[t]
        fechas, d = [], vto
        while d > _D(2025, 11, 1):
            fechas.append(d)
            d = _sumar_meses(d, -meses, vto.day)
        return [(d, 100 * cup * meses / 12, 100 if d == vto else 0, 100.0) for d in sorted(fechas)]
    k = t[2:4]
    tasa, amort = _CUPONES[k], _AMORT[k]
    out, res, d = [], 100.0, _D(2021, 1, 9)
    while res > 1e-9 and d <= _VTO[k]:
        a = sum(p for ini, fin, p in amort if ini <= d <= fin)
        out.append((d, res * tasa(d) / 2, a, res))
        res -= a
        d = _D(d.year, 7, 9) if d.month == 1 else _D(d.year + 1, 1, 9)
    return out


def _d360(a, b):
    return (b.year - a.year) * 360 + (b.month - a.month) * 30 + (min(b.day, 30) - min(a.day, 30))


def metricas_bono(t, precio, liq):
    """TIR efectiva anual, TNA 180/360, duration modificada, convexidad, valor técnico y paridad.
    El precio de BYMA es precio sucio (incluye intereses corridos)."""
    fl = flujos_bono(t)
    fut = [f for f in fl if f[0] > liq]
    pas = [f for f in fl if f[0] <= liq]
    if not fut:
        return None
    res, prox = fut[0][3], fut[0][0]
    ult = pas[-1][0] if pas else None
    corrido = fut[0][1] * _d360(ult, liq) / max(_d360(ult, prox), 1) if ult else 0.0
    vt = res + corrido
    cfs = [((f[0] - liq).days / 365.0, f[1] + f[2]) for f in fut]
    lo, hi = -0.5, 3.0
    for _ in range(200):
        y = (lo + hi) / 2
        if sum(c / (1 + y) ** x for x, c in cfs) > precio:
            lo = y
        else:
            hi = y
    pv = sum(c / (1 + y) ** x for x, c in cfs)
    mac = sum(x * c / (1 + y) ** x for x, c in cfs) / pv
    conv = sum(x * (x + 1) * c / (1 + y) ** (x + 2) for x, c in cfs) / pv
    cupon_hoy = (fut[0][1] / res * (12 / _NUEVOS[t][2]) if t in _NUEVOS else fut[0][1] / res * 2) * 100 if res else 0
    vto = fl[-1][0]
    return {"tir": y * 100, "tna": 2 * ((1 + y) ** 0.5 - 1) * 100, "md": mac / (1 + y), "conv": conv,
            "vt": vt, "paridad": precio / vt * 100, "cupon": cupon_hoy, "vto": vto.isoformat(),
            "flujos": [[f[0].isoformat(), round(f[1], 4), round(f[2], 4)] for f in fut]}


ITCRM_URL = "https://www.bcra.gob.ar/archivos/Pdfs/PublicacionesEstadisticas/ITCRMSerie.xlsx"
INFL_URL = "https://api.argentinadatos.com/v1/finanzas/indices/inflacion"
IPC_SAN_LUIS = "197.1_NIVEL_GENERAL_2014_0_13"  # IPC San Luis: reemplaza al INDEC intervenido 2007-2016
MERVAL_URL = "https://query1.finance.yahoo.com/v8/finance/chart/%5EMERV?range=max&interval=1mo"


def get_bytes(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.read()
    except urllib.error.URLError as e:
        if isinstance(getattr(e, "reason", None), ssl.SSLError):
            with urllib.request.urlopen(req, timeout=90, context=ssl._create_unverified_context()) as r:
                return r.read()
        raise


BRASIL = {}  # tipo de cambio real bilateral con Brasil (ITCRB), lo completa itcrm_mensual()
ITCRM_BYTES = None


def itcrb_diario(col="C"):
    """Serie diaria del Excel del ITCRM (col C: ITCRB Brasil; col B: ITCRM), solo días hábiles."""
    import io, re as _re, zipfile
    z = zipfile.ZipFile(io.BytesIO(ITCRM_BYTES or get_bytes(ITCRM_URL)))
    wb = z.read("xl/workbook.xml").decode("utf-8")
    rels = dict(_re.findall(r'Id="(rId\d+)"[^>]*Target="([^"]+)"', z.read("xl/_rels/workbook.xml.rels").decode("utf-8")))
    rid = next(r for n, r in _re.findall(r'<sheet [^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', wb) if "mens" not in n.lower() and "ITCRM" in n)
    xml = z.read("xl/" + rels[rid].lstrip("/").replace("xl/", "")).decode("utf-8")
    out = []
    for fila in _re.findall(r"<row [^>]*>(.*?)</row>", xml, _re.S):
        c = dict(_re.findall(r'<c r="([A-Z]+)\d+"[^>]*?(?:/>|>(?:<f>.*?</f>)?<v>([^<]*)</v>)', fila))
        try:
            f = dt.date(1899, 12, 30) + dt.timedelta(days=int(float(c["A"])))
            if f.year >= 1997 and f.weekday() < 5:
                out.append((f.isoformat(), float(c[col])))
        except (KeyError, ValueError):
            pass
    return out


def ponderadores_itcrm():
    """Último peso de cada socio comercial en el ITCRM (hoja de ponderadores del Excel), por moneda."""
    import io, re as _re, zipfile
    z = zipfile.ZipFile(io.BytesIO(ITCRM_BYTES or get_bytes(ITCRM_URL)))
    wb = z.read("xl/workbook.xml").decode("utf-8")
    rels = dict(_re.findall(r'Id="(rId\d+)"[^>]*Target="([^"]+)"', z.read("xl/_rels/workbook.xml.rels").decode("utf-8")))
    rid = next(r for n, r in _re.findall(r'<sheet [^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', wb) if "ondera" in n.lower())
    xml = z.read("xl/" + rels[rid].lstrip("/").replace("xl/", "")).decode("utf-8")
    ultima = None
    for fila in _re.findall(r"<row [^>]*>(.*?)</row>", xml, _re.S):
        c = dict(_re.findall(r'<c r="([A-Z]+)\d+"[^>]*?(?:/>|>(?:<f>.*?</f>)?<v>([^<]*)</v>)', fila))
        try:
            float(c["A"]); float(c["B"])
            ultima = c
        except (KeyError, ValueError):
            pass
    monedas = {"B": "BRL", "C": "CAD", "D": "CLP", "E": "USD", "F": "MXN", "G": "UYU", "H": "CNY",
               "I": "INR", "J": "JPY", "K": "GBP", "L": "CHF", "M": "EUR", "N": "VND"}
    return {m: float(ultima[col]) for col, m in monedas.items() if ultima and ultima.get(col)}


def itcrm_mensual():
    """Lee la hoja de promedios mensuales del Excel del BCRA sin librerías externas."""
    import io, re as _re, zipfile
    global ITCRM_BYTES
    ITCRM_BYTES = get_bytes(ITCRM_URL)
    z = zipfile.ZipFile(io.BytesIO(ITCRM_BYTES))
    wb = z.read("xl/workbook.xml").decode("utf-8")
    rels = dict(_re.findall(r'Id="(rId\d+)"[^>]*Target="([^"]+)"', z.read("xl/_rels/workbook.xml.rels").decode("utf-8")))
    rid = next(r for n, r in _re.findall(r'<sheet [^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', wb) if "mens" in n.lower())
    xml = z.read("xl/" + rels[rid].lstrip("/").replace("xl/", "")).decode("utf-8")
    out = {}
    for fila in _re.findall(r"<row [^>]*>(.*?)</row>", xml, _re.S):
        celdas = dict(_re.findall(r'<c r="([A-Z]+)\d+"[^>]*?(?:/>|>(?:<f>.*?</f>)?<v>([^<]*)</v>)', fila))
        try:
            f = dt.date(1899, 12, 30) + dt.timedelta(days=int(float(celdas["A"])))
            if f.year >= 1997:
                out[f.strftime("%Y-%m")] = float(celdas["B"])
                if celdas.get("C"):
                    BRASIL[f.strftime("%Y-%m")] = float(celdas["C"])
        except (KeyError, ValueError):
            pass
    return out


def _mes_sig(k):
    y, m = map(int, k.split("-"))
    m += 1
    if m > 12:
        m, y = 1, y + 1
    return f"{y}-{m:02d}"


def ipc_empalmado():
    """Índice de precios mensual desde dic-2001 = 1: INDEC hasta 2006 y desde 2017, IPC San Luis 2007-2016."""
    ind = {x["fecha"][:7]: x["valor"] for x in get_json(INFL_URL)}
    sl = {r[0][:7]: r[1] for r in get_json(SERIES_URL.format(ids=IPC_SAN_LUIS))["data"] if r[1]}
    idx, k = {"2001-12": 1.0}, "2001-12"
    while True:
        n = _mes_sig(k)
        if "2007-01" <= n <= "2016-12":
            if n not in sl or k not in sl:
                break
            r = sl[n] / sl[k]
        else:
            if n not in ind:
                break
            r = 1 + ind[n] / 100
        idx[n] = idx[k] * r
        k = n
    return idx


def promedio_mensual(puntos):
    acc = {}
    for f, v in puntos:
        acc.setdefault(f[:7], []).append(v)
    return {k: sum(v) / len(v) for k, v in acc.items()}


INDEC_PRECIOS_URL = "https://www.indec.gob.ar/ftp/cuadros/economia/sh_ipc_precios_promedio.xls"
INDEC_NOMBRES = {"huevos de gallina": "huevos", "pollo entero": "pollo", "asado": "asado", "nalga": "nalga", "carne picada común": "picada",
                 "leche fresca entera en sachet": "leche", "aceite de girasol": "aceite"}


def _mes_ant(k):
    y, m = map(int, k.split("-"))
    m -= 1
    if m < 1:
        m, y = 12, y - 1
    return f"{y}-{m:02d}"


def precios_indec():
    """Precios promedio en GBA desde el Excel del INDEC (hoja GBA). Requiere xlrd."""
    import xlrd
    hoja = xlrd.open_workbook(file_contents=get_bytes(INDEC_PRECIOS_URL)).sheet_by_name("GBA")
    meses_es = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    fila_mes = next(r for r in range(10) if str(hoja.cell_value(r, 2)).strip().lower() in meses_es)
    y, m = 2016, meses_es.index(str(hoja.cell_value(fila_mes, 2)).strip().lower()) + 1
    for r in range(fila_mes):  # el año inicial figura en la fila de arriba ("Año 2016")
        t = str(hoja.cell_value(r, 2))
        if "20" in t:
            y = int("".join(ch for ch in t if ch.isdigit())[:4])
    cols = []
    for c in range(2, hoja.ncols):
        if str(hoja.cell_value(fila_mes, c)).strip():
            cols.append((c, f"{y}-{m:02d}-01"))
            m += 1
            if m > 12:
                m, y = 1, y + 1
    out = {}
    for r in range(fila_mes + 1, hoja.nrows):
        clave = INDEC_NOMBRES.get(str(hoja.cell_value(r, 0)).strip().lower())
        if clave:
            out[clave] = {f: float(hoja.cell_value(r, c)) for c, f in cols if isinstance(hoja.cell_value(r, c), float)}
    return out


# ---------- Compras netas de moneda extranjera de "Personas humanas" (balance cambiario mensual del BCRA) ----------
PH_ARCHIVO = os.path.join(BASE, "personas_humanas.json")
PH_URL = "https://www.bcra.gob.ar/archivos/Pdfs/PublicacionesEstadisticas/informes/informe-mercado-cambios-balance-cambiario-{ym}.pdf"
PH_SEED = {  # USD millones netos, del resumen ejecutivo de cada informe (abr-25 sin dato comparable)
    "2025-01": 917, "2025-02": 769, "2025-03": 570, "2025-04": None, "2025-05": 3846, "2025-06": 4357, "2025-07": 5644,
    "2025-08": 3450, "2025-09": 6857, "2025-10": 5068, "2025-11": 1596, "2025-12": 2793, "2026-01": 3146,
    "2026-02": 2552, "2026-03": 2470, "2026-04": 3199, "2026-05": 2667, "2026-06": 2821, "2026-07": 4124,
    "2026-08": 3366, "2026-09": 3410}


def personas_humanas(hoy):
    """Serie mensual; busca los informes nuevos (PDF) y guarda lo que encuentra. Requiere pypdf para meses nuevos."""
    try:
        with open(PH_ARCHIVO, encoding="utf-8") as f:
            datos = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        datos = {}
    for k, v in PH_SEED.items():
        datos.setdefault(k, v)
    k = max(datos)
    tope = _mes_ant(hoy.strftime("%Y-%m"))
    nuevos = False
    while k < tope:
        k = _mes_sig(k)
        try:
            pdf = get_bytes(PH_URL.format(ym=k))
        except Exception:
            break  # todavía no se publicó
        if not pdf.startswith(b"%PDF"):
            break
        try:
            import io, re as _re
            from pypdf import PdfReader
        except ImportError:
            aviso("para leer el informe cambiario nuevo instalá pypdf: pip install pypdf")
            break
        r = PdfReader(io.BytesIO(pdf))
        t = " ".join((pg.extract_text() or "") for pg in r.pages[2:6])
        t = _re.sub(r"\s+", " ", t)
        t = _re.sub(r"(\d) (\d)", r"\1\2", t).replace("US D", "USD")
        i = t.lower().find("personas humanas")
        m = _re.search(r"USD ([\d\.]+) millones", t[i:i + 500]) if i >= 0 else None
        if not m:
            aviso(f"no se encontró el dato de personas humanas en el informe de {k}")
            break
        datos[k] = float(m.group(1).replace(".", ""))
        nuevos = True
    if nuevos:
        with open(PH_ARCHIVO, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(datos.items())), f, ensure_ascii=False, indent=1)
    return sorted(datos.items())


# ---------- Destino de las compras de dólares: quedan en bancos o se van (estimación del BCRA) ----------
AHORRO_ARCHIVO = os.path.join(BASE, "ahorro_destino.json")
AHORRO_SEED = {  # USD millones: [quedaron depositados en bancos locales, incrementaron activos externos]
    "2026-02": [600, 200], "2026-03": [600, 100], "2026-04": [1200, 400], "2026-05": [700, 300], "2026-06": [800, 500],
    "2026-07": [1000, 1000], "2026-08": [1100, 700], "2026-09": [800, 800], "2026-10": [500, 1100]}


def ahorro_destino(hoy):
    """El informe cambiario mensual del BCRA estima qué parte de las compras de billetes y divisas quedó depositada
    en bancos locales y qué parte se fue como activos externos. Lee los informes nuevos y guarda los valores."""
    import re as _re
    try:
        with open(AHORRO_ARCHIVO, encoding="utf-8") as f:
            datos = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        datos = {}
    for k, v in AHORRO_SEED.items():
        datos.setdefault(k, v)
    k, tope, nuevos = max(datos), _mes_ant(hoy.strftime("%Y-%m")), False
    while k < tope:
        k = _mes_sig(k)
        try:
            pdf = get_bytes(PH_URL.format(ym=k))
            if not pdf.startswith(b"%PDF"):
                break
            import io
            from pypdf import PdfReader
        except ImportError:
            break
        except Exception:
            break  # todavía no se publicó
        t = " ".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(pdf)).pages[:6])
        t = _re.sub(r"(\d) (\d)", r"\1\2", _re.sub(r"\s+", " ", t)).replace("depositad os", "depositados")
        num = lambda m: float(next(g for g in m.groups() if g).replace(".", "")) if m else None
        dep = num(_re.search(r"USD ([\d\.]+) millones(?: de las compras de moneda extranjera)? quedaron depositad", t))
        ext = num(_re.search(r"USD ([\d\.]+) millones (?:que finalmente |restantes )?(?:incrementaron|aumentaron)[^.]{0,30}activos externos"
                             r"|activos externos[^.]{0,140}?rondaron los USD ([\d\.]+) millones", t))
        if dep is None or ext is None:
            aviso(f"no se encontró la estimación de depósitos y activos externos en el informe cambiario de {k}")
            break
        datos[k] = [dep, ext]
        nuevos = True
    if nuevos:
        with open(AHORRO_ARCHIVO, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(datos.items())), f, indent=1)
    return sorted(datos.items())


# ---------- Patentamientos (inscripciones iniciales, DNRPA) ----------
DNRPA_PAQUETES = {"autos": "estadistica-de-tramites-de-automotores", "motos": "estadistica-de-tramites-de-motovehiculos"}


def patentamientos():
    """Totales mensuales de inscripciones iniciales de autos y motos. El CSV cambia de nombre cada mes,
    así que se busca en el catálogo de datos abiertos de Justicia."""
    import csv, io
    out = {}
    for clave, paquete in DNRPA_PAQUETES.items():
        pk = get_json(f"https://datos.jus.gob.ar/api/3/action/package_show?id={paquete}")["result"]
        rec = next(r for r in pk["resources"] if r["name"].lower().startswith("estadística de inscripciones iniciales")
                   and r["url"].endswith(".csv"))
        tot = {}
        for x in csv.DictReader(io.StringIO(get_bytes(rec["url"]).decode("utf-8-sig"))):
            k = f"{int(x['anio_inscripcion_inicial'])}-{int(x['mes_inscripcion_inicial']):02d}"
            tot[k] = tot.get(k, 0) + int(float(x["cantidad_inscripciones_iniciales"] or 0))
        out[clave] = sorted(tot.items())
    return out


# ---------- Semáforo de actividad ----------
# (grupo, nombre, fuente, id, desestacionalizada, deflactar por IPC)
SEMAFORO = [
    ("Actividad", "Actividad económica (EMAE)", "ds", "143.3_NO_PR_2004_A_31", True, False),
    ("Actividad", "Producción industrial (IPI)", "ds", "453.1_SERIE_DESEADA_0_0_24_58", True, False),
    ("Actividad", "Construcción (ISAC)", "ds", "33.2_ISAC_NIVELRAL_0_M_18_63", False, False),
    ("Actividad", "Despachos de cemento", "ds", "33.4_ISAC_CEMENAND_0_0_21_24", False, False),
    ("Industria", "Producción de autos", "ds", "453.2_VEHICULOS_RES_0_0_21_54", False, False),
    ("Industria", "Industria siderúrgica (acero)", "ds", "453.2_INDUSTRIA_ICA_0_0_21_100", False, False),
    ("Industria", "Molienda de oleaginosas", "ds", "453.2_MOLIENDA_OSAS_0_0_20_8", False, False),
    ("Industria", "Alimentos y bebidas", "ds", "453.2_ALIMENTOS_DAS_0_0_17_18", False, False),
    ("Consumo", "Confianza del consumidor (UTDT)", "ds", "380.3_ICC_NACIONNAL_0_T_12", True, False),
    ("Consumo", "Recaudación DGI (real)", "ds", "172.3_SOTAL_DDGI_M_0_0_12", False, True),
    ("Consumo", "Patentamiento de autos", "extra", "autos", False, False),
    ("Consumo", "Patentamiento de motos", "extra", "motos", False, False),
    ("Crédito", "Préstamos en $ al sector privado (real)", "bcra", [117], True, True),
    ("Crédito", "Préstamos al consumo (real)", "bcra", [114, 115], True, True),
    ("Crédito", "Préstamos comerciales (real)", "bcra", [110, 111], True, True),
    ("Sector externo", "Exportaciones FOB", "ds", "75.3_IETG_0_M_31", False, False),
    ("Sector externo", "Importaciones CIF", "ds", "76.3_ITG_0_M_17", False, False),
    ("Empleo", "Empleo privado formal (SIPA)", "ds", "152.1_TL_SIN_EST_2009_M_13", True, False),
]


SIPA_PAGINA = "https://www.argentina.gob.ar/trabajo/estadisticas/situacion-y-evolucion-del-trabajo-registrado"


def sipa_privado_desest():
    """Asalariados privados registrados, serie desestacionalizada (Excel de la Secretaría de Trabajo, cuadro T.2.2).
    Sale antes que la serie de datos.gob.ar."""
    import re as _re
    html_ = get_bytes(SIPA_PAGINA).decode("utf-8", "ignore")
    links = sorted(set(_re.findall(r"/sites/default/files/trabajoregistrado_(\d{4})_estadisticas\.xlsx", html_)))
    if not links:
        return {}
    filas = leer_hoja_xlsx(get_bytes(f"https://www.argentina.gob.ar/sites/default/files/trabajoregistrado_{links[-1]}_estadisticas.xlsx"), "T.2.2")
    out = {}
    for f in filas:
        try:
            a_, v_ = str(f["A"]).strip().rstrip("*").strip().lower(), float(f["B"])
        except (KeyError, ValueError):
            continue
        try:  # fecha como número de Excel o como texto "ago-26"
            d = dt.date(1899, 12, 30) + dt.timedelta(days=int(float(a_)))
            out[d.strftime("%Y-%m")] = v_
        except ValueError:
            m_ = _re.match(r"([a-záé]{3})[a-z]*[-/ ]?(\d{2,4})$", a_)
            meses = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
            if m_ and m_.group(1)[:3] in meses:
                y_ = int(m_.group(2)); y_ = y_ + 2000 if y_ < 100 else y_
                out[f"{y_}-{meses.index(m_.group(1)[:3]) + 1:02d}"] = v_
    return out


def sipa_remuneracion():
    """Remuneración promedio de los asalariados registrados del sector privado, sin estacionalidad, a valores
    corrientes (Excel de la Secretaría de Trabajo, cuadro A.4, columna "Remuneración promedio - sin estacionalidad")."""
    import re as _re
    html_ = get_bytes(SIPA_PAGINA).decode("utf-8", "ignore")
    links = sorted(set(_re.findall(r"/sites/default/files/trabajoregistrado_(\d{4})_estadisticas\.xlsx", html_)))
    if not links:
        return {}
    filas = leer_hoja_xlsx(get_bytes(f"https://www.argentina.gob.ar/sites/default/files/trabajoregistrado_{links[-1]}_estadisticas.xlsx"), "A.4")
    meses = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
    out = {}
    for f in filas:
        try:
            a_, v_ = str(f["A"]).strip().rstrip("*").strip().lower(), float(f["E"])
        except (KeyError, ValueError, TypeError):
            continue
        try:  # fecha como número de Excel o como texto "sep-26"
            d = dt.date(1899, 12, 30) + dt.timedelta(days=int(float(a_)))
            out[d.strftime("%Y-%m")] = round(v_, 2)
        except ValueError:
            m_ = _re.match(r"([a-záé]{3})[a-z]*[-/ ]?(\d{2,4})$", a_)
            if m_ and m_.group(1)[:3] in meses:
                y_ = int(m_.group(2)); y_ = y_ + 2000 if y_ < 100 else y_
                out[f"{y_}-{meses.index(m_.group(1)[:3]) + 1:02d}"] = round(v_, 2)
    return {k: out[k] for k in sorted(out)}


def semaforo(hoy, infl_mensual, extra=None, manual=None):
    desde = f"{hoy.year - 3}-01-01"
    ids = [x[3] for x in SEMAFORO if x[2] == "ds"]
    j = get_json(SERIES_URL.format(ids=",".join(ids + ["148.3_INIVELNAL_DICI_M_26"])) + f"&start_date={desde}")
    cols = {m["field"]["id"]: i for i, m in enumerate(j["meta"]) if "field" in m}
    serie_ds = {sid: {r[0][:7]: r[cols[sid]] for r in j["data"] if r[cols[sid]] is not None} for sid in ids}
    ipc = {r[0][:7]: r[cols["148.3_INIVELNAL_DICI_M_26"]] for r in j["data"] if r[cols["148.3_INIVELNAL_DICI_M_26"]]}
    # Fuentes primarias que publican antes que datos.gob.ar
    try:  # EMAE: serie desestacionalizada del Excel del INDEC
        t_, _ = _xls_mensual(get_bytes(EMAE_TOT_URL), None, 2, [4])
        if t_[4] and max(t_[4]) > max(serie_ds.get("143.3_NO_PR_2004_A_31", {"0": 0})):
            serie_ds["143.3_NO_PR_2004_A_31"] = t_[4]
    except Exception:
        pass
    try:  # Empleo privado registrado: Excel de la Secretaría de Trabajo
        sp = sipa_privado_desest()
        if sp and max(sp) > max(serie_ds.get("152.1_TL_SIN_EST_2009_M_13") or {"0": 0}):
            serie_ds["152.1_TL_SIN_EST_2009_M_13"] = sp
    except Exception:
        pass
    completar_con_indec(serie_ds)  # comercio exterior y demás series con Excel del INDEC más nuevo
    nombre_id = {x[1]: x[3] for x in SEMAFORO if x[2] == "ds"}
    for nom, meses in (manual or {}).items():  # datos cargados a mano en config.json ("semaforo_manual")
        sid = nombre_id.get(nom)
        if sid and isinstance(meses, dict):
            for mes, v in meses.items():
                if v is not None and mes not in serie_ds.get(sid, {}):
                    serie_ds.setdefault(sid, {})[mes] = float(v)
    for x in infl_mensual:  # extiende el IPC con los meses que datos.gob.ar todavía no cargó
        if x["mes"] not in ipc and _mes_ant(x["mes"]) in ipc:
            ipc[x["mes"]] = ipc[_mes_ant(x["mes"])] * (1 + x["valor"] / 100)
    out = []
    for grupo, nombre, fuente, sid, sa, real in SEMAFORO:
        try:
            if fuente == "ds":
                s_ = serie_ds.get(sid, {})
            elif fuente == "extra":
                s_ = dict((extra or {}).get(sid, []))
            else:  # stock diario de préstamos -> promedio mensual, solo meses completos
                tot = {}
                for var in sid:
                    pm = promedio_mensual((x["fecha"], x["valor"]) for x in serie(var, desde))
                    for k, v in pm.items():
                        tot[k] = tot.get(k, 0) + v
                s_ = {k: v for k, v in tot.items() if k < hoy.strftime("%Y-%m")}
            if real:
                s_ = {k: v / ipc[k] for k, v in s_.items() if k in ipc}
            ks = sorted(s_)
            if len(ks) < 15:
                continue
            v = [s_[k] for k in ks]
            prom = lambda a: sum(a) / len(a)
            u = ks[-1]
            ia_k = f"{int(u[:4]) - 1}{u[4:]}"
            ia = (s_[u] / s_[ia_k] - 1) * 100 if ia_k in s_ else None
            ult3, ant3 = ks[-3:], [f"{int(k[:4]) - 1}{k[4:]}" for k in ks[-3:]]
            ia3 = (prom([s_[k] for k in ult3]) / prom([s_[k] for k in ant3]) - 1) * 100 if all(k in s_ for k in ant3) else None
            fila = {"grupo": grupo, "nombre": nombre, "mes": u, "sa": sa, "ia": ia, "ia3": ia3}
            if sa:
                fila.update({"mm": (v[-1] / v[-2] - 1) * 100, "tt": (prom(v[-3:]) / prom(v[-6:-3]) - 1) * 100,
                             "ud": (v[-1] / prom(v[-4:-1]) - 1) * 100})
            fila["sem"] = fila.get("ud") if sa else ia3
            out.append(fila)
        except Exception as e:
            aviso(f"semáforo: no se pudo calcular {nombre} ({e})")
    return out


# ---------- Mora (irregularidad) del crédito: anexo del Informe sobre Bancos del BCRA ----------
MORA_URL = "https://www.bcra.gob.ar/archivos/Pdfs/PublicacionesEstadisticas/informes/informe-bancos-anexo.xlsx"


def leer_hoja_xlsx(datos, nombre):
    """Lee una hoja de un .xlsx (sin librerías externas). Devuelve lista de filas {columna: valor}."""
    import io, re as _re, zipfile, html as _h
    z = zipfile.ZipFile(io.BytesIO(datos))
    sst = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in _re.findall(r"<si>(.*?)</si>", z.read("xl/sharedStrings.xml").decode("utf-8"), _re.S):
            sst.append(_h.unescape("".join(_re.findall(r"<t[^>]*>(.*?)</t>", si, _re.S))))
    wb = z.read("xl/workbook.xml").decode("utf-8")
    rels = dict(_re.findall(r'Id="(rId\d+)"[^>]*Target="([^"]+)"', z.read("xl/_rels/workbook.xml.rels").decode("utf-8")))
    rid = next(r for n, r in _re.findall(r'<sheet [^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', wb) if _h.unescape(n) == nombre)
    xml = z.read("xl/" + rels[rid].lstrip("/").replace("xl/", "")).decode("utf-8")
    filas = []
    for fila in _re.findall(r"<row [^>]*>(.*?)</row>", xml, _re.S):
        d = {}
        for col, attrs, val in _re.findall(r'<c r="([A-Z]+)\d+"([^>]*?)(?:/>|>(?:<f>.*?</f>)?(?:<v>([^<]*)</v>)?(?:<is>.*?</is>)?</c>)', fila, _re.S):
            if val == "":
                continue
            d[col] = sst[int(val)] if 't="s"' in attrs else val
        filas.append(d)
    return filas


def _col_idx(c):
    n = 0
    for ch in c:
        n = n * 26 + ord(ch) - 64
    return n


def mora_credito():
    """Ratio de irregularidad mensual (desde 2010): total sector privado, familias, empresas y líneas de familias."""
    filas = leer_hoja_xlsx(get_bytes(MORA_URL), "Calidad de Cartera (por líneas)")
    secciones = {"1. Total Sector Privado": "total", "2. Familias - Total": "familias", "3. Empresas - Total": "empresas"}
    out, actual, fechas = {}, None, None
    for f in filas:
        a = str(f.get("A", "")).strip()
        if a in secciones:
            actual, fechas = secciones[a], None
            continue
        if a.startswith(("1.1", "2.1", "3.1")):
            actual = None
        if actual and a == "En porcentaje":  # fila de fechas (números de serie de Excel)
            fechas = {c: (dt.date(1899, 12, 30) + dt.timedelta(days=int(float(v)))).strftime("%Y-%m")
                      for c, v in f.items() if c != "A" and _re_num(v)}
            continue
        if actual and fechas and a in ("Cartera irregular total", "Personales", "Tarjetas de crédito", "Documentos", "Adelantos"):
            clave = actual if a == "Cartera irregular total" else f"{actual}_{a.split()[0].lower()}"
            if clave not in out:
                out[clave] = sorted((fechas[c], round(float(v), 2)) for c, v in f.items() if c in fechas and _re_num(v))
            if a == "Cartera irregular total" and actual == "total":
                pass
    return out


def _re_num(v):
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


def pobreza_indec(hoy):
    """Cuadro 1 del informe de pobreza del INDEC (personas pobres e indigentes, 2S-2016 en adelante).
    El archivo cambia de nombre en cada publicación (marzo y septiembre): se prueba del más nuevo al más viejo."""
    import xlrd
    for y in range(hoy.year, hoy.year - 3, -1):
        for mm in ("09", "03"):
            if dt.date(y, int(mm), 1) > hoy:
                continue
            try:
                datos = get_bytes(f"https://www.indec.gob.ar/ftp/cuadros/sociedad/cuadros_informe_pobreza_{mm}_{str(y)[2:]}.xls")
                hoja = xlrd.open_workbook(file_contents=datos).sheet_by_name("Cuadro 1")
            except Exception:
                continue
            enc = next(r for r in range(hoja.nrows) if str(hoja.cell_value(r, 0)).strip().lower() == "indicador")
            cols = []
            for c in range(1, hoja.ncols):
                t = str(hoja.cell_value(enc, c)).lower()
                ma = __import__("re").search(r"(20\d\d)", t)
                anio = ma.group(1) if ma else ""
                if anio:
                    sem = 1 if ("1er" in t or "primer" in t) else 2
                    cols.append((c, f"{sem}S-{anio[2:]}", f"{anio}-07-01" if sem == 1 else f"{int(anio) + 1}-01-01"))
            out, bloque = {}, None
            for r in range(enc + 1, hoja.nrows):
                a = str(hoja.cell_value(r, 0)).strip().lower()
                if a in ("pobreza", "indigencia"):
                    bloque = a
                elif a.startswith("personas") and bloque and bloque not in out:
                    out[bloque] = [[et, round(float(hoja.cell_value(r, c)), 1), f] for c, et, f in cols
                                   if isinstance(hoja.cell_value(r, c), float) or str(hoja.cell_value(r, c)).replace(".", "").isdigit()]
            if out.get("indigencia"):
                return out
    return {}


def dolares_de_bonos(hoy):
    """MEP y CCL implícitos en el AL30 (precio en pesos / precio en dólares MEP o cable), al cierre de cada rueda
    y el último precio de hoy. Es la convención del mercado y, a diferencia de otras fuentes, cada dato queda en su fecha."""
    serie = {}
    h = {t: {x["date"]: x["c"] for x in get_json(HIST_BONO_URL.format(t=t)) if isinstance(x, dict) and x.get("c")}
         for t in ("AL30", "AL30D", "AL30C")}
    ant = None
    for f in sorted(h["AL30"]):
        if f in h["AL30D"] and f in h["AL30C"]:
            mep_, ccl_ = h["AL30"][f] / h["AL30D"][f], h["AL30"][f] / h["AL30C"][f]
            # descarta datos erróneos de la fuente (precios mal cargados): CCL/MEP absurdo o salto de más del 25 % en un día
            if not (0.85 < ccl_ / mep_ < 1.6) or (ant and not (0.75 < mep_ / ant < 1.33)):
                continue
            serie[f] = (mep_, ccl_)
            ant = mep_
    # El histórico de data912 a veces llega con días de atraso: se completa con lo que el tablero guardó en cada rueda
    arch = os.path.join(BASE, "historial_dolares.json")
    try:
        with open(arch, encoding="utf-8") as f:
            propio = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        propio = {}
    for f, (mep_, ccl_) in propio.items():
        serie.setdefault(f, (mep_, ccl_))
    try:  # precio del momento (la rueda en curso todavía no figura en el histórico)
        v = {x["symbol"]: x for x in get_json(BONOS_URL)}
        if all(v.get(t, {}).get("c") for t in ("AL30", "AL30D", "AL30C")) and hoy.weekday() < 5:
            par = (v["AL30"]["c"] / v["AL30D"]["c"], v["AL30"]["c"] / v["AL30C"]["c"])
            serie[hoy.isoformat()] = par
            propio[hoy.isoformat()] = [round(par[0], 4), round(par[1], 4)]
            propio = {k: x for k, x in sorted(propio.items()) if k > (hoy - dt.timedelta(days=120)).isoformat()}
            with open(arch, "w", encoding="utf-8") as f:
                json.dump(propio, f, indent=1)
    except Exception:
        pass
    return dict(sorted(serie.items()))


def _dia_habil_anterior(f):
    d = dt.date.fromisoformat(f) - dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d.isoformat()


SURTIDORES_URL = "https://surtidores.com.ar/precios/"  # tablas mensuales de precios YPF en CABA


def nafta_ypf_caba():
    """Precio mensual de la nafta súper y premium de YPF en CABA (Surtidores.com.ar)."""
    import html as _h, re as _re
    s_ = get_bytes(SURTIDORES_URL).decode("utf-8", "ignore")
    t = _re.sub(r"\s+", " ", _h.unescape(_re.sub(r"<[^>]+>", " ", _re.sub(r"<script.*?</script>|<style.*?</style>", " ", s_, flags=_re.S))))
    seg = t[t.find("Tabla de precios"):][:12000]
    meses = "Enero Febrero Marzo Abril Mayo Junio Julio Agosto Septiembre Octubre Noviembre Diciembre"
    partes = _re.split(r"(?:Tabla de precios )?(20\d\d) " + meses, seg)
    out = {"super": {}, "premium": {}}
    for k in range(1, len(partes), 2):
        y, cuerpo = int(partes[k]), partes[k + 1]
        for prod, clave in (("Super", "super"), ("Premium", "premium")):
            m = _re.search(prod + r" ((?:[\d\.,]+ ?){1,12})", cuerpo)
            if m:
                for i, v in enumerate(m.group(1).split()):
                    v = v.replace(",", ".")
                    if v.count(".") > 1:
                        v = v.replace(".", "", v.count(".") - 1)
                    out[clave][f"{y}-{i + 1:02d}"] = float(v)
    return {k: dict(sorted(v.items())) for k, v in out.items()}


APERTURAS_URL = "https://www.indec.gob.ar/ftp/cuadros/economia/sh_ipc_aperturas.xls"
RUBROS_RELATIVOS = [
    ("Electricidad, gas y otros combustibles", "Electricidad y gas"), ("Transporte público", "Transporte público"),
    ("Alquiler de la vivienda", "Alquiler de la vivienda"), ("Restaurantes y comidas fuera del hogar", "Restaurantes y comidas fuera del hogar"),
    ("Combustibles y lubricantes para vehículos de uso del hogar", "Nafta y combustibles"), ("Gastos de prepagas", "Prepagas"),
    ("Servicios de telefonía e internet", "Teléfono e internet"), ("Educación", "Educación"), ("Carnes y derivados", "Carnes"),
    ("Leche, productos lácteos y huevos", "Leche, lácteos y huevos"), ("Azúcar, dulces, chocolate, golosinas, etc,", "Azúcar, dulces y golosinas"),
    ("Bebidas alcohólicas", "Bebidas alcohólicas"), ("Adquisición de vehículos", "Compra de vehículos"), ("Pan y cereales", "Pan y cereales"),
    ("Frutas", "Frutas"), ("Productos medicinales, artefactos y equipos para la salud", "Salud: medicamentos y productos"),
    ("Calzado", "Calzado"), ("Prendas de vestir y materiales", "Ropa")]


def precios_relativos(base, gasto):
    """Cambio del gasto mensual por rubro de un hogar del GBA que consume lo mismo que en el mes base:
    peso del rubro (canasta del IPC actualizada al mes base) x variación de su precio real x gasto mensual de hoy."""
    import xlrd
    libro = xlrd.open_workbook(file_contents=get_bytes(APERTURAS_URL))
    s_, w_ = libro.sheet_by_name("Índices aperturas"), libro.sheet_by_name("Ponderaciones")
    enc = next(r for r in range(15) if str(s_.cell_value(r, 0)).strip().startswith("Región GBA"))
    fechas = {c: (dt.date(1899, 12, 30) + dt.timedelta(days=int(float(s_.cell_value(enc, c))))).strftime("%Y-%m")
              for c in range(1, s_.ncols) if isinstance(s_.cell_value(enc, c), float)}
    idx = {}
    for r in range(enc + 1, s_.nrows):
        n = str(s_.cell_value(r, 0)).strip()
        if n.startswith("Región"):
            break
        if n:
            idx[n] = {fechas[c]: s_.cell_value(r, c) for c in fechas if isinstance(s_.cell_value(r, c), float)}
    norm = lambda x: x.replace(",", "").replace(".", "").strip().lower()
    pesos = {}
    for r in range(w_.nrows):  # tabla "según principales aperturas", columna GBA
        n = str(w_.cell_value(r, 0)).strip()
        if n and isinstance(w_.cell_value(r, 1), float) and norm(n) not in pesos and r > 20:
            pesos[norm(n)] = w_.cell_value(r, 1)
    gen = idx["Nivel general"]
    hoy_m = max(gen)
    out = []
    for clave, nombre in RUBROS_RELATIVOS:
        I = idx.get(clave)
        if not I or norm(clave) not in pesos or base not in I or hoy_m not in I:
            continue
        cuota = pesos[norm(clave)] * I[base] / gen[base]
        real = (I[hoy_m] / I[base]) / (gen[hoy_m] / gen[base]) - 1
        out.append({"rubro": nombre, "pesos": round(cuota * real * gasto), "real": round(real * 100, 1)})
    return {"base": base, "mes": hoy_m, "gasto": gasto, "rubros": sorted(out, key=lambda x: -x["pesos"])}


def rendimientos_anio(hoy, inflacion, cfg_r):
    """Rendimiento en pesos desde el último cierre del año anterior de varios activos, con la inflación del período."""
    ini = f"{hoy.year - 1}-12-31"
    desde = f"{hoy.year - 1}-12-01"
    base = lambda serie_: max((x for x in serie_ if x[0] <= ini), default=None)
    out, avisos_r = [], []
    mep = sorted(DOLARES_BONOS.items())
    mep_en = lambda f: max(((k, v[0]) for k, v in mep if k <= f), default=(None, None))[1]
    mep0, mep1 = mep_en(ini), mep[-1][1][0] if mep else None

    def agregar(nombre, v0, v1, tipo):
        if v0 and v1:
            out.append({"activo": nombre, "rend": round((v1 / v0 - 1) * 100, 1), "tipo": tipo})

    def yahoo(t):
        r = get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(t)}?range=2y&interval=1d")["chart"]["result"][0]
        return sorted((dt.datetime.fromtimestamp(a, dt.timezone.utc).date().isoformat(), c)
                      for a, c in zip(r["timestamp"], r["indicators"]["quote"][0]["close"]) if c)
    try:
        md = sorted(merval_datos(hoy)[0].items())
        agregar("Merval", base(md)[1], md[-1][1], "acciones")
    except Exception as e:
        avisos_r.append(f"Merval ({e})")
    for nombre, t, en_usd in (("S&P 500 (SPY)", "SPY", True), ("Bitcoin", "BTC-USD", True)):
        try:
            y = yahoo(t)
            b0 = base(y)
            if not b0 or len(y) < 20:
                raise ValueError("Yahoo no devolvió el histórico")
            if en_usd:
                agregar(nombre, b0[1] * mep0, y[-1][1] * mep1, "acciones" if t != "BTC-USD" else "cripto")
            else:
                agregar(nombre, b0[1], y[-1][1], "acciones")
        except Exception as e:
            if t != "^MERV":  # la serie del Merval de Yahoo falla seguido: se omite sin avisar
                avisos_r.append(f"{nombre} ({e})")
    # Bonos en dólares: precio en pesos + cupones y amortizaciones cobrados (pasados a pesos al MEP del día de pago)
    for t in ("GD30", "AL30"):
        try:
            h = sorted((x["date"], x["c"]) for x in get_json(HIST_BONO_URL.format(t=t)) if isinstance(x, dict) and x.get("c"))
            vivo = {x["symbol"]: x for x in get_json(BONOS_URL)}.get(t)
            p1 = vivo["c"] if vivo and vivo.get("c") else h[-1][1]
            b0 = base(h)
            cobrado = sum((cup + am) * (mep_en(f.isoformat()) or mep1) for f, cup, am, _r in flujos_bono(t) if ini < f.isoformat() <= hoy.isoformat())
            agregar(t, b0[1], p1 + cobrado, "bonos")
        except Exception as e:
            avisos_r.append(f"{t} ({e})")
    # Dólares
    try:
        o = serie(4, desde)
        agregar("Dólar oficial", base([(x["fecha"], x["valor"]) for x in o])[1], o[-1]["valor"], "dolar")
    except Exception as e:
        avisos_r.append(f"dólar oficial ({e})")
    agregar("Dólar MEP", mep0, mep1, "dolar")
    try:  # ArgentinaDatos guarda cada cierre con fecha del día siguiente
        bl = sorted((x["fecha"], float(x["venta"])) for x in get_json(DOLARES_URL.format(casa="blue")) if x.get("venta"))
        b0 = min((x for x in bl if x[0] > ini), default=None)
        b1 = json.load(open(BLUE_ARCHIVO, encoding="utf-8")) if os.path.exists(BLUE_ARCHIVO) else {}
        agregar("Dólar blue", b0[1] if b0 else None, (list(b1.values())[-1] if b1 else bl[-1][1]), "dolar")
    except Exception as e:
        avisos_r.append(f"dólar blue ({e})")
    # Plazo fijo tradicional (renovando a la tasa promedio a 30 días) y UVA
    try:
        tasas = serie(12, desde)
        acum, ultima = 1.0, None
        d = dt.date.fromisoformat(ini) + dt.timedelta(days=1)
        tmap = {x["fecha"]: x["valor"] for x in tasas}
        while d <= hoy:
            f = d.isoformat()
            ultima = tmap.get(f, ultima) or max((x for x in tasas if x["fecha"] <= f), key=lambda x: x["fecha"], default={"valor": 0})["valor"]
            acum *= 1 + ultima / 100 / 365
            d += dt.timedelta(days=1)
        out.append({"activo": "Plazo fijo", "rend": round((acum - 1) * 100, 1), "tipo": "pesos"})
    except Exception as e:
        avisos_r.append(f"plazo fijo ({e})")
    try:
        u = serie(31, desde)
        u0 = base([(x["fecha"], x["valor"]) for x in u])
        u1 = max((x for x in u if x["fecha"] <= hoy.isoformat()), key=lambda x: x["fecha"])
        dias = (hoy - dt.date.fromisoformat(ini)).days
        agregar("Plazo fijo UVA", u0[1], u1["valor"] * (1 + 0.01 * dias / 365), "pesos")  # UVA + 1 % anual
    except Exception as e:
        avisos_r.append(f"plazo fijo UVA ({e})")
    try:  # Boncap T15E7: el histórico no está en la fuente, el precio base se carga en config.json
        pb = cfg_r.get("T15E7_precio_base")
        if pb:
            vivo = {x["symbol"]: x for x in get_json(BONOS_URL)}.get("T15E7")
            agregar("Boncap T15E7", float(pb), vivo["c"] if vivo else None, "pesos")
    except Exception as e:
        avisos_r.append(f"T15E7 ({e})")
    # Inflación del período: oficial hasta el último mes publicado + estimación proporcional del mes en curso
    infl = None
    m_ = [x for x in inflacion.get("mensual", []) if x["mes"].startswith(str(hoy.year))]
    if m_:
        acum = 1.0
        for x in m_:
            acum *= 1 + x["valor"] / 100
        oficial = (acum - 1) * 100
        ult = m_[-1]
        y_, mm_ = int(ult["mes"][:4]), int(ult["mes"][5:])
        sig = dt.date(y_ + (mm_ == 12), mm_ % 12 + 1, 1)
        if hoy >= sig:
            dias_mes = ((sig.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - sig).days
            acum *= 1 + ult["valor"] / 100 * ((hoy - sig).days + 1) / dias_mes
        infl = {"oficial": round(oficial, 1), "hasta": ult["mes"], "estimada": round((acum - 1) * 100, 1)}
    return {"desde": ini, "activos": sorted(out, key=lambda x: x["rend"]), "inflacion": infl}, avisos_r


def serie_larga(var_id, desde, hasta):
    """Serie diaria del BCRA en tramos (la API devuelve hasta 3000 datos por consulta)."""
    out, d = [], dt.date.fromisoformat(desde)
    fin = dt.date.fromisoformat(hasta)
    while d <= fin:
        h = min(d + dt.timedelta(days=2900), fin)
        j = get_json(f"https://api.bcra.gob.ar/estadisticas/v4.0/Monetarias/{var_id}?desde={d.isoformat()}&hasta={h.isoformat()}&limit=3000")
        out += [(x["fecha"], float(x["valor"])) for x in j["results"][0]["detalle"]]
        d = h + dt.timedelta(days=1)
    return sorted(out)


def base_amplia_real(hoy, ipc_m):
    """Base monetaria amplia (base + LEBAC/NOBAC + LELIQ + pases pasivos; aparte, con LEFI) en términos reales,
    promedio mensual, índice noviembre 2023 = 100."""
    componentes = {"base": 15, "lebac": 156, "leliq": 155, "pases": 152, "lefi": 196}
    mens, ult_dia = {}, None
    for k, v in componentes.items():
        sl = serie_larga(v, "2003-01-01", hoy.isoformat())
        if k == "base" and sl:
            ult_dia = sl[-1][0]
        mens[k] = promedio_mensual(sl)
    meses = sorted(m for m in mens["base"] if m in ipc_m)
    amplia, con_lefi = {}, {}
    for m in meses:
        a = sum(mens[k].get(m, 0) for k in ("base", "lebac", "leliq", "pases"))
        amplia[m] = a / ipc_m[m]
        if mens["lefi"].get(m):
            con_lefi[m] = (a + mens["lefi"][m]) / ipc_m[m]
    b = amplia["2023-11"]
    return {"amplia": [[m, round(v / b * 100, 1)] for m, v in amplia.items()],
            "lefi": [[m, round(v / b * 100, 1)] for m, v in con_lefi.items()],
            "ultimo_dia": ult_dia}


def desestacionalizar(serie, periodo=12):
    """Ajuste estacional simple (razón a la media móvil centrada, factores promedio por mes o trimestre)."""
    ks = sorted(serie)
    v = [serie[k] for k in ks]
    h, ratios = periodo // 2, {}
    for i in range(h, len(v) - h):
        mm = (sum(v[i - h:i + h]) + sum(v[i - h + 1:i + h + 1])) / (2 * periodo)
        ratios.setdefault(i % periodo, []).append(v[i] / mm)
    f = {k: sum(x) / len(x) for k, x in ratios.items()}
    media = sum(f.values()) / periodo
    return {k: v[i] / (f[i % periodo] / media) for i, k in enumerate(ks)}


def series_ds(ids, desde=None):
    j = get_json(SERIES_URL.format(ids=",".join(ids)) + (f"&start_date={desde}" if desde else ""))
    cols = {m.get("field", {}).get("id"): i for i, m in enumerate(j["meta"])}
    return completar_con_indec({i: {r[0][:7]: r[cols[i]] for r in j["data"] if r[cols[i]] is not None} for i in ids})


def indicadores_extra():
    """Sectores del EMAE, consumo privado, balanza energética, regulados vs núcleo, resultado fiscal y PBI."""
    out, av = {}, []
    try:
        S = {"Agro": "11.3_ISOM_2004_M_39", "Industria": "11.3_VMASD_2004_M_23", "Comercio": "11.3_AGCS_2004_M_41",
             "Energía y minería": "11.3_ISD_2004_M_26", "Construcción": "11.3_VMATC_2004_M_12"}
        d = series_ds(list(S.values()), "2012-01-01")
        sec = {}
        for n, i in S.items():
            a = desestacionalizar(d[i])
            b = a.get("2023-11")
            sec[n] = [[k, round(a[k] / b * 100, 1)] for k in sorted(a) if k >= "2023-09"]
        out["sectores"] = sec
    except Exception as e:
        av.append(f"sectores del EMAE ({e})")
    try:
        c = series_ds(["4.2_MGCP_2004_T_25"], "2010-01-01")["4.2_MGCP_2004_T_25"]
        a = desestacionalizar(c, 4)
        b = a.get("2017-01")
        tri = lambda k: f"{['I', 'II', 'III', 'IV'][(int(k[5:7]) - 1) // 3]}-{k[2:4]}"
        out["consumo"] = [[tri(k), round(a[k] / b * 100, 1), k] for k in sorted(a) if k >= "2017-01"]
    except Exception as e:
        av.append(f"consumo privado ({e})")
    try:
        d = series_ds(["75.3_ITCE_0_M_30", "74.3_IICL_0_M_42"], "2003-01-01")
        x, m = d["75.3_ITCE_0_M_30"], d["74.3_IICL_0_M_42"]
        ks = sorted(k for k in x if k in m)
        out["energia_bal"] = [[ks[i], round(sum(x[k] - m[k] for k in ks[i - 11:i + 1]))] for i in range(11, len(ks))]
    except Exception as e:
        av.append(f"balanza energética ({e})")
    try:
        d = series_ds(["148.3_IREGULANAL_DICI_M_22", "148.3_INIVELNAL_DICI_M_26"], "2016-12-01")
        r, n = d["148.3_IREGULANAL_DICI_M_22"], d["148.3_INIVELNAL_DICI_M_26"]
        b = r["2019-06"] / n["2019-06"]   # jun-19 = 1, como el gráfico de Econométrica
        out["regulados"] = [[k, round(r[k] / n[k] / b, 3)] for k in sorted(r) if k in n]
    except Exception as e:
        av.append(f"precios regulados ({e})")
    try:   # precio relativo de los autos: "Adquisición de vehículos" / Nivel general, IPC GBA del INDEC (jun-19 = 100)
        import csv, io
        req = urllib.request.Request("https://www.indec.gob.ar/ftp/cuadros/economia/serie_ipc_aperturas.csv",
                                     headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            txt = resp.read().decode("latin-1")
        ix = {"0": {}, "07.1": {}}
        for f in csv.DictReader(io.StringIO(txt), delimiter=";"):
            c = (f.get("Codigo") or "").strip()
            if c in ix and (f.get("Region") or "").strip() == "GBA" and f.get("Indice_IPC") not in (None, "", "NA"):
                p_ = f["Periodo"].strip()
                ix[c][f"{p_[:4]}-{p_[4:6]}"] = float(f["Indice_IPC"].replace(",", "."))
        v, gn = ix["07.1"], ix["0"]
        b0 = v["2019-06"] / gn["2019-06"]
        out["vehiculos"] = [[k, round(v[k] / gn[k] / b0 * 100, 1)] for k in sorted(v) if k in gn]
    except Exception as e:
        av.append(f"precio relativo de los autos ({e})")
    try:
        d = series_ds(["452.3_RESULTADO_ERO_0_M_20_25", "452.3_RESULTADO_RIO_0_M_18_54"], "2016-01-01")
        fin, pri = d["452.3_RESULTADO_ERO_0_M_20_25"], d["452.3_RESULTADO_RIO_0_M_18_54"]
        pib = series_ds(["9.2_PPC_2004_T_22"], "2015-01-01")["9.2_PPC_2004_T_22"]
        # la serie trimestral del PBI nominal está anualizada: el PBI de un año es el promedio de sus 4 trimestres
        def pib_12m(k):  # PBI de los 4 trimestres que terminan en el de k (o el último disponible)
            q = sorted(x for x in pib if x <= k)
            return sum(pib[x] for x in q[-4:]) / 4 if len(q) >= 4 else None
        anual = []
        for y in range(2016, 2100):
            ms = [f"{y}-{m:02d}" for m in range(1, 13)]
            if not all(m in fin for m in ms):
                break
            pb = sum(pib.get(f"{y}-{m:02d}", 0) for m in (1, 4, 7, 10)) / 4
            if pb:
                anual.append([str(y), round(sum(fin[m] for m in ms) / pb * 100, 2), round(sum(pri[m] for m in ms) / pb * 100, 2)])
        ks = sorted(fin)
        u = ks[-1]
        f12 = sum(fin[k] for k in ks[-12:]); p12 = sum(pri[k] for k in ks[-12:])
        pb12 = pib_12m(u)
        # el PBI de los trimestres que faltan se aproxima con el último dato disponible
        movil = [u, round(f12 / pb12 * 100, 2), round(p12 / pb12 * 100, 2)] if pb12 else None
        out["fiscal"] = {"anual": anual, "movil": movil}
    except Exception as e:
        av.append(f"resultado fiscal ({e})")
    try:
        e_ = series_ds(["143.3_NO_PR_2004_A_31"], "2004-01-01")["143.3_NO_PR_2004_A_31"]
        anios = sorted({k[:4] for k in e_})
        res = []
        for y in anios[1:]:
            ms = [k for k in e_ if k[:4] == y]
            prev = [f"{int(y) - 1}{k[4:]}" for k in ms]
            if all(p in e_ for p in prev):
                g = (sum(e_[k] for k in ms) / sum(e_[p] for p in prev) - 1) * 100
                res.append([y, round(g, 1), len(ms)])
        out["pbi"] = res
    except Exception as e:
        av.append(f"crecimiento del PBI ({e})")
    return out, av


SECTORES_EMPLEO = [
    ("Agro", "11.3_ISOM_2004_M_39", "324.1_A_AGRICULTAJO__49"), ("Pesca", "11.3_VIPAA_2004_M_5", "324.1_B_PESCA_PUAJO__23"),
    ("Minería", "11.3_ISD_2004_M_26", "324.1_C_EXPLOTACAJO__44"), ("Industria", "11.3_VMASD_2004_M_23", "324.1_D_INDUSTRIAJO__41"),
    ("Electricidad, gas y agua", "11.3_ITC_2004_M_21", "324.1_E_ELECT_GAAJO__32"), ("Construcción", "11.3_VMATC_2004_M_12", "324.1_F_CONSTRUCAJO__30"),
    ("Comercio", "11.3_AGCS_2004_M_41", "324.1_G_COMERCIOAJO__26"), ("Hoteles y restaurantes", "11.3_P_2004_M_20", "324.1_H_HOTELES_AJO__38"),
    ("Transporte y comunicaciones", "11.3_EMC_2004_M_25", "324.1_I_TRANSPORAJO__58"), ("Intermediación financiera", "11.3_IM_2004_M_25", "324.1_J_INTERMEDAJO__43"),
    ("Inmobiliarias y empresariales", "11.3_SEGA_2004_M_48", "324.1_K_ACT_INMOAJO__58"), ("Administración pública", "11.3_C_2004_M_60", "324.1_L_ADM_PUB_AJO__58"),
    ("Enseñanza", "11.3_CMMR_2004_M_10", "324.1_M_ENSENIANZAJO__27"), ("Salud", "11.3_HR_2004_M_24", "324.1_N_SERVICIOAJO__42")]


EMAE_ACT_URL = "https://www.indec.gob.ar/ftp/cuadros/economia/sh_emae_actividad_base2004.xls"
EMAE_TOT_URL = "https://www.indec.gob.ar/ftp/cuadros/economia/sh_emae_mensual_base2004.xls"
# Sectores del EMAE (letra, nombre, peso en el valor agregado de 2004, año base del EMAE; INDEC)
EMAE_SECTORES = [("A", "Agro", 9.6), ("B", "Pesca", 0.4), ("C", "Minería", 5.9), ("D", "Industria", 22.4),
                 ("E", "Electricidad, gas y agua", 2.1), ("F", "Construcción", 3.6), ("G", "Comercio", 14.7),
                 ("H", "Hoteles y restaurantes", 1.7), ("I", "Transporte y comunicaciones", 7.3),
                 ("J", "Intermediación financiera", 3.7), ("K", "Inmobiliarias y empresariales", 13.0),
                 ("L", "Administración pública", 5.3), ("M", "Enseñanza", 4.2), ("N", "Salud", 3.2), ("O", "Otros servicios", 3.0)]
_MESES_ES = {m: i + 1 for i, m in enumerate(["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
                                               "Septiembre", "Octubre", "Noviembre", "Diciembre"])}
EMAE_CACHE = {}


def _xls_mensual(contenido, hoja, fila_titulos, columnas):
    """Lee un Excel del INDEC con año en la col. A y mes en la B; devuelve {columna: {AAAA-MM: valor}}."""
    import xlrd
    sh = xlrd.open_workbook(file_contents=contenido)
    sh = sh.sheet_by_name(hoja) if hoja else sh.sheet_by_index(0)
    out, anio = {c: {} for c in columnas}, None
    for r in range(fila_titulos + 1, sh.nrows):
        a, m = sh.cell_value(r, 0), str(sh.cell_value(r, 1)).strip().rstrip("*").strip()
        if isinstance(a, float) and a:
            anio = int(a)
        elif isinstance(a, str) and a.strip().rstrip("*").strip().isdigit():  # "2026*" (dato provisorio)
            anio = int(a.strip().rstrip("*").strip())
        if anio and m in _MESES_ES:
            for c in columnas:
                v = sh.cell_value(r, c)
                if isinstance(v, float):
                    out[c][f"{anio}-{_MESES_ES[m]:02d}"] = v
    return out, sh


ICA_URL = "https://www.indec.gob.ar/ftp/cuadros/economia/balanmensual.xls"
_SECTOR_ID_LETRA = {"11.3_ISOM_2004_M_39": "A", "11.3_VIPAA_2004_M_5": "B", "11.3_ISD_2004_M_26": "C", "11.3_VMASD_2004_M_23": "D",
                    "11.3_ITC_2004_M_21": "E", "11.3_VMATC_2004_M_12": "F", "11.3_AGCS_2004_M_41": "G", "11.3_P_2004_M_20": "H",
                    "11.3_EMC_2004_M_25": "I", "11.3_IM_2004_M_25": "J", "11.3_SEGA_2004_M_48": "K", "11.3_C_2004_M_60": "L",
                    "11.3_CMMR_2004_M_10": "M", "11.3_HR_2004_M_24": "N"}


def indec_reciente(sid):
    """Misma serie que datos.gob.ar pero desde el Excel del INDEC, que se publica antes (o {} si no aplica)."""
    try:
        if sid == "143.3_NO_PR_2004_A_31":
            if "tot" not in EMAE_CACHE:
                EMAE_CACHE["tot"], _ = _xls_mensual(get_bytes(EMAE_TOT_URL), None, 2, [2, 4])
            return EMAE_CACHE["tot"][4]
        if sid in ("75.3_IETG_0_M_31", "76.3_ITG_0_M_17"):
            if "ica" not in EMAE_CACHE:
                EMAE_CACHE["ica"], _ = _xls_mensual(get_bytes(ICA_URL), None, 4, [2, 7])
            return EMAE_CACHE["ica"][2 if sid.startswith("75") else 7]
        if sid in _SECTOR_ID_LETRA:
            return emae_por_letra().get(_SECTOR_ID_LETRA[sid], {})
    except Exception:
        pass
    return {}


def completar_con_indec(series):
    """Agrega a cada serie {mes: valor} los meses más nuevos que ya están en el Excel del INDEC."""
    for sid, ser in series.items():
        nuevo = indec_reciente(sid)
        if nuevo and ser:
            ult = max(ser)
            for k, v in nuevo.items():
                if k > ult:
                    ser[k] = v
    return series


def emae_por_letra():
    """Serie original de cada sector del EMAE (Excel del INDEC, sale antes que en datos.gob.ar)."""
    if "act" not in EMAE_CACHE:
        cont = get_bytes(EMAE_ACT_URL)
        import xlrd
        sh = xlrd.open_workbook(file_contents=cont).sheet_by_name("Tabla Letras")
        cols = {str(sh.cell_value(2, c)).strip()[:1]: c for c in range(2, sh.ncols) if str(sh.cell_value(2, c)).strip()[1:4].strip(" -") == ""}
        datos, _ = _xls_mensual(cont, "Tabla Letras", 2, list(cols.values()))
        EMAE_CACHE["act"] = {l: datos[c] for l, c in cols.items()}
    return EMAE_CACHE["act"]


def desest_robusta(serie, desde="2016-01"):
    """Ajuste estacional simple: factores por mes como promedio recortado de la razón a la media móvil centrada
    de 12 meses, sin 2020-2021 (pandemia) y desde 2016. Aproxima el X-13 que usan el INDEC y las consultoras."""
    ks = sorted(serie)
    v = [serie[k] for k in ks]
    rat = {}
    for i in range(6, len(v) - 6):
        if ks[i] < desde or "2020" <= ks[i][:4] <= "2021":
            continue
        mm = (sum(v[i - 6:i + 6]) + sum(v[i - 5:i + 7])) / 24
        rat.setdefault(int(ks[i][5:]), []).append(v[i] / mm)
    f = {}
    for m, x in rat.items():
        x = sorted(x)
        x = x[1:-1] if len(x) > 4 else x
        f[m] = sum(x) / len(x)
    media = sum(f.values()) / len(f)
    return {k: serie[k] / (f[int(k[5:])] / media) for k in ks}


def monitor_sectorial():
    """Por sector: variación interanual y acumulada (serie original), tendencia (promedio de las variaciones mensuales
    desestacionalizadas de los últimos 6 meses) y estado: crecimiento (> +0,2 %), estancado o caída (< −0,2 %)."""
    act = emae_por_letra()
    tot, _ = _xls_mensual(get_bytes(EMAE_TOT_URL), None, 2, [2, 4])

    def metricas(orig, sa):
        u = max(orig)
        ya = str(int(u[:4]) - 1)
        ia = (orig[u] / orig[ya + u[4:]] - 1) * 100
        ms = [k for k in orig if k[:4] == u[:4]]
        ac = (sum(orig[k] for k in ms) / sum(orig[ya + k[4:]] for k in ms) - 1) * 100
        ks = sorted(sa)[-7:]
        tr = sum(sa[ks[i]] / sa[ks[i - 1]] - 1 for i in range(1, 7)) / 6 * 100
        est = "crece" if tr > 0.2 else "cae" if tr < -0.2 else "estanca"
        return u, round(ia, 1), round(ac, 1), round(tr, 2), est

    filas = []
    for l, nombre, peso in EMAE_SECTORES:
        if l not in act:
            continue
        u, ia, ac, tr, est = metricas(act[l], desest_robusta(act[l]))
        filas.append({"s": nombre, "peso": peso, "ia": ia, "ac": ac, "tr": tr, "est": est, "aprox": l in ("A", "B")})
    u, ia, ac, tr, est = metricas(tot[2], tot[4])  # total: desestacionalizada oficial del INDEC
    orden = {"crece": 0, "estanca": 1, "cae": 2}
    filas.sort(key=lambda f: (orden[f["est"]], -f["peso"]))
    return {"hasta": u, "filas": filas, "total": {"ia": ia, "ac": ac, "tr": tr, "est": est}}


def sectores_empleo(hoy):
    """Crecimiento acumulado del año por sector (EMAE) y puestos de trabajo de cada sector (INDEC, cuenta de generación del ingreso)."""
    desde_a, desde_e = f"{hoy.year - 1}-01-01", f"{hoy.year - 2}-01-01"
    act, emp = {}, {}
    for lote in (SECTORES_EMPLEO[:7], SECTORES_EMPLEO[7:]):
        act.update(series_ds([x[1] for x in lote], desde_a))
        emp.update(series_ds([x[2] for x in lote], desde_e))
    try:  # el Excel del INDEC tiene el último mes antes que datos.gob.ar
        xl = emae_por_letra()
        for (n, ia_, ie_), l in zip(SECTORES_EMPLEO, "ABCDEFGHIJKLMN"):
            if l in xl and max(xl[l]) > max(act.get(ia_, {"0": 0})):
                act[ia_] = xl[l]
    except Exception:
        pass
    ult = min(max(act[x[1]]) for x in SECTORES_EMPLEO)
    if ult[:4] != str(hoy.year):  # a principios de año: se compara el año anterior completo
        ult = f"{hoy.year - 1}-12"
    y = ult[:4]
    meses = [f"{y}-{m:02d}" for m in range(1, int(ult[5:]) + 1)]
    q = min(max(emp[x[2]]) for x in SECTORES_EMPLEO)
    qa = f"{int(q[:4]) - 1}{q[4:]}"
    filas = []
    for n, ia, ie in SECTORES_EMPLEO:
        try:
            g = (sum(act[ia][m] for m in meses) / sum(act[ia][f"{int(y) - 1}{m[4:]}"] for m in meses) - 1) * 100
            filas.append({"s": n, "g": round(g, 1), "emp": round(emp[ie][q]), "demp": round((emp[ie][q] / emp[ie][qa] - 1) * 100, 1)})
        except (KeyError, ZeroDivisionError):
            pass
    tot = sum(f["emp"] for f in filas)
    for f in filas:
        f["sh"] = round(f["emp"] / tot * 100, 1)
    return {"hasta": ult, "trimestre": q, "total": tot, "filas": sorted(filas, key=lambda f: -f["g"])}


# ---------- Merval ----------
# El 16/10/2026 el S&P Merval fue reemplazado por el MSCI Merval, con base 100.000 ese día (el S&P Merval
# cerró en 2.843.310,56). Para la serie larga se empalma: MSCI Merval x factor = puntos del S&P Merval.
MERVAL_FACTOR = 2843310.56 / 100000
MERVAL_CAMBIO = "2026-10-16"
MERVAL_2001_2005 = {"2001-12": 295.0, "2002-01": 439.0, "2002-02": 398.0, "2002-03": 436.0, "2002-04": 388.0, "2002-05": 318.0, "2002-06": 351.0, "2002-07": 359.0, "2002-08": 375.0, "2002-09": 395.0, "2002-10": 435.0, "2002-11": 498.0, "2002-12": 525.0, "2003-01": 550.0, "2003-02": 594.0, "2003-03": 567.0, "2003-04": 636.0, "2003-05": 678.0, "2003-06": 766.0, "2003-07": 755.0, "2003-08": 713.0, "2003-09": 828.0, "2003-10": 930.0, "2003-11": 997.0, "2003-12": 1072.0, "2004-01": 1141.0, "2004-02": 1183.0, "2004-03": 1202.0, "2004-04": 1078.0, "2004-05": 953.0, "2004-06": 946.0, "2004-07": 966.0, "2004-08": 952.0, "2004-09": 1143.0, "2004-10": 1287.0, "2004-11": 1213.0, "2004-12": 1375.0, "2005-01": 1374.0, "2005-02": 1559.0, "2005-03": 1400.0, "2005-04": 1348.0, "2005-05": 1486.0, "2005-06": 1367.0, "2005-07": 1508.0}  # cierres mensuales anteriores a la serie de Ámbito
MERVAL_ARCHIVO = os.path.join(BASE, "historial_merval.json")
MERVAL_SP_ARCHIVO = os.path.join(BASE, "merval_sp_historico.json")
HACIENDA_ARCHIVO = os.path.join(BASE, "hacienda_mag.json")
MAG_PRECIOS = "https://www.mercadoagroganadero.com.ar/dll/hacienda1.dll/haciinfo000002"
MAG_CATEGORIAS = {"novillito": "NOVILLITOS EyB M. 300/390", "novillo": "NOVILLOS Mest.EyB 431/460",
                  "vaquillona": "VAQUILLONAS EyB M.270/390"}


def hacienda_mag():
    """Precio promedio por remate del novillito (EyB 300/390 kg), el novillo (mestizo EyB 431/460 kg) y la
    vaquillona (EyB 270/390 kg) en el Mercado Agroganadero de Cañuelas. Parte de hacienda_mag.json y vuelve a
    consultar los últimos 10 días hábiles (el día en curso es provisorio hasta el cierre). Devuelve, por
    categoría, [[fecha, $/kg, cabezas], ...] y la serie del dólar mayorista para pasarlo a USD."""
    import re
    with open(HACIENDA_ARCHIVO, encoding="utf-8") as f:
        guardado = json.load(f)
    S = dict(guardado["serie"])
    hoy = dt.date.today()
    dias = [hoy - dt.timedelta(days=i) for i in range(15)]
    dias = [d for d in dias if d.weekday() < 5][:10]
    patrones = {k: re.compile(r"\|\s*" + re.escape(n) + r"\s*\|([\d.,]+)\|([\d.,]+)\|([\d.,]+)\|([\d.,]+)\|([\d.]+)")
                for k, n in MAG_CATEGORIAS.items()}
    num = lambda x: float(x.replace(".", "").replace(",", "."))
    fallas, cambio = 0, False
    for d in dias:
        f_ = d.strftime("%d/%m/%Y")
        try:
            req = urllib.request.Request(MAG_PRECIOS, data=urllib.parse.urlencode({"txtFechaIni": f_, "txtFechaFin": f_}).encode(),
                                         headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                h = r.read().decode("latin-1")
        except Exception:
            fallas += 1
            continue
        t = re.sub(r"<[^>]+>", "|", h)
        t = re.sub(r"\|\s*\|+", "|", re.sub(r"[ \t]+", " ", t))
        v = {}
        for k, pat in patrones.items():
            m = pat.search(t)
            if m:
                v[k] = [round(num(m.group(3)), 3), int(m.group(5).replace(".", ""))]
        if v and S.get(d.isoformat()) != v:
            S[d.isoformat()] = v
            cambio = True
    if fallas == len(dias):
        aviso("no respondió el Mercado Agroganadero; el precio de la hacienda es el último guardado")
    if cambio:
        guardado["serie"] = {k: S[k] for k in sorted(S)}
        try:
            with open(HACIENDA_ARCHIVO, "w", encoding="utf-8") as f:
                json.dump(guardado, f, ensure_ascii=False, separators=(",", ":"))
        except OSError as e:
            print(f"Aviso: no se pudo guardar {HACIENDA_ARCHIVO} ({e})")
    ks = sorted(S)
    out = {"series": {c: [[k, S[k][c][0], S[k][c][1]] for k in ks if c in S[k]] for c in MAG_CATEGORIAS},
           "provisorio": ks[-1] == hoy.isoformat()}
    try:
        out["mayorista"] = {x["fecha"]: x["valor"] for x in serie(VAR_MAYORISTA, ks[0])}
    except Exception as e:
        aviso(f"no se pudo traer el dólar mayorista para pasar la hacienda a dólares ({e})")
    return out
ESCRITURAS_ARCHIVO = os.path.join(BASE, "escrituras_caba.json")
ESCRIBANOS_API = "https://www.colegio-escribanos.org.ar/wp-json/wp/v2/posts?categories=382&per_page=3&_fields=date,title,content"
_MESES_MIN = {m: i + 1 for i, m in enumerate("enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split())}
_MESES_MIN["setiembre"] = 9


def escrituras_caba():
    """Escrituras de compraventa en CABA por mes (Colegio de Escribanos). Parte del histórico guardado en
    escrituras_caba.json y lo completa con el Excel "Comparativo anual por mes" de los últimos informes, que trae
    el mismo mes de todos los años (con revisiones). Si el Excel no se puede leer, usa el número del texto."""
    import html as _html, re
    import xlrd
    with open(ESCRITURAS_ARCHIVO, encoding="utf-8") as f:
        guardado = json.load(f)
    S = dict(guardado["serie"])
    cambio = False
    try:
        posts = get_json(ESCRIBANOS_API)
    except Exception as e:
        posts = []
        aviso(f"no se pudieron consultar las escrituras del Colegio de Escribanos ({e}); se muestran las guardadas")
    for p in posts:
        tit = _html.unescape(p["title"]["rendered"]).lower()
        txt = _html.unescape(p["content"]["rendered"])
        m = re.search(r"(" + "|".join(_MESES_MIN) + r")\s*(?:de\s*)?(20\d\d)", tit)
        if not m:
            continue
        mes, anio = _MESES_MIN[m.group(1)], m.group(2)
        valores = {}
        for u in re.findall(r'href="([^"]+\.xlsx?)"', txt):
            nombre = u.rsplit("/", 1)[-1]
            if not re.search(r"compar\w*.anual", nombre, re.I) or re.search(r"hipotec", nombre, re.I):
                continue
            try:
                req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    libro = xlrd.open_workbook(file_contents=r.read())
                nm = m.group(1)[:3]
                # primero la hoja del mes (o "Hoja1"): algunos archivos traen hojas de otros meses
                hojas = sorted(libro.sheets(), key=lambda h: 0 if (nm in h.name.lower() or h.name.lower().startswith("hoja")) else 1)
                for h in hojas:
                    for fi in range(h.nrows):
                        fila = h.row_values(fi)
                        for i, celda in enumerate(fila[:-1]):
                            a = re.fullmatch(r"\s*A[ñn]o\s*((?:19|20)\d\d)\s*", str(celda))
                            if a:
                                try:
                                    valores[a.group(1)] = int(float(fila[i + 1]))
                                except (TypeError, ValueError):
                                    pass
                                break
                    if valores:
                        break
            except Exception as e:
                print(f"Aviso: no se pudo leer {nombre} ({e})")
            break
        if not valores:
            plano = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", txt))
            n = re.search(r"Actos de escrituras de compraventa\s*([\d.]+)", plano, re.I)
            if n:
                valores[anio] = int(n.group(1).replace(".", ""))
        for y, v in valores.items():
            k = f"{y}-{mes:02d}"
            if y >= "2011" and S.get(k) != v:
                S[k] = v
                cambio = True
    if cambio:
        guardado["serie"] = {k: S[k] for k in sorted(S)}
        try:
            with open(ESCRITURAS_ARCHIVO, "w", encoding="utf-8") as f:
                json.dump(guardado, f, ensure_ascii=False, indent=0)
        except OSError as e:
            print(f"Aviso: no se pudo guardar {ESCRITURAS_ARCHIVO} ({e})")
    return {k: S[k] for k in sorted(S)}


def _rava_merval(fecha):
    """Últimos ~10 cierres del Merval (MSCI Merval desde el 16/10/2026) desde la página histórica de Rava."""
    import html as _h, re as _re
    s_ = get_bytes(f"https://www.rava.com/cotizaciones/historico/merval/{fecha.year}/{fecha.month:02d}/{fecha.day:02d}/").decode("utf-8", "ignore")
    t = _re.sub(r"\s+", " ", _h.unescape(_re.sub(r"<[^>]+>", " ", _re.sub(r"<script.*?</script>|<style.*?</style>", " ", s_, flags=_re.S))))
    t = t[t.find("Ultimos dias"):][:1500]
    out = {}
    for d_, m_, y_, v in _re.findall(r"(\d{2})/(\d{2})/(\d{4}) ([\d\.]+)(?:,\d+)? ", t):
        out[f"{y_}-{m_}-{d_}"] = float(v.replace(".", ""))
    return out


def merval_diario(hoy):
    """Cierres diarios del Merval en puntos del S&P Merval (desde ago-2005), empalmando el MSCI Merval."""
    try:
        with open(MERVAL_ARCHIVO, encoding="utf-8") as f:
            nuevo = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        nuevo = {}
    # completa el MSCI Merval desde el cambio de índice hasta hoy, de a tramos (cada página trae ~10 ruedas)
    d = max([dt.date.fromisoformat(MERVAL_CAMBIO)] + [dt.date.fromisoformat(k) for k in nuevo])
    intentos = 0
    while d <= hoy and intentos < 30:
        objetivo = min(d + dt.timedelta(days=12), hoy)
        for atras in range(6):  # la página tiene que ser de un día hábil
            try:
                datos = _rava_merval(objetivo - dt.timedelta(days=atras))
                if datos:
                    nuevo.update({k: v for k, v in datos.items() if k >= MERVAL_CAMBIO})
                    break
            except Exception:
                continue
        d = objetivo + dt.timedelta(days=1)
        intentos += 1
    try:
        with open(MERVAL_ARCHIVO, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(nuevo.items())), f, indent=0)
    except Exception:
        pass
    # S&P Merval hasta el cambio de índice: serie cerrada que ya no cambia. Ámbito la dio de baja (404) en dic-2026,
    # así que se guarda en el repo (cierres de fin de mes 2005-2026 y el último día, 16/10/2026).
    with open(MERVAL_SP_ARCHIVO, encoding="utf-8") as f:
        serie = {k: v for k, v in json.load(f).items() if k <= MERVAL_CAMBIO}
    for k, v in nuevo.items():  # MSCI Merval llevado a puntos del S&P Merval
        if k > MERVAL_CAMBIO:
            serie[k] = v * MERVAL_FACTOR
    return dict(sorted(serie.items())), nuevo


def merval_mensual(diario):
    """Cierre de cada mes (puntos del S&P Merval), desde dic-2001."""
    m = dict(MERVAL_2001_2005)
    for k, v in diario.items():
        m[k[:7]] = v  # queda el último día de cada mes
    return dict(sorted(m.items()))


MERVAL_CACHE = {}


def merval_datos(hoy):
    if "d" not in MERVAL_CACHE:
        MERVAL_CACHE["d"], MERVAL_CACHE["n"] = merval_diario(hoy)
    return MERVAL_CACHE["d"], MERVAL_CACHE["n"]


POLY_EVENTO = "https://gamma-api.polymarket.com/events?slug=argentina-presidential-election-winner"
POLY_HIST = "https://data-api.polymarket.com/v2/prices-history?token_id={tok}&interval=max&bucket_seconds=86400&limit=1000"
SFS_URL = "https://bondterminal.com/api/sovereign-signal"


def polymarket_elecciones():
    """Probabilidad de cada candidato (mercado "Argentina Presidential Election Winner" 2027) y su historia diaria."""
    ev = get_json(POLY_EVENTO)[0]
    cands = []
    for m in ev.get("markets", []):
        if m.get("closed") or "outcomePrices" not in m:
            continue
        p = float(json.loads(m["outcomePrices"])[0])
        bid, ask = m.get("bestBid"), m.get("bestAsk")
        if bid is not None and ask is not None and float(ask) - float(bid) <= 0.1:
            p = (float(bid) + float(ask)) / 2  # punto medio, igual que muestra Polymarket
        cands.append({"nombre": m.get("groupItemTitle") or m.get("question"), "prob": round(p * 100, 1),
                      "d1": round(float(m.get("oneDayPriceChange") or 0) * 100, 1),
                      "vol": round(float(m.get("volumeNum") or 0)), "tok": json.loads(m["clobTokenIds"])[0]})
    cands.sort(key=lambda c: -c["prob"])
    for c in cands[:5]:  # historia diaria de los cinco primeros
        try:
            h = get_json(POLY_HIST.format(tok=c["tok"])).get("data", [])
            serie = {}
            for x in h:
                serie[dt.datetime.fromtimestamp(x["timestamp"], dt.timezone.utc).date().isoformat()] = round(x["price"] * 100, 1)
            c["serie"] = sorted(serie.items())[2:]  # los dos primeros días del mercado son precios de apertura sin liquidez
        except Exception as e:
            c["serie"] = []
            aviso(f"Polymarket no devolvió la historia de {c['nombre']} ({e})")
    for c in cands:
        c.pop("tok", None)
    return {"candidatos": cands, "volumen": round(float(ev.get("volume") or 0)), "fecha_eleccion": "2027-10-24",
            "url": "https://polymarket.com/es/event/argentina-presidential-election-winner"}


def sfs_paises():
    """BT-SFS (fundamentos 0-100) y spread del bono de referencia de cada país, más la curva ajustada."""
    import math
    j = get_json(SFS_URL)
    paises, pts = [], []
    for c in j.get("countries", []):
        b, f, r = c.get("bond") or {}, c.get("fit") or {}, c.get("rating") or {}
        comp = (r.get("composite") or "").replace("−", "-")
        if c.get("status") == "distressed" or comp.startswith("D"):
            cat = "DEF"
        elif not comp:
            cat = "NR"
        elif comp.startswith("A"):
            cat = "A"
        elif comp.startswith("BBB"):
            cat = "BBB"
        elif comp.startswith("BB"):
            cat = "BB"
        elif comp.startswith("B"):
            cat = "B"
        else:
            cat = "CCC"
        reg = c.get("region", "")
        region = ("latam" if "Latin" in reg else "europa" if "Europe" in reg else "mena" if "Middle East" in reg
                  else "africa" if "Africa" in reg else "asia")
        paises.append({"cod": c["countryCode"], "nombre": c.get("name"), "score": c.get("score"), "spread": b.get("spreadBps"),
                       "rating": r.get("composite"), "cat": cat, "region": region, "rank": c.get("rank"),
                       "bono": b.get("ticker"), "residuo": f.get("residualBps")})
        if f.get("fittedSpreadBps") and c.get("score") is not None:
            pts.append((c["score"], math.log(f["fittedSpreadBps"])))
    if len(pts) < 2:
        raise ValueError("sin curva ajustada")
    n = len(pts); mx = sum(x for x, _ in pts) / n; my = sum(y for _, y in pts) / n
    b_ = sum((x - mx) * (y - my) for x, y in pts) / sum((x - mx) ** 2 for x, _ in pts)
    return {"paises": paises, "curva": [my - b_ * mx, b_], "fecha": j.get("marketDate"), "version": j.get("scoreVersion")}


def dia_habil_siguiente(d):
    d += dt.timedelta(days=1)
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return d


ADRS = [("GGAL", "Grupo Galicia"), ("BMA", "Banco Macro"), ("BBAR", "BBVA Argentina"), ("SUPV", "Supervielle"),
        ("YPF", "YPF"), ("PAM", "Pampa Energía"), ("VIST", "Vista Energy"), ("TGS", "TGS"),
        ("CEPU", "Central Puerto"), ("EDN", "Edenor"), ("TEO", "Telecom"), ("LOMA", "Loma Negra"),
        ("CRESY", "Cresud"), ("IRS", "IRSA"), ("CAAP", "Corporación América"), ("TX", "Ternium"),
        ("TS", "Tenaris"), ("MELI", "Mercado Libre"), ("GLOB", "Globant"), ("BIOX", "Bioceres")]
VAR_INFL_M, VAR_INFL_IA = 27, 28  # inflación mensual e interanual (INDEC, vía BCRA)
# Futuros de commodities e índices (Yahoo Finance). factor convierte la cotización a la unidad mostrada.
MERCADOS_GLOBALES = [
    ("Índices (futuros)", [("ES=F", "S&P 500", "puntos", 1), ("NQ=F", "Nasdaq 100", "puntos", 1),
                            ("YM=F", "Dow Jones", "puntos", 1), ("RTY=F", "Russell 2000", "puntos", 1)]),
    ("Energía", [("BZ=F", "Petróleo Brent", "USD/barril", 1), ("CL=F", "Petróleo WTI", "USD/barril", 1),
                 ("NG=F", "Gas natural (Henry Hub)", "USD/MMBtu", 1)]),
    ("Metales", [("GC=F", "Oro", "USD/onza", 1), ("SI=F", "Plata", "USD/onza", 1), ("HG=F", "Cobre", "USD/libra", 1)]),
    ("Agro (Chicago)", [("ZS=F", "Soja", "USD/tonelada", 0.367437), ("ZC=F", "Maíz", "USD/tonelada", 0.393683),
                        ("ZW=F", "Trigo", "USD/tonelada", 0.367437)]),
    ("Otros", [("^VIX", "VIX (volatilidad)", "puntos", 1), ("DX-Y.NYB", "Índice dólar (DXY)", "puntos", 1),
               ("^TNX", "Bono EE.UU. 10 años", "% anual", 1), ("BTC-USD", "Bitcoin", "USD", 1)]),
]
VAR_ENCAJES, VAR_BASE = 1256, 15  # cuenta corriente en moneda extranjera en el BCRA (millones de $), base monetaria


AVISOS = []


def aviso(msg):
    """Muestra el problema en consola y lo deja anotado para mostrarlo al pie del tablero."""
    print("Aviso: " + msg)
    AVISOS.append(msg)


def leer_config():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        cfg = CONFIG_DEFECTO
        with open(CONFIG, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        print(f"Se creó {CONFIG} con los valores por defecto.")
    return cfg


def corrido_bono(t, liq):
    """Intereses corridos por cada 100 nominales originales a la fecha de liquidación."""
    fl = flujos_bono(t)
    fut = [f for f in fl if f[0] > liq]
    pas = [f for f in fl if f[0] <= liq]
    if not fut or not pas:
        return 0.0
    return fut[0][1] * _d360(pas[-1][0], liq) / max(_d360(pas[-1][0], fut[0][0]), 1)


def precio_activo(a, bonos_cache, ccl):
    f, sim = a.get("fuente"), a.get("simbolo")
    if f == "bono":
        if "d" not in bonos_cache:
            bonos_cache["d"] = {x["symbol"]: x for x in get_json(BONOS_URL)}
        tipo = a.get("precio", "sucio_mep")
        base = sim[:-1] if sim[-1:] in ("D", "C") else sim
        x = bonos_cache["d"].get(base + ("C" if tipo.endswith("ccl") else "D"))
        if not (x and x.get("c")):
            return None
        px = float(x["c"])
        if tipo.startswith("limpio"):  # precio limpio: sin intereses corridos
            px -= corrido_bono(base, dia_habil_siguiente(dt.date.today()))
        return px
    if f == "yahoo":
        return float(get_json(YAHOO_URL.format(t=urllib.parse.quote(sim)))["chart"]["result"][0]["meta"]["regularMarketPrice"])
    if f == "merval_usd":
        _d, nuevo = merval_datos(dt.date.today())
        merv = nuevo[max(nuevo)] if nuevo else _d[max(_d)] / MERVAL_FACTOR  # MSCI Merval
        # la "escala" era para el S&P Merval viejo (0,03144); con el MSCI Merval ya no hace falta y se ignora
        esc = float(a.get("escala", 1))
        if abs(esc - 0.03144) < 0.001:
            esc = 1.0
        return merv / ccl * esc if ccl else None
    return None

# Cierres informados por el BCRA que la API todavía no publicaba al armar el script.
# Se ignoran solos cuando la API ya tiene ese día.
SEED = [
    {"fecha": "2026-10-27", "compra": 0,  "reservas": 50580},
    {"fecha": "2026-10-28", "compra": 0,  "reservas": 50601},
    {"fecha": "2026-10-29", "compra": 47, "reservas": 50154, "riesgo": 741},
]


CACHE_DATOSGOB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache_datosgob.json")
_cache_dg = None
_dg_caido = []
_dg_avisado = []


def _cache_datosgob():
    global _cache_dg
    if _cache_dg is None:
        try:
            with open(CACHE_DATOSGOB, encoding="utf-8") as f:
                _cache_dg = json.load(f)
        except Exception:
            _cache_dg = {}
    return _cache_dg


def get_json(url, intentos=3):
    """Como _get_json_red, pero la API de series de datos.gob.ar se guarda en cache_datosgob.json:
    si un día esa API está caída (pasa seguido, error 521), se usa la última respuesta buena."""
    if "apis.datos.gob.ar/series" not in url:
        return _get_json_red(url, intentos)
    c = _cache_datosgob()
    try:
        if _dg_caido:  # si ya falló en esta corrida, no se espera de nuevo: directo al plan B
            raise RuntimeError("la API ya había fallado en esta actualización")
        j = _get_json_red(url, 1)
    except Exception as e:
        try:  # plan B: los mismos datos en los CSV del catálogo (infra.datos.gob.ar), que suele seguir andando
            j = _series_desde_csv(url)
            if not _dg_avisado:
                aviso(f"la API de series de datos.gob.ar no respondió ({e}); se usaron los CSV del catálogo de datos.gob.ar")
                _dg_avisado.append(1)
            _dg_caido.append(url)
            return j
        except Exception as e2:
            print(f"Aviso: tampoco anduvo el plan B de datos.gob.ar ({e2})")
        if url in c:
            if not _dg_avisado:
                _dg_avisado.append(1)
                aviso(f"la API de series de datos.gob.ar no respondió ({e}); se usaron los últimos datos guardados "
                      f"(del {c[url]['fecha']})")
            _dg_caido.append(url)
            return c[url]["json"]
        raise
    if c.get(url, {}).get("json") != j:
        c[url] = {"fecha": dt.datetime.now().strftime("%d/%m/%Y"), "json": j}
        try:
            with open(CACHE_DATOSGOB, "w", encoding="utf-8") as f:
                json.dump(c, f, ensure_ascii=False, separators=(",", ":"))
        except Exception as e2:
            print(f"Aviso: no se pudo guardar el caché de datos.gob.ar ({e2})")
    return j


_catalogo_sspm, _csv_dg = None, {}


def _series_desde_csv(url):
    """Arma la misma respuesta que la API de series ({"data": [[fecha, v1, v2...]], "meta": [...]})
    bajando los CSV de cada serie desde el catálogo de datos.gob.ar."""
    import csv, io
    global _catalogo_sspm
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    ids = q["ids"][0].split(",")
    desde = q.get("start_date", [""])[0]
    if _catalogo_sspm is None:
        req = urllib.request.Request("https://infra.datos.gob.ar/catalog/sspm/data.json", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=90) as r:
            cat = json.load(r)
        _catalogo_sspm = {fl["id"]: (di["downloadURL"], fl["title"])
                          for d in cat["dataset"] for di in d.get("distribution", [])
                          for fl in di.get("field", []) if fl.get("id") and di.get("downloadURL")}
    cols = []
    for i in ids:
        u, titulo = _catalogo_sspm[i]
        if u not in _csv_dg:
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=90) as r:
                _csv_dg[u] = list(csv.DictReader(io.StringIO(r.read().decode("utf-8-sig"))))
        serie = {}
        for f in _csv_dg[u]:
            v = (f.get(titulo) or "").strip()
            serie[f["indice_tiempo"][:10]] = float(v) if v else None
        cols.append(serie)
    fechas = sorted({f for sr in cols for f in sr if f >= desde})
    data = [[f] + [sr.get(f) for sr in cols] for f in fechas]
    while data and all(v is None for v in data[0][1:]):
        data.pop(0)
    return {"data": data[-5000:], "meta": [{}] + [{"field": {"id": i}} for i in ids]}


def _get_json_red(url, intentos=3):
    """Descarga JSON; si el servidor da un error pasajero (5xx o corte), reintenta un par de veces."""
    import time
    for i in range(intentos):
        try:
            return _get_json(url)
        except urllib.error.HTTPError as e:
            if e.code < 500 or i == intentos - 1:
                raise
        except (TimeoutError, __import__("socket").timeout):
            raise  # si la fuente no responde, no se insiste: así una fuente caída no demora todo el tablero
        except urllib.error.URLError as e:
            if "timed out" in str(e) or i == intentos - 1:
                raise
        except (ConnectionError, __import__("http.client").client.IncompleteRead):
            if i == intentos - 1:
                raise
        time.sleep(3)


def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.URLError as e:
        if isinstance(getattr(e, "reason", None), ssl.SSLError):
            # Algunos Windows no tienen la cadena de certificados del BCRA instalada
            print("Aviso: falló la verificación SSL; reintentando sin verificar el certificado.")
            with urllib.request.urlopen(req, timeout=40, context=ssl._create_unverified_context()) as r:
                return json.load(r)
        raise


def serie(var_id, desde):
    j = get_json(API.format(id=var_id, desde=desde))
    det = (j.get("results") or [{}])[0].get("detalle", [])
    return sorted(({"fecha": x["fecha"], "valor": float(x["valor"])} for x in det), key=lambda x: x["fecha"])


# ---------- Compras del día y reservas leídas de las noticias ----------
PRENSA_ARCHIVO = os.path.join(BASE, "datos_prensa.json")
PRENSA_FEEDS = ["https://www.ambito.com/rss/pages/finanzas.xml", "https://www.ambito.com/rss/pages/economia.xml",
                "https://www.infobae.com/arc/outboundfeeds/rss/category/economia/",
                "https://www.lanacion.com.ar/arc/outboundfeeds/rss/category/economia/", "https://eleconomista.com.ar/feed/"]


def _texto_url(u):
    import html as _h, re as _re
    s = get_bytes(u).decode("utf-8", "ignore")
    s = _re.sub(r"<script.*?</script>|<style.*?</style>", " ", s, flags=_re.S)
    return _re.sub(r"\s+", " ", _h.unescape(_re.sub("<[^>]+>", " ", s)))


def datos_de_prensa(fechas_buscadas):
    """Busca en notas de medios la compra diaria del BCRA y las reservas de cierre de cada fecha.
    Solo acepta un número si al menos dos medios distintos coinciden."""
    import html as _h, re as _re, email.utils
    from collections import Counter
    if not fechas_buscadas:
        return {}
    cur = r"(?:US\$|USD|U\$S|u\$s)\s?"
    pat_c = _re.compile(r"(?:compr[óo]|adquiri[óo]|sum[óo]|compras (?:netas )?(?:por|de))\s*(?:otros\s*)?" + cur +
                        r"([\d\.,]+)\s*millones(.{0,60})", _re.I)
    excl = _re.compile(r"^\s*(?:en (?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre|"
                       r"el mes|la semana|lo que va|el año|el acumulado|las últimas)|durante|acumulad|desde|entre|y el Tesoro)", _re.I)
    pat_r = _re.compile(r"reservas(?: brutas| internacionales)?[^.]{0,80}?(?:terminaron|cerraron|quedaron|finalizaron|se ubicaron|"
                        r"llegaron|alcanzaron)[^.]{0,30}?" + cur + r"([\d\.]{5,7})\s*millones", _re.I)
    pat_r2 = _re.compile(r"(?:reservas|stock bruto)[^.]{0,80}?(?:cay[óo]|cayeron|bajaron|subieron|aumentaron|crecieron|retrocedieron)"
                         r"[^.]{0,60}?(?:hasta|a)\s" + cur + r"([\d\.]{5,7})\s*millones", _re.I)
    hallazgos = {f: {"compra": [], "reservas": []} for f in fechas_buscadas}
    vistos = set()
    for feed in PRENSA_FEEDS:
        try:
            xml = get_bytes(feed).decode("utf-8", "ignore")
        except Exception:
            continue
        medio = feed.split("/")[2].replace("www.", "")
        for it in _re.findall(r"<item>(.*?)</item>", xml, _re.S):
            mt = _re.search(r"<title>(.*?)</title>", it, _re.S)
            tit = _re.sub(r"<!\[CDATA\[|\]\]>", "", mt.group(1)) if mt else ""
            tit = _h.unescape(_re.sub(r"<[^>]+>", "", tit))
            if not _re.search(r"(BCRA|Banco Central)", tit) or not _re.search(r"compr|reservas", tit, _re.I):
                continue
            link = _re.search(r"<link>(.*?)</link>", it, _re.S)
            fecha = _re.search(r"<pubDate>(.*?)</pubDate>", it)
            if not link or not fecha:
                continue
            link = _re.sub(r"<!\[CDATA\[|\]\]>", "", link.group(1)).strip()
            if link in vistos:
                continue
            vistos.add(link)
            pub = email.utils.parsedate_to_datetime(fecha.group(1)).astimezone(dt.timezone(dt.timedelta(hours=-3)))
            dia = pub.date()
            if pub.hour < 12:  # nota de la mañana: habla de la rueda anterior
                dia -= dt.timedelta(days=1)
                while dia.weekday() >= 5:
                    dia -= dt.timedelta(days=1)
            f = dia.isoformat()
            if f not in hallazgos:
                continue
            try:
                t = _texto_url(link)
            except Exception:
                continue
            val = None
            for m in pat_c.finditer(t):
                if not excl.search(m.group(2)):
                    v = float(m.group(1).replace(".", "").replace(",", "."))
                    if v <= 1000:
                        val = v
                        break
            if val is None and _re.search(r"no compr[óo]", tit, _re.I):
                val = 0.0
            if val is not None:
                hallazgos[f]["compra"].append((medio, val))
            mr = pat_r.search(t) or pat_r2.search(t)
            if mr:
                rv = float(mr.group(1).replace(".", ""))
                if 20000 < rv < 150000:
                    hallazgos[f]["reservas"].append((medio, rv))
    # Titulares de Google Noticias: suman más medios (muchos ponen la cifra en el título)
    for q in ("BCRA+compr%C3%B3+millones", "reservas+BCRA+millones", "Banco+Central+reservas+millones"):
        try:
            xml = get_bytes(f"https://news.google.com/rss/search?q={q}&hl=es-419&gl=AR&ceid=AR:es-419").decode("utf-8", "ignore")
        except Exception:
            continue
        for it in _re.findall(r"<item>(.*?)</item>", xml, _re.S):
            mt = _re.search(r"<title>(.*?)</title>", it, _re.S)
            fe = _re.search(r"<pubDate>(.*?)</pubDate>", it)
            so = _re.search(r"<source[^>]*>(.*?)</source>", it, _re.S)
            if not (mt and fe):
                continue
            tit = _h.unescape(_re.sub(r"<[^>]+>", "", _re.sub(r"<!\[CDATA\[|\]\]>", "", mt.group(1))))
            medio = (so.group(1) if so else tit.rsplit(" - ", 1)[-1]).strip().lower()
            pub = email.utils.parsedate_to_datetime(fe.group(1)).astimezone(dt.timezone(dt.timedelta(hours=-3)))
            dia = pub.date()
            if pub.hour < 12:
                dia -= dt.timedelta(days=1)
                while dia.weekday() >= 5:
                    dia -= dt.timedelta(days=1)
            f = dia.isoformat()
            if f not in hallazgos:
                continue
            for m in pat_c.finditer(tit):
                if not excl.search(m.group(2)):
                    v = float(m.group(1).replace(".", "").replace(",", "."))
                    if v <= 1000:
                        hallazgos[f]["compra"].append(("gn:" + medio, v))
                    break
            mr = _re.search(r"reservas[^.]{0,60}?(?:a|en|hasta)\s" + cur + r"([\d\.]{5,7})\s*millones", tit, _re.I)
            if mr:
                rv = float(mr.group(1).replace(".", ""))
                if 20000 < rv < 150000:
                    hallazgos[f]["reservas"].append(("gn:" + medio, rv))
    out = {}
    for f, h in hallazgos.items():
        fila = {}
        for campo in ("compra", "reservas"):
            por_medio = {}
            for medio, v in h[campo]:
                clave = medio.replace("gn:", "").split(".")[0]  # un voto por medio aunque aparezca por dos vías
                por_medio.setdefault(clave, v)  # primera mención de cada medio
            c = Counter(por_medio.values()).most_common(2)
            # se acepta si lo confirman al menos dos medios y le gana a cualquier otra cifra
            if c and c[0][1] >= 2 and (len(c) == 1 or c[0][1] > c[1][1]):
                fila[campo] = c[0][0]
        if fila:
            out[f] = fila
    return out


def leer_manuales():
    try:
        with open(MANUAL, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def guardar_manuales(datos):
    with open(MANUAL, "w", encoding="utf-8") as f:
        json.dump(sorted(datos, key=lambda x: x["fecha"]), f, ensure_ascii=False, indent=2)


def mezclar(api, campo, extras):
    tiene = {x["fecha"] for x in api}
    agregado = {}
    for m in extras:
        if m.get(campo) is not None and m["fecha"] not in tiene:
            agregado[m["fecha"]] = {"fecha": m["fecha"], "valor": float(m[campo]), "prov": True}
    return sorted(api + list(agregado.values()), key=lambda x: x["fecha"])


def main():
    ap = argparse.ArgumentParser(description="Gráfico de compras del BCRA por rueda")
    ap.add_argument("--mes", help="Mes a mostrar al abrir, formato AAAA-MM")
    ap.add_argument("--cargar", nargs=2, metavar=("FECHA", "COMPRA"), help="Dato del día: AAAA-MM-DD y compra en USD M")
    ap.add_argument("--reservas", type=float, help="Reservas brutas del día (USD M), junto con --cargar")
    ap.add_argument("--riesgo", type=float, help="Riesgo país del día (puntos); usa la fecha de --cargar o la de hoy")
    ap.add_argument("--borrar", metavar="FECHA", help="Borra un dato cargado a mano")
    ap.add_argument("--no-abrir", action="store_true", help="No abrir el navegador")
    ap.add_argument("--salida", help="Ruta del HTML a generar (por defecto grafico_bcra.html en esta carpeta)")
    a = ap.parse_args()

    manuales = leer_manuales()
    if a.cargar:
        fecha, compra = a.cargar
        dt.date.fromisoformat(fecha)  # valida el formato
        manuales = [m for m in manuales if m["fecha"] != fecha]
        manuales.append({"fecha": fecha, "compra": float(compra.replace(",", ".")), "reservas": a.reservas})
        guardar_manuales(manuales)
        print(f"Guardado {fecha}: compra USD {compra} M" + (f", reservas USD {a.reservas:.0f} M" if a.reservas else ""))
    if a.riesgo is not None:
        fecha = a.cargar[0] if a.cargar else dt.date.today().isoformat()
        ex = next((m for m in manuales if m["fecha"] == fecha), None)
        if ex: ex["riesgo"] = a.riesgo
        else: manuales.append({"fecha": fecha, "compra": None, "reservas": None, "riesgo": a.riesgo})
        guardar_manuales(manuales)
        print(f"Guardado riesgo país {fecha}: {a.riesgo:.0f} puntos")
    if a.borrar:
        manuales = [m for m in manuales if m["fecha"] != a.borrar]
        guardar_manuales(manuales)
        print(f"Borrado el dato del {a.borrar}")

    hoy = dt.date.today()
    desde = dt.date(hoy.year - 1, hoy.month, 1).isoformat()  # 13 meses: selector de 12 meses + el anterior
    print("Consultando la API del BCRA…")
    try:
        api_c = serie(VAR_COMPRAS, desde)
        api_r = serie(VAR_RESERVAS, desde)
        corto = (hoy - dt.timedelta(days=30)).isoformat()
        tc = serie(VAR_MINORISTA, corto)
        tamar = serie(VAR_TAMAR, corto)
        badlar = serie(VAR_BADLAR, corto)
    except Exception as e:
        print(f"No se pudieron traer los datos del BCRA: {e}")
        sys.exit(1)

    try:
        rp_d = {}
        try:
            rp_d = {x["fecha"]: float(x["valor"]) for x in get_json(RIESGO_URL) if x["fecha"] >= corto}
        except Exception as e:
            aviso(f"ArgentinaDatos no devolvió el riesgo país ({e})")
        try:  # Ámbito publica el cierre el mismo día; pisa a ArgentinaDatos
            for f, v in get_json(RIESGO_AMBITO.format(desde=corto, hasta=hoy.isoformat()))[1:]:
                d_, m_, y_ = f.split("-")
                rp_d[f"{y_}-{m_}-{d_}"] = float(v.replace(".", "").replace(",", "."))
        except Exception as e:
            aviso(f"Ámbito no devolvió el riesgo país ({e})")
        try:  # valor del momento (el histórico de Ámbito llega hasta la rueda anterior)
            vv = get_json("https://mercados.ambito.com//riesgopais/variacion")
            d_, m_, y_ = vv["fecha"].split("-")
            rp_d[f"{y_}-{m_}-{d_}"] = float(str(vv["ultimo"]).replace(".", "").replace(",", "."))
        except Exception:
            pass
        rp = sorted(({"fecha": f, "valor": v} for f, v in rp_d.items()), key=lambda x: x["fecha"])
    except Exception as e:
        aviso(f"no se pudo traer el riesgo país ({e})")
        rp = []
    dolar = {}
    try:
        may = serie(VAR_MAYORISTA, INICIO_BANDAS)
        dolar["mayorista"] = may[-2:]
        piso, techo = serie(VAR_PISO, INICIO_BANDAS), serie(VAR_TECHO, INICIO_BANDAS)
        dolar["hist"] = {"mayorista": may, "piso": piso, "techo": techo}
        # El BCRA publica las bandas por adelantado: se toma la del día del último mayorista
        f_may = may[-1]["fecha"] if may else hoy.isoformat()
        hasta = lambda ser: next((x for x in reversed(ser) if x["fecha"] <= f_may), None)
        dolar["piso"], dolar["techo"] = hasta(piso), hasta(techo)
        may_por_fecha = {x["fecha"]: x["valor"] for x in may}

        def may_a(fecha):  # mayorista del mismo día o el último anterior
            ant = [f for f in may_por_fecha if f <= fecha]
            return may_por_fecha[max(ant)] if ant else None

        dolar["brechas"] = {}
        try:
            bon = dolares_de_bonos(hoy)
            DOLARES_BONOS.update(bon)
            fs = list(bon)[-2:]
            for i, clave in ((0, "mep"), (1, "ccl")):
                dolar["brechas"][clave] = [{"fecha": f, "precio": round(bon[f][i], 2),
                                            "brecha": (bon[f][i] / may_a(f) - 1) * 100 if may_a(f) else None} for f in fs]
        except Exception as e:
            aviso(f"no se pudo calcular el MEP y el CCL con el AL30 ({e})")
        try:  # blue del momento desde DolarAPI; el anterior, del historial propio o de ArgentinaDatos
            fb, vb, hb = blue_actual(hoy)
            prev = [(k, v) for k, v in hb.items() if k < fb]
            if not prev:
                ad = [x for x in get_json(DOLARES_URL.format(casa="blue")) if dt.date.fromisoformat(x["fecha"]).weekday() < 5]
                ant_ = _dia_habil_anterior(fb)
                # ArgentinaDatos guarda cada cierre con la fecha del día siguiente: el de "fb" es el cierre de la rueda anterior
                cand = [x for x in ad if x["fecha"] == fb] or [x for x in ad if x["fecha"] <= ant_]
                if cand:
                    prev = [(ant_, float(cand[-1]["venta"]))]
            filas = [{"fecha": k, "precio": v, "brecha": (v / may_a(k) - 1) * 100 if may_a(k) else None} for k, v in (prev[-1:] + [(fb, vb)])]
            dolar["brechas"]["blue"] = filas
        except Exception as e:
            aviso(f"no se pudo traer el blue de DolarAPI ({e})")
        for clave, casa in (("mep", "bolsa"), ("ccl", "contadoconliqui"), ("blue", "blue")):
            if clave in dolar["brechas"]:
                continue
            try:  # blue (y respaldo de MEP/CCL): ArgentinaDatos, sin los fines de semana que repiten el viernes
                hist = [x for x in get_json(DOLARES_URL.format(casa=casa)) if x["fecha"] >= corto
                        and dt.date.fromisoformat(x["fecha"]).weekday() < 5][-2:]
                filas = []
                for x in hist:
                    m = may_a(x["fecha"])
                    filas.append({"fecha": x["fecha"], "precio": float(x["venta"]),
                                  "brecha": (float(x["venta"]) / m - 1) * 100 if m else None})
                dolar["brechas"][clave] = filas
            except Exception as e:
                aviso(f"no se pudo traer el dólar {casa} ({e})")
    except Exception as e:
        aviso(f"no se pudo traer el dólar mayorista o las bandas ({e})")
    try:  # brecha CCL contra MEP, últimos 2 años, con el AL30 (cada dato en su rueda)
        desde_b = (hoy - dt.timedelta(days=730)).isoformat()
        if DOLARES_BONOS:
            mep = {f: v[0] for f, v in DOLARES_BONOS.items() if f >= desde_b}
            ccl_h = {f: v[1] for f, v in DOLARES_BONOS.items() if f >= desde_b}
        else:
            mep = {x["fecha"]: float(x["venta"]) for x in get_json(DOLARES_URL.format(casa="bolsa")) if x["fecha"] >= desde_b and x.get("venta")}
            ccl_h = {x["fecha"]: float(x["venta"]) for x in get_json(DOLARES_URL.format(casa="contadoconliqui")) if x["fecha"] >= desde_b and x.get("venta")}
        dolar["ccl_mep"] = [{"fecha": f, "valor": (ccl_h[f] / mep[f] - 1) * 100, "mep": mep[f], "ccl": ccl_h[f]}
                            for f in sorted(set(mep) & set(ccl_h))]
    except Exception as e:
        aviso(f"no se pudo calcular la brecha CCL/MEP ({e})")
    cfg = leer_config()

    # --- Escenarios (Prob K)
    escenarios = {"filas": cfg["escenarios"]["filas"], "activos": []}
    bonos_cache = {}
    ccl = None
    try:
        ccl = float(get_json(DOLARES_URL.format(casa="contadoconliqui"))[-1]["venta"])
    except Exception:
        pass
    for act in cfg["escenarios"]["activos"]:
        try:
            px = precio_activo(act, bonos_cache, ccl)
        except Exception as e:
            aviso(f"no se pudo traer el precio de {act['nombre']} ({e})")
            px = None
        escenarios["activos"].append({"nombre": act["nombre"], "p0": act["precio_0"], "p100": act["precio_100"],
                                      "precio": px, "fuente": act.get("fuente"), "tipo": act.get("precio")})

    # --- Reservas netas
    rn_cfg = cfg["reservas_netas"]
    reservas_netas = {"base": rn_cfg["base"], "bis": rn_cfg["bis_mult_sedesa"], "bis_fecha": rn_cfg["bis_fecha"]}
    try:
        _r = mezclar(api_r, "reservas", SEED + manuales)
        res_ult = _r[-1] if _r else None
        enc = serie(VAR_ENCAJES, corto)
        may_e = {x["fecha"]: x["valor"] for x in serie(VAR_MAYORISTA, corto)}
        enc_ult = next((x for x in reversed(enc) if x["fecha"] in may_e), None)
        bm = serie(VAR_BASE, corto)
        reservas_netas.update({
            "brutas": res_ult,
            "encajes": {"fecha": enc_ult["fecha"], "valor": enc_ult["valor"] / may_e[enc_ult["fecha"]]} if enc_ult else None,
            "base_monetaria": bm[-1] if bm else None,
        })
    except Exception as e:
        aviso(f"no se pudieron traer encajes o base monetaria ({e})")
    try:
        cny = float(get_json(CNY_URL)["rates"]["CNY"])
        reservas_netas["swap"] = {"valor": rn_cfg["swap_cnh_millones"] / cny, "tc": cny}
    except Exception as e:
        aviso(f"no se pudo traer el tipo de cambio del yuan ({e})")
    try:
        try:
            oro = float(get_json(ORO_URL)["price"])
        except Exception:  # respaldo: último cierre del oro en Yahoo Finance
            oro = float(get_json("https://query1.finance.yahoo.com/v8/finance/chart/GC%3DF?range=5d&interval=1d")["chart"]["result"][0]["meta"]["regularMarketPrice"])
        reservas_netas["oro"] = {"valor": rn_cfg["oro_onzas_millones"] * oro, "precio": oro}
    except Exception as e:
        aviso(f"no se pudo traer el precio del oro ({e})")

    # --- Bonos soberanos en USD MEP (con TIR, duration, paridad, spreads)
    bonos = []
    try:
        vivo = {x["symbol"]: x for x in get_json(BONOS_URL)}
        liq = dia_habil_siguiente(hoy)  # liquidación T+1
        ust = {}
        try:
            u = get_json(UST_URL)
            ust = {0.25: u["^IRX"]["close"][-1], 5: u["^FVX"]["close"][-1], 10: u["^TNX"]["close"][-1], 30: u["^TYX"]["close"][-1]}
        except Exception as e:
            aviso(f"no se pudo traer la curva del Tesoro de EE.UU. ({e})")

        def ust_a(md):
            if not ust:
                return None
            ks = sorted(ust)
            if md <= ks[0]:
                return ust[ks[0]]
            for a_, b_ in zip(ks, ks[1:]):
                if md <= b_:
                    return ust[a_] + (ust[b_] - ust[a_]) * (md - a_) / (b_ - a_)
            return ust[ks[-1]]

        for grupo, tickers in BONOS:
            filas_b = []
            for t in tickers:
                v, va = vivo.get(t + "D"), vivo.get(t)
                if not (v and v.get("c")):
                    continue
                px = float(v["c"])
                m = metricas_bono(t, px, liq) or {}
                fila = {"t": t, "ley": "NY" if t.startswith("GD") else "ARG", "precio": px,
                        "bid": v.get("px_bid"), "ask": v.get("px_ask"), "d1": v.get("pct_change"),
                        "vol": v.get("v"), "mep": (float(va["c"]) / px) if va and va.get("c") else None}
                fila.update(m)
                if m and ust:
                    fila["spread"] = (m["tir"] - ust_a(m["md"])) * 100
                filas_b.append(fila)
            bonos.append({"grupo": grupo, "filas": filas_b})
        # Desvío contra la curva: ajuste TIR = a + b·ln(duration) por legislación
        for ley in ("NY", "ARG"):
            todos = [f for g in bonos for f in g["filas"] if f.get("ley") == ley and f.get("md", 0) > 0.05]
            pts = [f for f in todos if f["t"] not in _NUEVOS]  # la curva se arma con los bonos de la reestructuración
            if len(pts) >= 3:
                xs = [math.log(f["md"]) for f in pts]
                ys = [f["tir"] for f in pts]
                mx_, my_ = sum(xs) / len(xs), sum(ys) / len(ys)
                b_ = sum((x - mx_) * (y - my_) for x, y in zip(xs, ys)) / sum((x - mx_) ** 2 for x in xs)
                a_ = my_ - b_ * mx_
                for f in todos:
                    f["vs_curva"] = (f["tir"] - (a_ + b_ * math.log(f["md"]))) * 100
    except Exception as e:
        aviso(f"no se pudieron traer los bonos ({e})")

    # --- Rendimientos del año (se calcula después del MEP del AL30, que usa)
    rendimientos = None
    # --- Futuros de índices y commodities
    mercados = []
    try:
        todos = [x[0] for _, g_ in MERCADOS_GLOBALES for x in g_]
        sp = get_json(SPARK_URL.format(s=",".join(urllib.parse.quote(t) for t in todos)))
        for grupo, items in MERCADOS_GLOBALES:
            filas_m = []
            for t, nombre, unidad, factor in items:
                x = sp.get(t)
                if not x:
                    continue
                c = [v for v in x["close"] if v is not None]
                ult = x.get("fulldayPrice") or c[-1]
                pc = lambda a: (ult / a - 1) * 100 if a else None
                ts = max(v for v in x["timestamp"]) if x.get("timestamp") else None
                filas_m.append({"t": t, "nombre": nombre, "unidad": unidad, "precio": ult * factor,
                                "d1": x.get("fulldayChangePercent"), "d5": pc(c[-6] if len(c) > 5 else None),
                                "m1": pc(c[-22] if len(c) > 21 else None), "ytd": pc(x.get("chartPreviousClose")), "ts": ts})
            mercados.append({"grupo": grupo, "filas": filas_m})
    except Exception as e:
        aviso(f"no se pudieron traer los futuros de índices y commodities ({e})")

    # --- ADRs argentinos
    adrs = []
    try:
        sp = get_json(SPARK_URL.format(s=",".join(t for t, _ in ADRS)))
        for t, nombre in ADRS:
            x = sp.get(t)
            if not x:
                continue
            c = [v for v in x["close"] if v is not None]
            pc = lambda a: (c[-1] / a - 1) * 100 if a else None
            adrs.append({"t": t, "nombre": nombre, "precio": c[-1],
                         "d1": pc(c[-2] if len(c) > 1 else None), "d5": pc(c[-6] if len(c) > 5 else None),
                         "m1": pc(c[-22] if len(c) > 21 else None), "ytd": pc(x.get("chartPreviousClose"))})
    except Exception as e:
        aviso(f"no se pudieron traer los ADRs ({e})")

    # --- Inflación INDEC
    inflacion = {}
    try:
        im = serie(VAR_INFL_M, (hoy - dt.timedelta(days=800)).isoformat())
        ia = serie(VAR_INFL_IA, (hoy - dt.timedelta(days=800)).isoformat())
        inflacion = {"mensual": [{"mes": x["fecha"][:7], "valor": x["valor"]} for x in im],
                     "interanual": [{"mes": x["fecha"][:7], "valor": x["valor"]} for x in ia]}
        # Dato del INDEC cargado en config.json para los días en que la API del BCRA todavía no lo publicó
        for mes, v in leer_config().get("ipc_manual", {}).items():
            if mes.startswith("_"):
                continue
            for clave, campo in (("mensual", "mensual"), ("interanual", "interanual")):
                if v.get(campo) is not None and not any(x["mes"] == mes for x in inflacion[clave]):
                    inflacion[clave].append({"mes": mes, "valor": float(v[campo]), "prov": True})
                    inflacion[clave].sort(key=lambda x: x["mes"])
        # Acumulado del año: con el índice del INDEC (más preciso que sumar los mensuales redondeados)
        ult_mes = inflacion["mensual"][-1]["mes"]
        anio = ult_mes[:4]
        try:
            idx = {r[0][:7]: r[1] for r in get_json(SERIES_URL.format(ids="148.3_INIVELNAL_DICI_M_26"))["data"] if r[1]}
            inflacion["indice"] = sorted(idx.items())[-30:]
            base = idx.get(f"{int(anio) - 1}-12")
            meses_idx = sorted(k for k in idx if k.startswith(anio))
            nivel = idx[meses_idx[-1]] / base if base and meses_idx else 1.0
            desde_m = meses_idx[-1] if meses_idx else f"{int(anio) - 1}-12"
        except Exception:
            nivel, desde_m = 1.0, f"{int(anio) - 1}-12"
        for x in inflacion["mensual"]:
            if x["mes"].startswith(anio) and x["mes"] > desde_m:
                nivel *= 1 + x["valor"] / 100
        inflacion["acumulado"] = {"valor": (nivel - 1) * 100, "anio": anio}
    except Exception as e:
        aviso(f"no se pudo traer la inflación ({e})")
    # --- Históricos: dólar oficial y CCL ajustados por ITCRM, y Merval ajustado por inflación
    historicos = {}
    try:
        itc = itcrm_mensual()
        base = max(itc)
        a3500 = []
        for ini, fin in (("2012-12-01", "2019-12-31"), ("2020-01-01", hoy.isoformat())):
            j = get_json(f"https://api.bcra.gob.ar/estadisticas/v4.0/Monetarias/{VAR_MAYORISTA}?desde={ini}&hasta={fin}&limit=3000")
            a3500 += [(x["fecha"], float(x["valor"])) for x in j["results"][0]["detalle"]]
        a_m = promedio_mensual(a3500)
        ccl_m = promedio_mensual((x["fecha"], float(x["venta"])) for x in get_json(DOLARES_URL.format(casa="contadoconliqui")) if x.get("venta"))
        factor = a_m[base] / itc[base]
        serie_tcr = []
        for m in sorted(k for k in itc if k >= "2001-12"):
            of = itc[m] * factor
            if m in ccl_m and m in a_m:
                cc = of * ccl_m[m] / a_m[m]
            elif m < "2011-11":  # sin cepo: el CCL coincidía con el oficial
                cc = of
            else:
                cc = None
            serie_tcr.append([m, round(of, 1), round(cc, 1) if cc else None])
        historicos["tcr"] = {"base": base, "serie": serie_tcr}
        # ITCRM diario + estimación de los días que el BCRA todavía no publicó
        try:
            d_itcrm = itcrb_diario("B")
            f_ult, v_ult = d_itcrm[-1]
            a_d = dict(a3500)
            pesos_m = ponderadores_itcrm()
            fx = get_json(f"https://api.frankfurter.app/{(dt.date.fromisoformat(f_ult) - dt.timedelta(days=7)).isoformat()}..?from=USD&to=BRL,CAD,MXN,CNY,INR,JPY,GBP,CHF,EUR")["rates"]
            disp = {m: w for m, w in pesos_m.items() if m == "USD" or all(m in v for v in fx.values())}
            tot = sum(disp.values())
            infl_ar = (inflacion.get("mensual") or [{"valor": 2.0}])[-1]["valor"] / 100
            def fx_a(f):
                k = max((x for x in fx if x <= f), default=None)
                return fx[k] if k else None
            def a_a(f):
                k = max((x for x in a_d if x <= f), default=None)
                return a_d[k] if k else None
            base_fx, base_a = fx_a(f_ult), a_a(f_ult)
            est = []
            d = dt.date.fromisoformat(f_ult) + dt.timedelta(days=1)
            while d <= hoy:
                f = d.isoformat()
                if d.weekday() < 5 and f in a_d:
                    nom = a_d[f] / base_a
                    fxf = fx_a(f)
                    for m, w in disp.items():
                        if m != "USD":
                            nom *= (base_fx[m] / fxf[m]) ** (w / tot)
                    dias = (d - dt.date.fromisoformat(f_ult)).days
                    nom *= ((1 + 0.0025) / (1 + infl_ar)) ** (dias / 30)  # inflación argentina contra la de los socios (~3 % anual)
                    est.append([f, round(v_ult * nom, 2)])
                d += dt.timedelta(days=1)
            historicos["itcrm"] = {"serie": [[f, round(v, 2)] for f, v in d_itcrm], "estimado": est,
                                   "a3500": round(a_d[max(a_d)], 2), "a3500_fecha": max(a_d)}
            # Reexpresa el gráfico de dólar oficial y CCL en pesos de HOY (no del último mes publicado) y lo
            # completa hasta el mes en curso con el ITCRM diario (oficial + estimado)
            diario = d_itcrm + [tuple(x) for x in est]
            itc_hoy, a_hoy = diario[-1][1], a_d[max(a_d)]
            fac2 = a_hoy / itc_hoy
            itc2 = dict(itc)
            for k, v in promedio_mensual(diario).items():
                if k > base:
                    itc2[k] = v
            ccl_b = promedio_mensual((f, v[1]) for f, v in DOLARES_BONOS.items()) if DOLARES_BONOS else {}
            nueva = []
            for m in sorted(k for k in itc2 if k >= "2001-12"):
                of = itc2[m] * fac2
                cm = ccl_b.get(m) or ccl_m.get(m)
                if cm and m in a_m:
                    cc = of * cm / a_m[m]
                elif m < "2011-11":
                    cc = of
                else:
                    cc = None
                nueva.append([m, round(of, 1), round(cc, 1) if cc else None])
            historicos["tcr"] = {"base": max(a_d), "serie": nueva}
        except Exception as e:
            aviso(f"no se pudo armar el ITCRM diario ({e})")
        # Dólar MEP real ajustado por el tipo de cambio real bilateral con Brasil
        try:
            mep_m = promedio_mensual((x["fecha"], float(x["venta"])) for x in get_json(DOLARES_URL.format(casa="bolsa")) if x.get("venta"))
            base_b = max(k for k in BRASIL if k in a_m)
            fb = a_m[base_b] / BRASIL[base_b]
            sb = []
            for m in sorted(k for k in BRASIL if k >= "2001-12"):
                of = BRASIL[m] * fb
                if m in mep_m and m in a_m:
                    v = of * mep_m[m] / a_m[m]
                elif m in ccl_m and m in a_m:  # antes de 2018 no hay serie MEP: se usa el CCL, muy parecido
                    v = of * ccl_m[m] / a_m[m]
                elif m < "2011-11":
                    v = of
                else:
                    v = None
                sb.append([m, round(v, 1) if v else None])
            historicos["mep_brasil"] = {"base": base_b, "serie": sb}
        except Exception as e:
            aviso(f"no se pudo armar el MEP real contra Brasil ({e})")
        # Real brasileño a precios de hoy: ITCRB diario llevado al precio actual del real en pesos
        try:
            d_itcrb = itcrb_diario()
            f_ult, v_ult = d_itcrb[-1]
            a_dia = dict((x["fecha"], x["valor"]) for x in may)
            fx = get_json(f"https://api.frankfurter.app/{(dt.date.fromisoformat(f_ult) - dt.timedelta(days=7)).isoformat()}..?from=USD&to=BRL")["rates"]
            brl = {f: v["BRL"] for f, v in fx.items()}
            def ars_brl(f):  # pesos por real = A3500 / reales por dólar (último dato disponible a esa fecha)
                fa = max((k for k in a_dia if k <= f), default=None)
                fb = max((k for k in brl if k <= f), default=None)
                return a_dia[fa] / brl[fb] if fa and fb else None
            # Durante los cepos se usa el dólar de mercado (MEP o, antes de 2018, CCL) en lugar del oficial
            a_d = dict(a3500)
            a_d.update(a_dia)
            mep_d = {x["fecha"]: float(x["venta"]) for x in get_json(DOLARES_URL.format(casa="bolsa")) if x.get("venta")}
            ccl_d = {x["fecha"]: float(x["venta"]) for x in get_json(DOLARES_URL.format(casa="contadoconliqui")) if x.get("venta")}
            def brecha(f):
                if f < "2011-11-01" or ("2015-12-17" <= f < "2019-09-01"):
                    return 1.0  # sin cepo
                fa = max((k for k in a_d if k <= f), default=None)
                mk = (DOLARES_BONOS.get(f) or (None,))[0] or mep_d.get(f) or ccl_d.get(f)  # MEP del AL30 si existe
                return mk / a_d[fa] if mk and fa else 1.0
            ref = ars_brl(f_ult) * brecha(f_ult)
            b_ult = brecha(f_ult)
            serie_r = [[f, round(v * (ref / b_ult) / v_ult * brecha(f), 2)] for f, v in d_itcrb]
            recientes = []
            for f in sorted(set(a_dia) | set(brl)):
                if f > f_ult and dt.date.fromisoformat(f).weekday() < 5:
                    x = ars_brl(f)
                    if x:
                        recientes.append([f, round(x * brecha(f), 2)])
            historicos["real_brasil"] = {"serie": serie_r + recientes, "ult_itcrb": f_ult}
        except Exception as e:
            aviso(f"no se pudo armar el real brasileño a precios de hoy ({e})")
    except Exception as e:
        aviso(f"no se pudo armar el dólar ajustado por ITCRM ({e})")
    try:
        ipc = ipc_empalmado()
        ult = max(ipc)
        mv = merval_mensual(merval_datos(hoy)[0])
        # meses sin IPC publicado todavía: se usa el último disponible
        serie_m = [[m, round(v * ipc[ult] / ipc.get(m, ipc[ult]))] for m, v in sorted(mv.items()) if m >= "2001-12"]
        historicos["merval"] = {"base": ult, "serie": serie_m}
    except Exception as e:
        aviso(f"no se pudo armar el Merval ajustado por inflación ({e})")

    try:  # reservas diarias desde dic-2007, por gobierno
        hist_r = {}
        for ini, fin in (("2007-12-01", "2013-12-31"), ("2014-01-01", "2019-12-31"), ("2020-01-01", hoy.isoformat())):
            for x in get_json(f"https://api.bcra.gob.ar/estadisticas/v4.0/Monetarias/{VAR_RESERVAS}?desde={ini}&hasta={fin}&limit=3000")["results"][0]["detalle"]:
                hist_r[x["fecha"]] = float(x["valor"])
        for x in mezclar(api_r, "reservas", SEED + manuales):  # suma los provisorios recientes
            hist_r.setdefault(x["fecha"], x["valor"])
        fs = sorted(hist_r)
        historicos["reservas"] = {"f": fs, "v": [round(hist_r[f] / 1000, 2) for f in fs]}
    except Exception as e:
        aviso(f"no se pudo armar la serie histórica de reservas ({e})")
    try:  # pobreza (EPH, 31 aglomerados): el dato con fecha AAAA-07 es el 1er semestre; AAAA-01, el 2do del año anterior
        pob = []
        for f, v in get_json(SERIES_URL.format(ids="64.2_POBLACION_NUA_0_0_34_74"))["data"]:
            if v is None:
                continue
            y, m = int(f[:4]), int(f[5:7])
            if f == "2016-07-01":
                et = "2T-16"  # primer dato tras la normalización del INDEC: solo el 2do trimestre
            elif m == 7:
                et = f"1S-{str(y)[2:]}"
            else:
                et = f"2S-{str(y - 1)[2:]}"
            if f >= "2016-01-01":  # la serie oficial previa usaba otra metodología y no es comparable
                pob.append([et, round(v * 100, 1), f, "INDEC"])
        # 2006-2015: serie comparable de CEDLAS-UNLP (metodología actual del INDEC con IPC alternativo 2007-2015)
        cedlas = [("2006-07-01", 43.9), ("2007-01-01", 40.6), ("2007-07-01", 38.8), ("2008-01-01", 37.8), ("2008-07-01", 36.7),
                  ("2009-01-01", 36.1), ("2009-07-01", 35.2), ("2010-01-01", 33.5), ("2010-07-01", 33.0), ("2011-01-01", 32.1),
                  ("2011-07-01", 30.0), ("2012-01-01", 28.0), ("2012-07-01", 27.7), ("2013-01-01", 27.9), ("2013-07-01", 27.3),
                  ("2014-01-01", 27.5), ("2014-07-01", 30.8), ("2015-01-01", 32.7), ("2015-07-01", 30.5), ("2016-01-01", None)]
        pre = []
        for f, v in cedlas:
            y, m = int(f[:4]), int(f[5:7])
            pre.append([f"1S-{str(y)[2:]}" if m == 7 else f"2S-{str(y - 1)[2:]}", v, f, "CEDLAS"])
        historicos["pobreza"] = pre + pob
        try:
            pi = pobreza_indec(hoy)
            if pi.get("indigencia"):
                historicos["indigencia"] = pi["indigencia"]
                # el Excel del INDEC sale el mismo día del informe: completa la pobreza si datos.gob.ar viene atrasado
                ya = {x[0] for x in historicos["pobreza"]}
                for et, v, f in pi.get("pobreza", []):
                    if et not in ya:
                        historicos["pobreza"].append([et, v, f, "INDEC"])
                historicos["pobreza"].sort(key=lambda x: x[2])
        except ImportError:
            aviso("para tener la indigencia instalá xlrd: pip install xlrd")
        except Exception as e:
            aviso(f"no se pudo leer el informe de pobreza del INDEC ({e})")
    except Exception as e:
        aviso(f"no se pudo traer la serie de pobreza ({e})")
    try:  # cobros de servicios en el mercado de cambios (balance cambiario del BCRA), suma móvil 12 meses
        ids_s = ["185.1_COBRO_SERVTES_0_M_22", "185.1_COBRO_SERVROS_0_M_36", "185.1_COBRO_OTRORTE_0_M_32", "185.1_COBRO_SERVJES_0_M_30",
                 "185.1_COBRO_SERVION_0_M_28", "185.1_COBRO_SERVROS_0_M_23", "185.1_COBROS_SERROS_0_M_28", "185.1_COBR_SERV_ECT_0_M_37",
                 "185.1_COBRO_SERVNES_0_M_50", "185.1_COBRO_SERVICA_0_M_39", "185.1_COBRO_SERVCOS_0_M_52", "185.1_COBRO_SERVVOS_0_M_49",
                 "185.1_COBRO_SERVRNO_0_M_24", "185.1_COBRO_SERVIVO_0_M_39", "185.1_COBRO_SERVCIO_0_M_41", "185.1_OTROS_COBRIOS_0_M_22"]
        jj = get_json(SERIES_URL.format(ids=",".join(ids_s)))
        i_tur = [m.get("field", {}).get("id") for m in jj["meta"]].index("185.1_COBRO_SERVJES_0_M_30")
        mens = [(r[0][:7], sum(x for x in r[1:] if x), r[i_tur]) for r in jj["data"]]
        mens = [x for x in mens if x[2] is not None]
        serv = []
        for i in range(11, len(mens)):
            serv.append([mens[i][0], round(sum(x[1] for x in mens[i - 11:i + 1])), round(sum(x[2] for x in mens[i - 11:i + 1]))])
        historicos["servicios"] = serv
    except Exception as e:
        aviso(f"no se pudieron traer los cobros de servicios ({e})")
    try:  # índice de salarios del INDEC
        ids_w = {"total": "149.1_TL_INDIIOS_OCTU_0_21", "registrado": "149.1_TL_REGIADO_OCTU_0_16",
                 "privado": "149.1_SOR_PRIADO_OCTU_0_25", "publico": "149.1_SOR_PUBICO_OCTU_0_14", "noreg": "149.1_SOR_PRIADO_OCTU_0_28"}
        jw = get_json(SERIES_URL.format(ids=",".join(list(ids_w.values()) + ["148.3_INIVELNAL_DICI_M_26"])))
        cw = {m.get("field", {}).get("id"): i for i, m in enumerate(jw["meta"])}
        sal = {k: {r[0][:7]: r[cw[i]] for r in jw["data"] if r[cw[i]] is not None} for k, i in ids_w.items()}
        ipc_w = {r[0][:7]: r[cw["148.3_INIVELNAL_DICI_M_26"]] for r in jw["data"] if r[cw["148.3_INIVELNAL_DICI_M_26"]]}
        for x in inflacion.get("mensual", []):
            if x["mes"] not in ipc_w and _mes_ant(x["mes"]) in ipc_w:
                ipc_w[x["mes"]] = ipc_w[_mes_ant(x["mes"])] * (1 + x["valor"] / 100)
        historicos["salarios"] = {"nominal": sal, "ipc": {k: v for k, v in ipc_w.items() if k >= "2016-10"}}
    except Exception as e:
        aviso(f"no se pudo traer el índice de salarios ({e})")
    try:  # Probabilidad de reelección implícita en el riesgo país + Índice de Confianza en el Gobierno (UTDT)
        rcfg = cfg.get("reeleccion", CONFIG_DEFECTO["reeleccion"])
        rr = {x["fecha"]: float(x["valor"]) for x in get_json(RIESGO_URL) if x["fecha"] >= "2024-01-01"}
        try:
            for f, v in get_json(RIESGO_AMBITO.format(desde=(hoy - dt.timedelta(days=45)).isoformat(), hasta=hoy.isoformat()))[1:]:
                d_, m_, y_ = f.split("-")
                rr[f"{y_}-{m_}-{d_}"] = float(v.replace(".", "").replace(",", "."))
        except Exception:
            pass
        icg = [[r[0][:7], r[1]] for r in get_json(SERIES_URL.format(ids="370.3_ICG_NIVEL_RAL_0_0_17_94") + "&start_date=2024-01-01")["data"] if r[1] is not None]
        # meses que la UTDT ya publicó pero datos.gob.ar todavía no cargó (config.json, "icg_manual")
        ya_icg = {m for m, _ in icg}
        for mes, v in cfg.get("icg_manual", {}).items():
            if not mes.startswith("_") and mes not in ya_icg and v is not None:
                icg.append([mes, float(v)])
        icg.sort()
        historicos["reeleccion"] = {"riesgo": sorted(rr.items()), "icg": icg,
                                    "gana": rcfg["riesgo_gana"], "pierde": rcfg["riesgo_pierde"]}
    except Exception as e:
        aviso(f"no se pudo armar la probabilidad de reelección ({e})")
    try:  # Probabilidad de default implícita en el riesgo país, serie completa desde 1999
        rd = {x["fecha"]: float(x["valor"]) for x in get_json(RIESGO_URL)}
        rd.update(dict((historicos.get("reeleccion") or {}).get("riesgo", [])))
        historicos["default"] = {"riesgo": sorted(rd.items()),
                                 "recovery": float(cfg.get("default", {}).get("recovery", 0.25))}
    except Exception as e:
        aviso(f"no se pudo armar la probabilidad de default ({e})")
    try:  # Polymarket: quién gana las presidenciales 2027 (se consulta desde los servidores de GitHub)
        historicos["polymarket"] = polymarket_elecciones()
    except Exception as e:
        aviso(f"no se pudo traer Polymarket ({e})")
    try:  # BondTerminal: puntaje de fundamentos (BT-SFS) contra spread soberano de ~50 países
        historicos["sfs"] = sfs_paises()
    except Exception as e:
        aviso(f"no se pudo traer el BT-SFS de BondTerminal ({e})")
    try:  # Balance comercial (INDEC) y EMAE desestacionalizado
        jc = get_json(SERIES_URL.format(ids="75.3_IETG_0_M_31,76.3_ITG_0_M_17,143.3_NO_PR_2004_A_31") + "&start_date=2010-01-01")
        cc = {m.get("field", {}).get("id"): i for i, m in enumerate(jc["meta"])}
        sx = completar_con_indec({k: {r[0][:7]: r[cc[k]] for r in jc["data"] if r[cc[k]] is not None}
                                  for k in ("75.3_IETG_0_M_31", "76.3_ITG_0_M_17", "143.3_NO_PR_2004_A_31")})
        ex, im, em = sx["75.3_IETG_0_M_31"], sx["76.3_ITG_0_M_17"], sx["143.3_NO_PR_2004_A_31"]
        historicos["comercio"] = [[k, ex[k], im.get(k)] for k in sorted(ex) if k >= "2023-01"]
        historicos["emae"] = [[k, round(em[k], 2)] for k in sorted(em) if k >= "2010-10"]
    except Exception as e:
        aviso(f"no se pudo traer comercio exterior o EMAE ({e})")
    try:  # Oro del BCRA: tenencia (millones de onzas, config.json) por el precio diario del oro
        r_oro = get_json("https://query1.finance.yahoo.com/v8/finance/chart/GC%3DF?range=5y&interval=1d")["chart"]["result"][0]
        onzas = cfg.get("reservas_netas", {}).get("oro_onzas_millones", 1.98)
        oro_d = {}
        for t_, c_ in zip(r_oro["timestamp"], r_oro["indicators"]["quote"][0]["close"]):
            if c_:
                oro_d[dt.datetime.fromtimestamp(t_, dt.timezone.utc).date().isoformat()] = c_
        historicos["oro"] = {"serie": [[f, round(v * onzas)] for f, v in sorted(oro_d.items()) if f >= "2023-10-01"],
                             "onzas": onzas, "precio": [sorted(oro_d.items())[-1][0], round(sorted(oro_d.items())[-1][1], 1)]}
    except Exception as e:
        aviso(f"no se pudo traer el precio del oro ({e})")
    historicos["preocupaciones"] = cfg.get("preocupaciones", CONFIG_DEFECTO["preocupaciones"])
    try:  # Índice Big Mac de The Economist (datos abiertos en GitHub, se actualiza en enero y julio)
        import csv, io
        filas_bm = list(csv.DictReader(io.StringIO(get_bytes(
            "https://raw.githubusercontent.com/TheEconomist/big-mac-data/master/output-data/big-mac-raw-index.csv").decode("utf-8"))))
        ult_bm = max(x["date"] for x in filas_bm)
        rank = sorted(([x["name"], round(float(x["dollar_price"]), 2), x["iso_a3"]] for x in filas_bm if x["date"] == ult_bm), key=lambda y: -y[1])
        hist_bm = {}
        for x in filas_bm:
            if x["iso_a3"] in ("ARG", "USA", "URY", "EUZ", "BRA", "CHL"):
                hist_bm.setdefault(x["iso_a3"], []).append([x["date"], round(float(x["dollar_price"]), 2)])
        arg = next((x for x in filas_bm if x["date"] == ult_bm and x["iso_a3"] == "ARG"), None)
        historicos["bigmac"] = {"fecha": ult_bm, "ranking": rank, "hist": hist_bm,
                                "arg_local": float(arg["local_price"]) if arg else None, "arg_tc": float(arg["dollar_ex"]) if arg else None}
    except Exception as e:
        aviso(f"no se pudo traer el índice Big Mac ({e})")
    try:  # Salario registrado real por mandato (RIPTE deflactado por el IPC empalmado; 100 = mes de asunción)
        # Desde 2015: índice de salarios registrados del INDEC. Para el mandato de 2011 (antes de que exista):
        # remuneración promedio de los asalariados privados registrados (SIPA), sin el aguinaldo de junio y diciembre.
        js = get_json(SERIES_URL.format(ids="149.1_SOR_PRIADO_OCTU_0_25,153.1_RNERACIDIO_2009_M_21") + "&start_date=2011-01-01")
        cs = {m.get("field", {}).get("id"): i for i, m in enumerate(js["meta"])}
        indec_w = {r[0][:7]: r[cs["149.1_SOR_PRIADO_OCTU_0_25"]] for r in js["data"] if r[cs["149.1_SOR_PRIADO_OCTU_0_25"]]}
        sipa = {r[0][:7]: r[cs["153.1_RNERACIDIO_2009_M_21"]] for r in js["data"] if r[cs["153.1_RNERACIDIO_2009_M_21"]]}
        sipa_s = {}
        for k, v in sipa.items():
            if k[5:] in ("06", "12"):
                a_, s_ = sipa.get(_mes_ant(k)), sipa.get(_mes_sig(k))
                v = (a_ + s_) / 2 if a_ and s_ else v / 1.5
            sipa_s[k] = v
        ipc_e = ipc_empalmado()
        for x in inflacion.get("mensual", []):  # extiende con el último IPC del INDEC si hace falta
            if x["mes"] not in ipc_e and _mes_ant(x["mes"]) in ipc_e:
                ipc_e[x["mes"]] = ipc_e[_mes_ant(x["mes"])] * (1 + x["valor"] / 100)
        mand = {}
        # Mes 0 = noviembre previo a la asunción (último mes completo del gobierno anterior)
        for nombre, ini in (("CFK 2011", "2011-11"), ("Macri 2015", "2015-11"), ("A. Fernández 2019", "2019-11"), ("Milei 2023", "2023-11")):
            ripte = sipa_s if ini < "2015-10" else indec_w
            if ini not in ripte or ini not in ipc_e:
                continue
            base = ripte[ini] / ipc_e[ini]
            serie_m, k = [], ini
            for i in range(49):
                if k in ripte and k in ipc_e:
                    serie_m.append(round(ripte[k] / ipc_e[k] / base * 100, 1))
                else:
                    break
                k = _mes_sig(k)
            mand[nombre] = {"inicio": ini, "serie": serie_m}
        historicos["salario_mandatos"] = mand
    except Exception as e:
        aviso(f"no se pudo armar el salario real por mandato ({e})")
    try:  # Brent (5 años, diario) y nafta YPF en CABA, en pesos y en dólares MEP
        rb = get_json("https://query1.finance.yahoo.com/v8/finance/chart/BZ%3DF?range=5y&interval=1d")["chart"]["result"][0]
        brent = {}
        for t_, c_ in zip(rb["timestamp"], rb["indicators"]["quote"][0]["close"]):
            if c_:
                brent[dt.datetime.fromtimestamp(t_, dt.timezone.utc).date().isoformat()] = round(c_, 2)
        nafta = nafta_ypf_caba()
        mep_m = promedio_mensual((f, v[0]) for f, v in DOLARES_BONOS.items()) if DOLARES_BONOS else {}
        if not mep_m:
            mep_m = promedio_mensual((x["fecha"], float(x["venta"])) for x in get_json(DOLARES_URL.format(casa="bolsa")) if x.get("venta"))
        historicos["energia"] = {"brent": sorted(brent.items()), "nafta": nafta, "mep": {k: round(v, 2) for k, v in mep_m.items()}}
    except Exception as e:
        aviso(f"no se pudieron traer el Brent o los precios de la nafta ({e})")
    try:  # Base monetaria amplia en términos reales (IPC empalmado, extendido con el último dato mensual)
        ipc_b = ipc_empalmado()
        for x in inflacion.get("mensual", []):
            if x["mes"] not in ipc_b and _mes_ant(x["mes"]) in ipc_b:
                ipc_b[x["mes"]] = ipc_b[_mes_ant(x["mes"])] * (1 + x["valor"] / 100)
        m_act, ult_ipc = hoy.strftime("%Y-%m"), max(ipc_b)
        while ult_ipc < m_act:  # mes en curso: se proyecta con la última inflación publicada
            sig = _mes_sig(ult_ipc)
            ipc_b[sig] = ipc_b[ult_ipc] * (1 + (inflacion.get("mensual") or [{"valor": 2}])[-1]["valor"] / 100)
            ult_ipc = sig
        historicos["bma"] = base_amplia_real(hoy, ipc_b)
    except Exception as e:
        aviso(f"no se pudo armar la base monetaria amplia real ({e})")
    try:  # Jubilación mínima en términos reales (haber mínimo y bono, en pesos del último mes)
        jcfg = cfg.get("jubilacion", CONFIG_DEFECTO["jubilacion"])
        hab = {r[0][:7]: r[1] for r in get_json(SERIES_URL.format(ids="58.1_MP_0_M_24") + "&start_date=2006-01-01")["data"] if r[1]}
        for mes, v in jcfg.get("haber_manual", {}).items():
            if mes not in hab and v:
                hab[mes] = float(v)
        ipc_j = ipc_empalmado()
        for x in inflacion.get("mensual", []):
            if x["mes"] not in ipc_j and _mes_ant(x["mes"]) in ipc_j:
                ipc_j[x["mes"]] = ipc_j[_mes_ant(x["mes"])] * (1 + x["valor"] / 100)
        ult_h = max(hab)
        while max(ipc_j) < ult_h:  # mes sin inflación publicada: se estima con la última
            k = max(ipc_j)
            ipc_j[_mes_sig(k)] = ipc_j[k] * (1 + (inflacion.get("mensual") or [{"valor": 2}])[-1]["valor"] / 100)
        tramos = sorted(jcfg.get("bono", {}).items())
        def bono_de(m):
            b = None
            for desde_b, monto in tramos:
                if m >= desde_b:
                    b = monto
            return b
        meses_j = sorted(m for m in hab if m >= f"{hoy.year - 20}-{hoy.month:02d}" and m in ipc_j)
        base_j = meses_j[-1]
        historicos["jubilacion"] = {"base": base_j, "ipc_estimado": base_j > max(x["mes"] for x in inflacion.get("mensual", [{"mes": "0"}])),
                                    "serie": [[m, round(hab[m] * ipc_j[base_j] / ipc_j[m]),
                                               round((hab[m] + bono_de(m)) * ipc_j[base_j] / ipc_j[m]) if bono_de(m) else None,
                                               round(hab[m], 2), bono_de(m)] for m in meses_j]}
    except Exception as e:
        aviso(f"no se pudo armar la jubilación mínima real ({e})")
    try:
        extra_ind, av_x = indicadores_extra()
        historicos.update(extra_ind)
        if av_x:
            aviso("faltan: " + ", ".join(av_x))
    except Exception as e:
        aviso(f"no se pudieron armar los indicadores de actividad adicionales ({e})")
    try:  # Ventas en comercios (INDEC): supermercados por canal, mayoristas y shoppings
        v = series_ds(["455.1_CANALES_ONINE_0_M_15_84", "455.1_SALON_VENTTAS_0_M_12_82", "455.1_VENTAS_TOTNTA_0_M_26_88",
                       "455.1_VENTAS_PREADA_0_M_44_44", "456.1_VENTAS_PREADA_0_M_44_40", "458.1_VENTAS_TOTTES_ABRI_M_33_40"], "2017-01-01")
        ipc_v = ipc_empalmado()
        for x in inflacion.get("mensual", []):
            if x["mes"] not in ipc_v and _mes_ant(x["mes"]) in ipc_v:
                ipc_v[x["mes"]] = ipc_v[_mes_ant(x["mes"])] * (1 + x["valor"] / 100)
        on, sa, tot = v["455.1_CANALES_ONINE_0_M_15_84"], v["455.1_SALON_VENTTAS_0_M_12_82"], v["455.1_VENTAS_TOTNTA_0_M_26_88"]
        ks = sorted(k for k in on if k in sa and k in tot and k in ipc_v)
        def real12(sr):
            o = {ks[i]: sum(sr[k] / ipc_v[k] for k in ks[i - 11:i + 1]) for i in range(11, len(ks))}
            b = o.get("2019-12")
            return {k: round(x / b * 100, 1) for k, x in o.items()} if b else {}
        shop0 = desestacionalizar(v["458.1_VENTAS_TOTTES_ABRI_M_33_40"])
        ks_s = sorted(shop0)  # los shoppings son muy volátiles: promedio móvil de 3 meses
        shop = {ks_s[i]: sum(shop0[k] for k in ks_s[i - 2:i + 1]) / 3 for i in range(2, len(ks_s))}
        def idx(sr, base="2023-11"):
            return [[k, round(sr[k] / sr[base] * 100, 1)] for k in sorted(sr) if k >= "2022-01"] if base in sr else []
        historicos["ventas"] = {
            "online_sh": [[k, round(on[k] / tot[k] * 100, 2)] for k in ks],
            "online_r": sorted(real12(on).items()), "salon_r": sorted(real12(sa).items()),
            "super": idx(v["455.1_VENTAS_PREADA_0_M_44_44"]), "mayor": idx(v["456.1_VENTAS_PREADA_0_M_44_40"]), "shop": idx(shop)}
    except Exception as e:
        aviso(f"no se pudieron armar las ventas en comercios ({e})")
    try:
        historicos["monitor"] = monitor_sectorial()
    except ImportError:
        aviso("para el monitor sectorial instalá xlrd: pip install xlrd")
    except Exception as e:
        aviso(f"no se pudo armar el monitor sectorial del EMAE ({e})")
    try:
        pass  # panel de sectores y empleo retirado
    except Exception as e:
        aviso(f"no se pudo armar crecimiento por sector y empleo ({e})")
    try:  # Brasil: reservas internacionales y dólar (Banco Central do Brasil, series SGS 13621 y 1)
        sgs = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{id}/dados?formato=json&dataInicial={d}"
        conv = lambda f: f[6:10] + "-" + f[3:5] + "-" + f[0:2]
        ini_br = f"01/01/{hoy.year - 6}"
        def sgs_get(sid):  # la API del Banco Central de Brasil a veces da error 502: reintenta
            import time
            for intento in range(3):
                try:
                    return get_json(sgs.format(id=sid, d=ini_br))
                except Exception:
                    if intento == 2:
                        raise
                    time.sleep(5)
        res_br = [[conv(x["data"]), round(float(x["valor"]) / 1000, 2)] for x in sgs_get(13621)]
        fx_br = [[conv(x["data"]), float(x["valor"])] for x in sgs_get(1)]
        try:  # PTAX del día: el servicio OData del BCB la publica a las 13 h; la serie SGS se actualiza más tarde
            d0, d1 = (hoy - dt.timedelta(days=12)).strftime("%m-%d-%Y"), hoy.strftime("%m-%d-%Y")
            od = get_json("https://olinda.bcb.gov.br/olinda/servico/PTAX/versao/v1/odata/CotacaoDolarPeriodo("
                          "dataInicial=@dataInicial,dataFinalCotacao=@dataFinalCotacao)"
                          f"?@dataInicial='{d0}'&@dataFinalCotacao='{d1}'&$format=json")["value"]
            fxd = dict((f, v) for f, v in fx_br)
            for x in od:
                fxd[x["dataHoraCotacao"][:10]] = float(x["cotacaoVenda"])
            fx_br = sorted([f, v] for f, v in fxd.items())
        except Exception as e:
            aviso(f"no se pudo traer la PTAX del día del Banco Central de Brasil ({e})")
        historicos["brasil"] = {"res": res_br, "fx": fx_br}
    except Exception as e:
        aviso(f"no se pudieron traer los datos del Banco Central de Brasil ({e})")
    try:
        historicos["mora"] = mora_credito()
        est = {k: v for k, v in cfg.get("mora_estimada", CONFIG_DEFECTO["mora_estimada"]).items()
               if not k.startswith("_") and k > historicos["mora"]["total"][-1][0]}
        historicos["mora_est"] = est
    except Exception as e:
        aviso(f"no se pudo leer la mora del crédito del Informe sobre Bancos ({e})")
    try:
        historicos["escrituras"] = escrituras_caba()
    except Exception as e:
        aviso(f"no se pudieron armar las escrituras de CABA ({e})")
    try:
        historicos["remuneracion"] = sipa_remuneracion()
    except Exception as e:
        aviso(f"no se pudo traer la remuneración promedio del SIPA ({e})")
    try:
        historicos["hacienda"] = hacienda_mag()
    except Exception as e:
        aviso(f"no se pudo armar el precio de la hacienda ({e})")
    try:
        pr = cfg.get("precios_relativos", CONFIG_DEFECTO["precios_relativos"])
        historicos["relativos"] = precios_relativos(pr.get("base", "2023-11"), float(pr.get("gasto_hogar", 2000000)))
    except ImportError:
        aviso("para el gráfico de precios relativos instalá xlrd: pip install xlrd")
    except Exception as e:
        aviso(f"no se pudo calcular el ajuste de precios relativos ({e})")
    try:
        historicos["ahorro"] = ahorro_destino(hoy)
    except Exception as e:
        aviso(f"no se pudo leer el destino de las compras de dólares ({e})")
    try:
        historicos["personas"] = personas_humanas(hoy)
    except Exception as e:
        aviso(f"no se pudo armar la serie de compras de personas humanas ({e})")

    try:
        patent = patentamientos()
    except Exception as e:
        patent = {}
        aviso(f"no se pudieron traer los patentamientos ({e})")
    try:
        sem = semaforo(hoy, inflacion.get("mensual", []), patent,
                       {k: v for k, v in cfg.get("semaforo_manual", {}).items() if not k.startswith("_")})
    except Exception as e:
        sem = []
        aviso(f"no se pudo armar el semáforo de actividad ({e})")

    alimentos = {}
    try:
        ids = [IPC_GBA] + [x[2] for x in ALIMENTOS]
        filas = get_json(SERIES_URL.format(ids=",".join(ids)))["data"]
        ipc = {r[0]: r[1] for r in filas if r[1]}
        precios = {clave: {r[0]: r[i] for r in filas if r[i] is not None} for i, (clave, _, _) in enumerate(ALIMENTOS, start=2)}
        # El Excel del INDEC sale el mismo día del dato de inflación; datos.gob.ar tarda semanas más
        try:
            for clave, ser_i in precios_indec().items():
                precios.setdefault(clave, {}).update(ser_i)
        except ImportError:
            aviso("para tener el último mes de precios de alimentos instalá xlrd: pip install xlrd")
        except Exception as e:
            aviso(f"no se pudo leer el Excel de precios del INDEC ({e})")
        # Meses sin IPC GBA publicado en datos.gob.ar: se extiende con la inflación nacional del INDEC
        for x in inflacion.get("mensual", []):
            f = x["mes"] + "-01"
            ant = max((k for k in ipc if k < f), default=None)
            if f not in ipc and ant and ant[:7] == _mes_ant(x["mes"]):
                ipc[f] = ipc[ant] * (1 + x["valor"] / 100)
        base_mes = max(f for f in ipc if any(f in s_ for s_ in precios.values()))
        for clave, nombre, _ in ALIMENTOS:
            pts = [{"fecha": f, "nominal": v, "real": v * ipc[base_mes] / ipc[f]}
                   for f, v in sorted(precios.get(clave, {}).items()) if f in ipc and f <= base_mes]
            if pts:
                alimentos[clave] = {"nombre": nombre, "serie": pts}
        alimentos = {"base": base_mes, "productos": alimentos}
    except Exception as e:
        aviso(f"no se pudieron traer los precios de alimentos ({e})")
    # Compras y reservas del día desde las noticias (para los días que la API todavía no publicó)
    try:
        with open(PRENSA_ARCHIVO, encoding="utf-8") as f:
            prensa = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        prensa = {}
    try:
        ult_api = api_c[-1]["fecha"]
        buscar, d = [], dt.date.fromisoformat(ult_api) + dt.timedelta(days=1)
        while d <= hoy:
            if d.weekday() < 5 and not (d.isoformat() in prensa and "compra" in prensa[d.isoformat()] and "reservas" in prensa[d.isoformat()]):
                buscar.append(d.isoformat())
            d += dt.timedelta(days=1)
        nuevos = datos_de_prensa(buscar)
        for f, fila in nuevos.items():
            prensa.setdefault(f, {}).update(fila)
        prensa = {f: v for f, v in prensa.items() if f > (hoy - dt.timedelta(days=60)).isoformat()}
        with open(PRENSA_ARCHIVO, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(prensa.items())), f, ensure_ascii=False, indent=1)
        if nuevos:
            print("Datos de prensa:", nuevos)
    except Exception as e:
        aviso(f"no se pudieron leer las noticias del día ({e})")
    extras_prensa = [{"fecha": f, "compra": v.get("compra"), "reservas": v.get("reservas")} for f, v in sorted(prensa.items())]
    extras = SEED + extras_prensa + manuales  # lo cargado a mano tiene prioridad sobre la prensa
    try:  # el gráfico de reelección usa exactamente el mismo riesgo país que la tarjeta de arriba (incluido el de hoy)
        if "reeleccion" in historicos:
            rmap = dict(historicos["reeleccion"]["riesgo"])
            for x in mezclar(rp, "riesgo", extras):
                rmap[x["fecha"]] = x["valor"]
            historicos["reeleccion"]["riesgo"] = sorted(rmap.items())
        if "default" in historicos:
            dmap = dict(historicos["default"]["riesgo"])
            for x in mezclar(rp, "riesgo", extras):
                dmap[x["fecha"]] = x["valor"]
            historicos["default"]["riesgo"] = sorted(dmap.items())
    except Exception:
        pass
    compras = mezclar(api_c, "compra", extras)
    reservas = mezclar(api_r, "reservas", extras)
    try:
        rendimientos, av_r = rendimientos_anio(hoy, inflacion, cfg.get("rendimientos", {}))
        if av_r:
            aviso("rendimientos del año: faltan " + ", ".join(av_r))
    except Exception as e:
        aviso(f"no se pudieron calcular los rendimientos del año ({e})")
    datos = {
        "compras": compras,
        "reservas": reservas,
        "ultimoOficial": api_c[-1]["fecha"] if api_c else None,
        "generado": dt.datetime.now().strftime("%d/%m/%Y %H:%M"),
        "mesInicial": a.mes,
        "dolar": dolar,
        "alimentos": alimentos,
        "historicos": historicos,
        "escenarios": escenarios,
        "semaforo": sem,
        "patentamientos": {k: v[-60:] for k, v in patent.items()},
        "avisos": AVISOS,
        "inflacion": inflacion,
        "bonos": bonos,
        "adrs": adrs,
        "mercados": mercados,
        "rendimientos": rendimientos,
        "reservasNetas": reservas_netas,
        "indicadores": {k: v[-2:] for k, v in
                        {"reservas": reservas, "riesgo": mezclar(rp, "riesgo", extras), "minorista": tc, "tamar": tamar, "badlar": badlar}.items()},
    }

    salida = os.path.abspath(a.salida) if a.salida else SALIDA
    os.makedirs(os.path.dirname(salida), exist_ok=True)
    with open(salida, "w", encoding="utf-8") as f:
        f.write(PLANTILLA.replace("/*__DATOS__*/null", json.dumps(datos, ensure_ascii=False)))

    pend = [m["fecha"] for m in extras if m["fecha"] not in {x["fecha"] for x in api_c}]
    print(f"Datos oficiales hasta {api_c[-1]['fecha']}" + (f"; provisorios: {', '.join(sorted(set(pend)))}" if pend else ""))
    print(f"Gráfico generado: {salida}")
    if not a.no_abrir:
        webbrowser.open("file://" + salida.replace("\\", "/"))


PLANTILLA = r"""<!DOCTYPE html>
<html lang="es-AR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
<meta http-equiv="Pragma" content="no-cache">
<meta http-equiv="Expires" content="0">
<title>Tablero económico argentino</title>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600;700&display=swap" rel="stylesheet">
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<style>
:root{--bg:#edf6f0;--panel:#ffffff;--panel2:#f2f9f4;--ink:#0f2419;--muted:#4f6b5c;--line:#d3e5d9;
  --cur:#15803d;--prev:#86d6a0;--res:#2b9348;--risk:#0f766e;--fx:#14a38b;--tamar:#65a30d;--badlar:#16a34a;
  --good:#15803d;--bad:#dc2626;--goodbg:#dcf3e3;--badbg:#fde6e6;--hdr1:#0b5d3b;--hdr2:#3fae6e;color-scheme:light}
@media (prefers-color-scheme:dark){:root{--bg:#07130d;--panel:#0e1f16;--panel2:#12281c;--ink:#e4f5ea;--muted:#8db3a0;--line:#1d3b2b;
  --cur:#22c55e;--prev:#a7f0bf;--res:#4ade80;--risk:#2dd4bf;--fx:#5eead4;--tamar:#a3e635;--badlar:#86efac;
  --good:#4ade80;--bad:#f87171;--goodbg:#0f3a24;--badbg:#45181d;--hdr1:#0b5d3b;--hdr2:#2f9e5f;color-scheme:dark}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:400 15px/1.5 Archivo,"Segoe UI",system-ui,sans-serif}
.wrap{max-width:1240px;margin:0 auto;padding:0 16px 40px}
header{display:flex;flex-wrap:wrap;gap:12px 20px;align-items:center;justify-content:space-between;margin:0 -16px 6px;padding:22px 20px;
  background:linear-gradient(110deg,var(--hdr1),var(--hdr2));color:#fff;border-radius:0 0 18px 18px}
h1{margin:0;font:700 clamp(22px,3.4vw,32px)/1.15 Archivo,sans-serif;color:#fff}
header .sub{color:rgba(255,255,255,.85)}
header label{color:rgba(255,255,255,.9)!important}
header select{background:rgba(255,255,255,.18);color:#fff;border-color:rgba(255,255,255,.45)}
header select option{color:#111}
.sub,.status{color:var(--muted);font-size:14px;margin:4px 0 0}
.status{margin-top:12px}.status b{color:var(--ink)}
select,button{font:500 14px Archivo,sans-serif;color:var(--ink);background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:8px 12px;cursor:pointer}
:focus-visible{outline:2px solid var(--cur);outline-offset:2px}
.ind{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px;margin:14px 0 0}
@media (max-width:700px){.ind{grid-template-columns:repeat(2,minmax(0,1fr))}}
.ind>div{--a:var(--cur);background:linear-gradient(180deg,color-mix(in srgb,var(--a) 14%,var(--panel)),var(--panel) 70%);
  border:1px solid color-mix(in srgb,var(--a) 35%,var(--line));border-top:4px solid var(--a);border-radius:12px;padding:12px 14px}
.ind .k{color:var(--a)}
.ind .v{font-size:clamp(19px,2.2vw,25px);margin-top:2px;white-space:nowrap}
.ind .d{font-size:13px;font-variant-numeric:tabular-nums;color:var(--muted)}
.pill{display:inline-block;margin-top:6px;font-size:12.5px;font-weight:600;border-radius:999px;padding:2px 9px;background:var(--panel2);color:var(--ink)}
.pill.good{background:var(--goodbg);color:var(--good)}.pill.bad{background:var(--badbg);color:var(--bad)}
.dol{display:grid;grid-template-columns:repeat(4,minmax(150px,1fr));gap:12px;margin:12px 0 0}
@media (max-width:900px){.dol{grid-template-columns:repeat(auto-fit,minmax(170px,1fr))}}
.dol>div{--a:var(--cur);background:linear-gradient(180deg,color-mix(in srgb,var(--a) 14%,var(--panel)),var(--panel) 70%);
  border:1px solid color-mix(in srgb,var(--a) 35%,var(--line));border-top:4px solid var(--a);border-radius:12px;padding:12px 14px}
.dol .k{color:var(--a)}.dol .v{font-size:clamp(21px,2.4vw,25px);margin-top:2px}
.dol .d{font-size:13px;color:var(--muted);font-variant-numeric:tabular-nums}
.track{position:relative;height:12px;border-radius:999px;margin:16px 0 6px;
  background:linear-gradient(90deg,color-mix(in srgb,var(--good) 35%,var(--panel2)),color-mix(in srgb,var(--res) 30%,var(--panel2)) 60%,color-mix(in srgb,var(--bad) 45%,var(--panel2)))}
.track .mk{position:absolute;top:50%;width:18px;height:18px;border-radius:50%;background:var(--a);border:3px solid var(--panel);transform:translate(-50%,-50%);box-shadow:0 0 0 1px var(--a)}
.ends{display:flex;justify-content:space-between;font-size:12.5px;color:var(--muted);font-variant-numeric:tabular-nums}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:2px 0 12px}
.chips button{border-radius:999px;padding:6px 14px;background:var(--panel2);color:var(--muted)}
.chips button[aria-pressed="true"]{background:var(--cur);border-color:var(--cur);color:#fff}
.fstats{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-bottom:12px}
.fstats div{background:var(--panel2);border-radius:10px;padding:10px 12px}
.fstats .v{font-size:20px;margin-top:2px}
.duo{display:grid;grid-template-columns:minmax(0,1fr);gap:0}
.esc thead th,.rnt thead th{color:var(--ink)!important}
.esc td,.esc th{padding:7px 8px}
.esc td,.esc th,.rnt td,.rnt th{text-align:right}
.esc th:first-child,.esc td:first-child,.rnt th:first-child,.rnt td:first-child{text-align:left}
.esc thead th{color:var(--ink);background:var(--panel2)}
.esc .ud.pos{background:var(--goodbg);color:var(--good);font-weight:600}
.esc .ud.neg{background:var(--badbg);color:var(--bad);font-weight:600}
.esc tr.hoy td{font-weight:700;border-top:2px solid var(--line)}
.esc tr.prob td{font-weight:700}
.esc tr.prob td.pv{background:color-mix(in srgb,var(--res) 30%,var(--panel));color:var(--ink)}
.rnt tr.tot td{font-weight:700;background:var(--panel2)}
.rnt td.neg{color:var(--bad)} .rnt td.pos{color:var(--good)}
.rnt td.lbl small{color:var(--muted);margin-left:6px;font-size:12px}
.mkt td,.mkt th{text-align:right;padding:6px 10px}
.mkt th:first-child,.mkt td:first-child,.mkt td.nm{text-align:left}
.mkt thead th{color:var(--ink)!important;background:var(--panel2)}
.mkt tr.grp td{background:var(--panel2);font-weight:700;color:var(--muted);font-size:13px;text-align:left}
.mkt td.t{font-weight:700}
.mkt td.nm{color:var(--muted)}
.mkt td.pc{font-variant-numeric:tabular-nums;font-weight:600}
.ind select.nm{font:600 13px Archivo,sans-serif;padding:1px 4px;border-radius:6px;margin:0 2px;background:var(--panel);color:var(--ink)}
.cmp{border-radius:14px;padding:16px 18px;margin:16px 0 0;border:1px solid color-mix(in srgb,var(--good) 40%,var(--line));
  background:linear-gradient(120deg,color-mix(in srgb,var(--good) 16%,var(--panel)),var(--panel))}
.cmp.neg{border-color:color-mix(in srgb,var(--bad) 40%,var(--line));background:linear-gradient(120deg,color-mix(in srgb,var(--bad) 16%,var(--panel)),var(--panel))}
.cmp h2{font:600 14px Archivo,sans-serif;color:var(--muted);margin:0 0 6px}
.cmp .big{font:700 clamp(19px,2.4vw,24px)/1.35 Archivo,sans-serif;margin:0}
.cmp .rows{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:6px 24px;margin-top:10px;font-size:14px;font-variant-numeric:tabular-nums}
.strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin:16px 0 18px}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px;border-top:4px solid var(--line)}
.k{font:600 13px "Archivo Narrow",Archivo,sans-serif;color:var(--muted)}
.k i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:0}
.v{font:700 clamp(22px,2.6vw,28px)/1.2 Archivo,sans-serif;margin-top:4px;font-variant-numeric:tabular-nums}
.n{font-size:13px;color:var(--muted);font-variant-numeric:tabular-nums}
.up{color:var(--good)}.down{color:var(--bad)}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin-bottom:18px}
.phead{display:flex;flex-wrap:wrap;justify-content:space-between;gap:10px;align-items:center;margin-bottom:10px}
h2{margin:0;font:600 17px Archivo,sans-serif}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:999px;overflow:hidden;background:var(--panel2)}
.seg button{border:0;border-radius:999px;padding:6px 14px;background:transparent;color:var(--muted)}
.seg button[aria-pressed="true"]{background:linear-gradient(110deg,var(--hdr1),var(--hdr2));color:#fff}
.chartbox{position:relative;height:380px}.zbtn{position:absolute;top:2px;right:4px;z-index:3;background:#1a1300;color:#ffb000;border:1px solid #ffb000;font:600 11px "IBM Plex Mono",monospace;padding:3px 8px;cursor:pointer}.zbtn:hover{background:#ffb000;color:#000}.ztip{color:#777;font-size:11px;margin:2px 0 6px}.ztip b{color:#ffb000;font-weight:600}canvas{cursor:crosshair}.chartbox.sm{height:230px}
.tablewrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
th,td{padding:7px 10px;text-align:right;border-bottom:1px solid var(--line);white-space:nowrap}
tbody tr:nth-child(even){background:var(--panel2)}
th:first-child,td:first-child{text-align:left}
th{font:600 13px "Archivo Narrow",Archivo,sans-serif;color:var(--muted)}
thead th:nth-child(2){color:var(--cur)}thead th:nth-child(3){color:color-mix(in srgb,var(--prev) 65%,var(--ink))}
tfoot th{color:var(--ink);font-size:14px;border-top:2px solid var(--line)}
td small{color:var(--muted);margin-left:6px}
.tag{font-size:11px;font-weight:600;color:var(--res);border:1px solid var(--res);border-radius:4px;padding:0 4px;margin-left:6px}
footer{font-size:12.5px;color:var(--muted)}
@media (max-width:640px){.chartbox{height:300px}header{border-radius:0 0 14px 14px}}

/* ===== Estilo terminal ===== */
:root,:root:not([data-theme="light"]){--bg:#000;--panel:#070707;--panel2:#0f0f0f;--ink:#e8e8e8;--muted:#7c7c7c;--line:#262626;
  --cur:#ffb000;--prev:#3a8ee6;--res:#ffb000;--risk:#ffb000;--fx:#ffb000;--tamar:#ffb000;--badlar:#ffb000;
  --good:#00d26a;--bad:#ff3b3b;--goodbg:transparent;--badbg:transparent;--hdr1:#000;--hdr2:#000;--lbl:#5fb3ff;--amb:#ffb000;color-scheme:dark}
body{background:#000;color:var(--ink);font:12.5px/1.4 "IBM Plex Mono",Consolas,"Courier New",monospace}
.wrap{max-width:1500px;padding:0 8px 30px}
header{background:#111;border-radius:0;margin:0 -8px;padding:6px 10px;border-bottom:1px solid var(--amb);display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px}
.cmdk{background:var(--amb);color:#000;font-weight:700;padding:1px 8px}
h1{font:700 14px "IBM Plex Mono",monospace;color:var(--amb);letter-spacing:.05em;margin:0}
header .sub{color:#777;margin:0;font-size:12px}
.hdr-r{margin-left:auto;display:flex;align-items:center;gap:8px;color:#9aa;font-size:12px}
header select{background:#000;color:var(--amb);border:1px solid #444;border-radius:0;font:600 12px "IBM Plex Mono",monospace;padding:2px 6px}
header select option{color:#fff;background:#000}
.live{color:var(--good)}
.fk{display:flex;flex-wrap:wrap;gap:4px;margin:0 -8px;padding:6px 8px;border-bottom:1px solid #222;background:#000}
.fk button{background:#1c1c1c;color:#ddd;border:1px solid #2e2e2e;border-radius:0;padding:8px 16px;font:600 14px "IBM Plex Mono",monospace;cursor:pointer;min-height:38px}
.fk button:hover{background:#2a2a2a}
@media (max-width:700px){.fk button{padding:8px 11px;font-size:13px;flex:1 1 auto}}
.fk button b{color:var(--amb);margin-right:4px}
.fk button[aria-pressed="true"]{background:var(--amb);color:#000}.fk button[aria-pressed="true"] b{color:#000}
.tick{white-space:nowrap;overflow:hidden;margin:0 -8px;padding:5px 0;border-bottom:1px solid #222;background:#050505;color:#ccc;font-size:12px;position:relative}
.tick-track{display:inline-flex;width:max-content;animation:cinta var(--dur,60s) linear infinite;will-change:transform}
.tick-track>div{display:inline-flex;padding-left:10px}
.tick:hover .tick-track,.tick:focus-within .tick-track{animation-play-state:paused}
@keyframes cinta{from{transform:translateX(0)}to{transform:translateX(-50%)}}
@media (prefers-reduced-motion:reduce){.tick{overflow-x:auto}.tick-track{animation:none}}
.tick b{color:var(--amb);margin-right:4px}.tick span.t{margin-right:22px}
.status{color:#777;font-size:11.5px;margin:6px 0 0}.status b{color:var(--ink)}
.panel,.stat,.ind>div,.dol>div,.cmp,.cmp.neg{background:var(--panel)!important;border:1px solid var(--line)!important;border-radius:0!important;box-shadow:none}
.ind>div,.dol>div{border-top:1px solid var(--line)!important;padding:8px 10px}
.stat{border-top:1px solid var(--line)!important}
.panel{padding:0 0 8px;margin-bottom:6px}
.phead{background:#1a1300;margin:0 0 8px;padding:4px 10px;border-bottom:1px solid #2a2200}
.phead h2,.cmp h2{font:700 11.5px "IBM Plex Mono",monospace;color:var(--amb);letter-spacing:.06em;text-transform:uppercase;margin:0}
.panel>.chartbox,.panel>p,.panel>.tablewrap,.panel>.chips,.panel>.fstats,.panel>div:not(.phead){margin-left:10px;margin-right:10px}
.k,.ind .k,.dol .k{font:500 11px "IBM Plex Mono",monospace;color:var(--lbl)!important;text-transform:uppercase;letter-spacing:.03em}
.k i{border-radius:0}
.v,.ind .v,.dol .v{font:700 19px "IBM Plex Mono",monospace;color:#fff}
.n,.d,.ind .d,.dol .d{color:#888;font-size:11.5px}
.pill{border-radius:0;background:transparent!important;padding:0;font-weight:600;color:#888}
.pill.good{color:var(--good)}.pill.bad{color:var(--bad)}
.up{color:var(--good)!important}.down{color:var(--bad)!important}
.ind,.dol{gap:6px;margin-top:6px}.strip{gap:6px;margin:6px 0}
.cmp{margin-top:6px;padding:8px 10px}
.cmp .big{font:600 15px/1.4 "IBM Plex Mono",monospace;color:#fff}
.cmp .rows{font-size:12px;color:#bbb}
.seg{border-radius:0;border:1px solid #333;background:#000}
.seg button{border-radius:0;padding:2px 9px;font:500 11px "IBM Plex Mono",monospace;color:#aaa}
.seg button[aria-pressed="true"]{background:var(--amb)!important;color:#000}
.chips button{border-radius:0;background:#1c1c1c;border:0;color:#ccc;font:500 11.5px "IBM Plex Mono",monospace}
.chips button[aria-pressed="true"]{background:var(--amb);color:#000}
.fstats div{background:#0f0f0f;border-radius:0}
table{font-size:12px}
th{color:var(--lbl)!important;font:500 11px "IBM Plex Mono",monospace;background:transparent!important;border-bottom:1px solid #222}
td{border-bottom:0;padding:3px 10px}
tbody tr:nth-child(even) td{background:#0d0d0d}
.mkt td.t,.esc td:first-child{color:var(--amb);font-weight:600}
.mkt td.nm{color:#999}
.mkt td.pc{background:transparent!important}
.mkt tr.grp td{background:#111!important;color:var(--amb);font-size:11px;letter-spacing:.05em;text-transform:uppercase}
.esc .ud.pos,.esc .ud.neg{background:transparent}
.esc tr.prob td.pv{background:transparent;color:var(--amb)}
.rnt tr.tot td{background:#111}
.tag{border-radius:0;color:var(--amb);border-color:var(--amb)}
footer{color:#555;font-size:10.5px;margin-top:6px}
select.nm{background:#000!important;color:var(--amb)!important;border:1px solid #444!important;border-radius:0!important;font:600 11px "IBM Plex Mono",monospace!important}
[data-sec].oculto{display:none!important}
#ind>div.enlace,#dol>div.enlace{cursor:pointer;transition:transform .12s,box-shadow .12s}
#ind>div.enlace:hover,#dol>div.enlace:hover,#ind>div.enlace:focus-visible,#dol>div.enlace:focus-visible{transform:translateY(-2px);box-shadow:0 0 0 1px var(--a,#ffb000),0 6px 16px rgba(0,0,0,.5);outline:none}
#ind>div.enlace .k::after,#dol>div.enlace .k::after{content:" ↗";opacity:.45}
@keyframes destello{0%{box-shadow:0 0 0 2px #ffb000,0 0 24px rgba(255,176,0,.55)}100%{box-shadow:0 0 0 0 transparent}}
section.panel.destacado{animation:destello 1.6s ease-out}
table.mon td.c{text-align:center;font-weight:600;border-radius:3px}
table.mon td.c span{display:inline-block;min-width:64px;padding:3px 6px;border-radius:3px}
table.mon .tag{display:inline-block;padding:3px 10px;border-radius:12px;font-size:11px;font-weight:700;color:#000;white-space:nowrap}
table.mon tr.tot td{border-top:2px solid #666;font-weight:700}
.calc{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:0 10px 10px;padding:8px 10px;background:#0d0d0d;border:1px solid var(--line)}
.calc label{color:var(--lbl);font-size:12px}
.calc input{width:120px;background:#000;color:var(--amb);border:1px solid #444;font:600 14px "IBM Plex Mono",monospace;padding:4px 6px}
.calc #itres{color:#ddd;font-size:12.5px}
.sem td:nth-child(2){color:#999;text-align:center}
.sem .dot{display:inline-block;width:14px;height:14px;border-radius:50%}
.sem td.sv{text-align:center}
.gobs{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px;margin:0 10px 8px}
@media (max-width:800px){.gobs{grid-template-columns:repeat(2,minmax(0,1fr))!important}}
.gobs>div{background:#0d0d0d;border:1px solid var(--line);border-top:3px solid var(--c);padding:8px 10px}
.gobs .nm{color:var(--c);font-weight:700;font-size:12px;letter-spacing:.04em}
.gobs .fe{color:#777;font-size:10.5px}
.gobs .pc{font:700 24px "IBM Plex Mono",monospace;color:var(--c);margin-top:4px}
.gobs .ab{color:#fff;font-weight:600;font-size:12px}
.gobs .rg{color:#888;font-size:11px}
.ley{display:inline-block;border:1px solid #555;color:#aaa;font-size:10.5px;padding:0 4px}.ley.ny{border-color:var(--amb);color:var(--amb)}
#tbon td.tir{color:var(--amb);font-weight:600}
#tbon tr[data-bono]{cursor:pointer}#tbon tr.sel td{background:#1a1300!important}
#tbon td,#tbon th{padding:4px 8px}
.panel>p.n,.panel>p{padding:0 10px}
.mkt td:nth-child(2),.esc td:nth-child(2n){color:#fff;font-weight:600}
.duo{gap:0}
@media (max-width:700px){.hdr-r{margin-left:0}header .sub{display:none}}

/* ===== Mejoras visuales para pantallas de PC ===== */
.panel{border-radius:6px!important;box-shadow:0 1px 0 #1b1b1b,0 6px 18px rgba(0,0,0,.45);background:linear-gradient(180deg,#0b0b0b,#070707)!important}
.panel .phead{border-radius:6px 6px 0 0;padding:7px 12px;background:linear-gradient(90deg,#1f1700,#120d00)}
.phead h2{font-size:12.5px!important}
.panel>p.n{color:#8a8a8a;line-height:1.5}
.gobs>div{border-radius:4px}
.ind>div,.dol>div{border-radius:4px!important}
.seg button{border-radius:3px}
canvas{image-rendering:auto}
@media (min-width:1150px){
  .wrap{max-width:1760px;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));column-gap:16px;align-items:start}
  .wrap>*{grid-column:1/-1}
  .wrap>section.panel{grid-column:auto}
  .wrap>section.panel.ancho,.wrap>section.panel.solo{grid-column:1/-1}
  .wrap.tab{grid-auto-flow:row dense}
  .duo{grid-template-columns:repeat(2,minmax(0,1fr))!important;gap:14px!important}
}
/* notas plegables, paneles con la misma altura por fila y detalles finos */
details.nota{margin:6px 10px 0;border-top:1px dashed #262626;padding-top:4px}
details.nota summary{cursor:pointer;color:#8a8a8a;font-size:11px;letter-spacing:.04em;list-style:none;user-select:none;padding:2px 0}
details.nota summary::-webkit-details-marker{display:none}
details.nota summary::before{content:"ⓘ ";color:var(--amb)}
details.nota[open] summary{color:var(--amb)}
details.nota>p{margin:4px 0 2px!important;padding:0!important;color:#9a9a9a!important}
.panel{transition:border-color .2s,box-shadow .2s}
.panel:hover{border-color:#3a2c00!important;box-shadow:0 1px 0 #1b1b1b,0 8px 22px rgba(0,0,0,.55),0 0 0 1px rgba(255,176,0,.08)}
.gobs .pc{font-size:22px}
@media (min-width:1150px){.wrap{align-items:stretch}.wrap>section.panel{display:flex;flex-direction:column}.wrap>section.panel>details.nota{margin-top:auto}
  .wrap>section.panel:not(.ancho):not(.solo)>.chartbox{flex:1 1 auto;height:auto!important;min-height:300px;max-height:none!important}}
@media (min-width:1150px) and (max-width:1400px){.wrap>section.panel:not(.ancho) .gobs{grid-template-columns:repeat(2,minmax(0,1fr))!important}}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <span class="cmdk">ARG</span>
    <h1>TABLERO ECONÓMICO ARGENTINO &lt;GO&gt;</h1>
    <span class="sub">BCRA | FX | TASAS | BONOS | MERCADOS | IPC</span>
    <span class="hdr-r"><label for="mes">MES</label> <select id="mes"></select> <span id="clk"></span> <span class="live">● LIVE</span></span>
  </header>
  <nav class="fk" id="fk" aria-label="Secciones">
    <button type="button" data-tab="todo" aria-pressed="true"><b>1)</b>TODO</button>
    <button type="button" data-tab="resumen" aria-pressed="false"><b>2)</b>RESUMEN</button>
    <button type="button" data-tab="compras" aria-pressed="false"><b>3)</b>COMPRAS</button>
    <button type="button" data-tab="reservas" aria-pressed="false"><b>4)</b>RESERVAS</button>
    <button type="button" data-tab="fx" aria-pressed="false"><b>5)</b>FX/BANDAS</button>
    <button type="button" data-tab="bonos" aria-pressed="false"><b>6)</b>BONOS/POLÍTICA</button>
    <button type="button" data-tab="adrs" aria-pressed="false"><b>7)</b>MERCADOS</button>
    <button type="button" data-tab="ipc" aria-pressed="false"><b>8)</b>IPC</button>
    <button type="button" data-tab="actividad" aria-pressed="false"><b>9)</b>ACTIVIDAD</button>
    <button type="button" data-tab="brasil" aria-pressed="false"><b>0)</b>BRASIL</button>
  </nav>
  <div class="tick" id="tick"></div>
  <p class="status" id="status"></p>
  <p class="ztip">Tip: arrastrá sobre cualquier gráfico para ampliar un tramo; doble clic o <b>↺ Ver todo</b> para volver.</p>
  <section data-sec="resumen" class="ind" id="ind" aria-label="Indicadores del día"></section>
  <section data-sec="resumen fx" class="dol" id="dol" aria-label="Dólar, bandas y brecha"></section>
  <section data-sec="resumen compras" class="cmp" id="cmp" aria-live="polite"></section>
  <section data-sec="resumen compras" class="strip" id="stats"></section>
  <section data-sec="compras" class="panel">
    <div class="phead">
      <h2 id="t1">Compras por rueda</h2>
      <div class="seg" role="group" aria-label="Modo del gráfico">
        <button type="button" data-mode="daily" aria-pressed="true">Diarias</button>
        <button type="button" data-mode="cum" aria-pressed="false">Acumulado</button>
      </div>
    </div>
    <div class="chartbox"><canvas id="c1"></canvas></div>
  </section>
  <section data-sec="compras" class="panel">
    <div class="phead"><h2>Compras del BCRA por mes, últimos 12 meses</h2><span class="n" id="m12tot"></span></div>
    <div class="chartbox" style="height:320px"><canvas id="c6" aria-label="Compras netas de divisas del BCRA por mes en los últimos 12 meses"></canvas></div>
    <p class="n" id="m12n" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="reservas" class="panel">
    <div class="phead"><h2>Reservas internacionales brutas</h2></div>
    <div class="chartbox sm"><canvas id="c2"></canvas></div>
  </section>
  <section data-sec="fx" class="panel">
    <div class="phead"><h2>Bandas cambiarias y dólar mayorista</h2>
      <div class="seg" role="group" aria-label="Período de bandas">
        <button type="button" data-b="90" aria-pressed="true">3 meses</button>
        <button type="button" data-b="365" aria-pressed="false">1 año</button>
        <button type="button" data-b="0" aria-pressed="false">Todo</button>
      </div></div>
    <div class="chartbox sm" style="height:300px"><canvas id="c3" aria-label="Piso y techo de la banda cambiaria con el dólar mayorista"></canvas></div>
  </section>

  <section data-sec="fx" class="panel">
    <div class="phead"><h2>Brecha CCL / MEP</h2>
      <div class="seg" role="group" aria-label="Período de la brecha">
        <button type="button" data-cm="90" aria-pressed="false">3 meses</button>
        <button type="button" data-cm="365" aria-pressed="true">1 año</button>
        <button type="button" data-cm="0" aria-pressed="false">2 años</button>
      </div></div>
    <div class="chartbox sm" style="height:280px"><canvas id="c5" aria-label="Brecha entre el dólar contado con liquidación y el MEP, en porcentaje"></canvas></div>
    <p class="n" id="ncm" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="ppat">
    <div class="phead"><h2 id="patt">Patentamientos</h2>
      <div class="seg" role="group" aria-label="Vehículo">
        <button type="button" data-pat="autos" aria-pressed="true">Autos</button>
        <button type="button" data-pat="motos" aria-pressed="false">Motos</button>
      </div></div>
    <div class="gobs" id="patcards"></div>
    <div class="chartbox" style="height:320px"><canvas id="c20" aria-label="Patentamientos mensuales del año actual contra el año anterior"></canvas></div>
    <p class="n" id="npat" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="pesc">
    <div class="phead"><h2 id="esct">Escrituras de compraventa en CABA</h2></div>
    <div class="gobs" id="esccards"></div>
    <div class="chartbox" style="height:380px"><canvas id="c56" aria-label="Cantidad de escrituras de compraventa por mes en la Ciudad de Buenos Aires, una línea por año"></canvas></div>
    <p class="n" id="escn" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="phac">
    <div class="phead"><h2 id="hact">Hacienda en el Mercado Agroganadero</h2>
      <div class="seg" role="group" aria-label="Categoría"><button type="button" data-hacc="novillito" aria-pressed="true">Novillito</button><button type="button" data-hacc="novillo" aria-pressed="false">Novillo</button><button type="button" data-hacc="vaquillona" aria-pressed="false">Vaquillona</button></div>
      <div class="seg" role="group" aria-label="Moneda"><button type="button" data-hacm="ars" aria-pressed="true">$</button><button type="button" data-hacm="usd" aria-pressed="false">US$</button><button type="button" data-hacm="real" aria-pressed="false">$ de hoy</button></div>
      <div class="seg" role="group" aria-label="Período"><button type="button" data-hacp="6" aria-pressed="true">6 meses</button><button type="button" data-hacp="12" aria-pressed="false">1 año</button><button type="button" data-hacp="0" aria-pressed="false">Todo</button></div></div>
    <div class="gobs" id="haccards"></div>
    <div class="chartbox" style="height:340px"><canvas id="c57" aria-label="Precio promedio por remate de novillito, novillo o vaquillona en el Mercado Agroganadero de Cañuelas"></canvas></div>
    <p class="n" id="hacn" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="pmora">
    <div class="phead"><h2>Mora del crédito al sector privado (ratio de irregularidad)</h2>
      <div class="seg" role="group" aria-label="Período">
        <button type="button" data-mo="2" aria-pressed="true">2 años</button>
        <button type="button" data-mo="5" aria-pressed="false">5 años</button>
        <button type="button" data-mo="0" aria-pressed="false">Desde 2010</button>
      </div></div>
    <div class="gobs" id="mocards"></div>
    <div class="chartbox" style="height:360px"><canvas id="c28" aria-label="Ratio de irregularidad del crédito a familias y empresas"></canvas></div>
    <p class="n" id="nmo" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="pene">
    <div class="phead"><h2 id="enet">Nafta en dólares vs Brent</h2>
      <div class="seg" role="group" aria-label="Vista">
        <button type="button" data-en="usd" aria-pressed="true">Nafta USD vs Brent (24 meses)</button>
        <button type="button" data-en="brent" aria-pressed="false">Brent (5 años)</button>
        <button type="button" data-en="pesos" aria-pressed="false">Nafta en pesos (5 años)</button>
      </div></div>
    <div class="gobs" id="encards"></div>
    <div class="chartbox" style="height:420px"><canvas id="c30" aria-label="Precio de la nafta en dólares y del petróleo Brent"></canvas></div>
    <p class="n" id="nene" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="pmon">
    <div class="phead"><h2 id="pmont">Monitor sectorial del EMAE</h2></div>
    <div class="gobs" id="pmonc"></div>
    <div class="tablewrap"><table class="mkt mon" id="tmon"></table></div>
    <p class="n" id="pmonn" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="pvon">
    <div class="phead"><h2 id="pvont">Ventas online en supermercados</h2></div>
    <div class="gobs" id="pvonc"></div>
    <div class="duo"><div class="chartbox" style="height:300px"><canvas id="c44" aria-label="Participación de las ventas online en supermercados"></canvas></div>
    <div class="chartbox" style="height:300px"><canvas id="c45" aria-label="Ventas reales de supermercados por canal"></canvas></div></div>
    <p class="n" id="pvonn" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="pcom2">
    <div class="phead"><h2 id="pcom2t">Ventas en comercios (reales, desestacionalizadas)</h2></div>
    <div class="gobs" id="pcom2c"></div>
    <div class="chartbox" style="height:340px"><canvas id="c46" aria-label="Ventas reales de supermercados, mayoristas y shoppings"></canvas></div>
    <p class="n" id="pcom2n" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="psec">
    <div class="phead"><h2 id="psect"></h2></div>
    <div class="chartbox" style="height:380px"><canvas id="c37" aria-label="Actividad por sectores, desestacionalizada, noviembre 2023 = 100"></canvas></div>
    <p class="n" id="psecn" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="pcons">
    <div class="phead"><h2 id="pconst"></h2></div>
    <div class="chartbox" style="height:340px"><canvas id="c38" aria-label="Consumo privado desestacionalizado trimestral"></canvas></div>
    <p class="n" id="pconsn" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="ppbi">
    <div class="phead"><h2 id="ppbit"></h2></div>
    <div class="chartbox" style="height:320px"><canvas id="c39" aria-label="Crecimiento anual del PBI"></canvas></div>
    <p class="n" id="ppbin" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="pbal">
    <div class="phead"><h2 id="pbalt"></h2></div>
    <div class="chartbox" style="height:320px"><canvas id="c40" aria-label="Balanza comercial energética, suma de 12 meses"></canvas></div>
    <p class="n" id="pbaln" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="pemae">
    <div class="phead"><h2>Actividad económica (EMAE desestacionalizado, 2004 = 100)</h2></div>
    <div class="chartbox" style="height:360px"><canvas id="c24" aria-label="EMAE desestacionalizado desde 2010 con cambios de gobierno"></canvas></div>
    <p class="n" id="nemae" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="pcom">
    <div class="phead"><h2>Balance comercial: exportaciones e importaciones (mensual, USD millones)</h2></div>
    <div class="gobs" id="comcards"></div>
    <div class="chartbox" style="height:340px"><canvas id="c25" aria-label="Exportaciones e importaciones mensuales desde 2023"></canvas></div>
    <p class="n" id="ncom" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="pserv">
    <div class="phead"><h2>Ingreso de dólares por servicios y turismo (suma de 12 meses)</h2>
      <div class="seg" role="group" aria-label="Serie">
        <button type="button" data-sv="t" aria-pressed="true">Turismo y viajes</button>
        <button type="button" data-sv="s" aria-pressed="false">Total servicios</button>
      </div></div>
    <div class="chartbox" style="height:320px"><canvas id="c19" aria-label="Cobros de servicios y de turismo en el mercado de cambios, suma de 12 meses"></canvas></div>
    <p class="n" id="nserv" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="actividad" class="panel" id="psem">
    <div class="phead"><h2>Semáforo de actividad económica</h2></div>
    <div class="tablewrap"><table class="mkt sem" id="tsem"></table></div>
    <p class="n" id="nsem" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="ipc" class="panel" id="pinf">
    <div class="phead"><h2>Inflación mensual (INDEC)</h2><span class="n" id="infsub"></span></div>
    <div class="chartbox" style="height:300px"><canvas id="c8" aria-label="Inflación mensual del INDEC de los últimos 24 meses, con la interanual"></canvas></div>
  </section>

  <section data-sec="bonos" class="panel" id="pbon">
    <div class="phead"><h2>Bonos soberanos en dólares (MEP)</h2></div>
    <div class="tablewrap"><table class="mkt" id="tbon"></table></div>
    <p class="n" style="margin:8px 0 0">Precio sucio cada 100 nominales en USD MEP (especie D), liquidación T+1. TIR efectiva anual; vs curva: desvío contra la curva de los bonos de la reestructuración de su misma ley; spread: contra el Tesoro de EE.UU. a igual duration. Hacé clic en un bono para ver sus flujos pendientes. Fuentes: data912, Yahoo Finance.</p>
    <div id="flujos" style="margin-top:8px"></div>
  </section>

  <section data-sec="bonos" class="panel" id="preel">
    <div class="phead"><h2>Probabilidad de reelección de Milei implícita en el riesgo país y confianza en el gobierno</h2>
      <div class="seg" role="group" aria-label="Período">
        <button type="button" data-re="anio" aria-pressed="true">En el año</button>
        <button type="button" data-re="12" aria-pressed="false">12 meses</button>
        <button type="button" data-re="todo" aria-pressed="false">Desde 2024</button>
      </div></div>
    <div class="gobs" id="recards" style="grid-template-columns:repeat(5,minmax(0,1fr))"></div>
    <div class="chartbox" style="height:380px"><canvas id="c23" aria-label="Probabilidad de reelección implícita en el riesgo país y el Índice de Confianza en el Gobierno"></canvas></div>
    <p class="n" id="nre" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="bonos" class="panel" id="ppoly">
    <div class="phead"><h2>Presidenciales 2027 según Polymarket</h2>
      <div class="seg" role="group" aria-label="Período">
        <button type="button" data-po="90" aria-pressed="false">90 días</button>
        <button type="button" data-po="todo" aria-pressed="true">Todo</button>
      </div></div>
    <div class="gobs" id="pocards"></div>
    <div class="chartbox" style="height:340px"><canvas id="c50" aria-label="Probabilidad de ganar las presidenciales 2027 de cada candidato según Polymarket"></canvas></div>
    <p class="n" id="npo" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="bonos" class="panel" id="pdef">
    <div class="phead"><h2>Probabilidad de default implícita en el riesgo país</h2>
      <div class="seg" role="group" aria-label="Período">
        <button type="button" data-pd="1" aria-pressed="false">12 meses</button>
        <button type="button" data-pd="5" aria-pressed="false">5 años</button>
        <button type="button" data-pd="todo" aria-pressed="true">Desde 1999</button>
      </div>
      <div class="seg" role="group" aria-label="Recupero supuesto">
        <button type="button" data-rec="0.25" aria-pressed="true">Rec. 25%</button>
        <button type="button" data-rec="0.4" aria-pressed="false">40%</button>
        <button type="button" data-rec="0.55" aria-pressed="false">55%</button>
      </div></div>
    <div class="gobs" id="pdcards"></div>
    <div class="chartbox" style="height:360px"><canvas id="c51" aria-label="Probabilidad de default acumulada a 1, 5 y 10 años implícita en el riesgo país"></canvas></div>
    <p class="n" id="npd" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="bonos" class="panel" id="psfs">
    <div class="phead"><h2 id="psfst">Fundamentos contra spread: BT-SFS de BondTerminal</h2>
      <div class="seg" role="group" aria-label="Región">
        <button type="button" data-sr="todo" aria-pressed="true">Todos</button>
        <button type="button" data-sr="latam" aria-pressed="false">Latam</button>
        <button type="button" data-sr="europa" aria-pressed="false">Europa y A. Central</button>
        <button type="button" data-sr="mena" aria-pressed="false">Medio Oriente</button>
        <button type="button" data-sr="africa" aria-pressed="false">África</button>
        <button type="button" data-sr="asia" aria-pressed="false">Asia</button>
      </div>
      <div class="seg" role="group" aria-label="Escala">
        <button type="button" data-ss="lin" aria-pressed="true">Lineal</button>
        <button type="button" data-ss="log" aria-pressed="false">Log</button>
      </div></div>
    <div class="gobs" id="sfscards"></div>
    <div class="chartbox" style="height:520px"><canvas id="c52" aria-label="Puntaje de fundamentos BT-SFS contra spread soberano por país"></canvas></div>
    <p class="n" id="nsfs" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="bonos" class="panel" id="pfis">
    <div class="phead"><h2 id="pfist"></h2></div>
    <div class="chartbox" style="height:340px"><canvas id="c42" aria-label="Resultado fiscal del Sector Público Nacional en porcentaje del PBI"></canvas></div>
    <p class="n" id="pfisn" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="bonos" class="panel" id="ppre">
    <div class="phead"><h2 id="pret">Preocupaciones de los argentinos (% de menciones)</h2></div>
    <div class="chartbox" style="height:360px"><canvas id="c31" aria-label="Evolución del porcentaje de menciones de cada problema en la encuesta de la UdeSA"></canvas></div>
    <div class="tablewrap"><table class="mkt" id="tpre"></table></div>
    <p class="n" id="npre" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="bonos" class="panel" id="pk">
    <div class="phead"><h2>Escenarios: precio según probabilidad K</h2></div>
    <div class="tablewrap"><table class="esc" id="tesc"></table></div>
    <p class="n" id="nesc" style="margin:8px 0 0"></p>
  </section>
  <section data-sec="reservas" class="panel" id="rn">
    <div class="phead"><h2>Reservas netas y convertibilidad</h2></div>
    <div class="tablewrap"><table class="rnt" id="trn"></table></div>
    <p class="n" id="nrn" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="reservas" class="panel" id="pgob">
    <div class="phead"><h2>Reservas internacionales del BCRA por gobierno</h2></div>
    <div class="gobs" id="gobs"></div>
    <div class="chartbox" style="height:420px"><canvas id="c14" aria-label="Reservas internacionales diarias del BCRA desde diciembre de 2007, coloreadas por gobierno"></canvas></div>
    <p class="n" id="ngob" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="fx compras" class="panel" id="pahorro">
    <div class="phead"><h2 id="pahorrot">Compras de dólares para ahorro: ¿quedan en los bancos o se van?</h2></div>
    <div class="gobs" id="pahorroc"></div>
    <div class="chartbox" style="height:340px"><canvas id="c47" aria-label="Destino de las compras de dólares para ahorro y dólar oficial ajustado por inflación"></canvas></div>
    <p class="n" id="pahorron" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="fx compras" class="panel" id="pph">
    <div class="phead"><h2>Compras netas de dólares de personas humanas</h2></div>
    <div class="chartbox" style="height:320px"><canvas id="c13" aria-label="Compras netas mensuales de moneda extranjera de las personas humanas, en millones de dólares"></canvas></div>
    <p class="n" id="nph" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="fx" class="panel" id="pitc">
    <div class="phead"><h2>Tipo de cambio real multilateral (ITCRM, BCRA)</h2>
      <div class="seg" role="group" aria-label="Período">
        <button type="button" data-it="milei" aria-pressed="true">Gobierno Milei</button>
        <button type="button" data-it="5" aria-pressed="false">5 años</button>
        <button type="button" data-it="0" aria-pressed="false">Desde 1997</button>
      </div></div>
    <div class="gobs" id="itcards"></div>
    <div class="calc">
      <label for="itdol">Si el dólar oficial (A3500) fuera $</label>
      <input id="itdol" type="number" inputmode="decimal" step="10" min="1">
      <span id="itres"></span>
    </div>
    <div class="chartbox" style="height:380px"><canvas id="c33" aria-label="Índice de tipo de cambio real multilateral diario"></canvas></div>
    <p class="n" id="nitc" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="fx" class="panel" id="pbm">
    <div class="phead"><h2 id="bmt">Precio del Big Mac en dólares</h2>
      <div class="seg" role="group" aria-label="Vista">
        <button type="button" data-bm="sel" aria-pressed="true">Ranking</button>
        <button type="button" data-bm="todos" aria-pressed="false">Todos los países</button>
        <button type="button" data-bm="hist" aria-pressed="false">Evolución</button>
      </div></div>
    <div class="gobs" id="bmcards"></div>
    <div class="chartbox" id="bmbox" style="height:520px"><canvas id="c27" aria-label="Precio del Big Mac en dólares por país"></canvas></div>
    <p class="n" id="nbm" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="fx" class="panel" id="ptcr">
    <div class="phead"><h2 id="tcrt">Dólar oficial y CCL ajustados por ITCRM</h2></div>
    <div class="chartbox" style="height:380px"><canvas id="c11" aria-label="Dólar oficial y contado con liquidación ajustados por tipo de cambio real multilateral desde 2001"></canvas></div>
    <p class="n" id="ntcr" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="reservas" class="panel" id="pbma">
    <div class="phead"><h2>Base monetaria amplia en términos reales (nov-23 = 100)</h2></div>
    <div class="chartbox" style="height:380px"><canvas id="c35" aria-label="Base monetaria amplia deflactada por inflación desde 2003"></canvas></div>
    <p class="n" id="nbma" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="reservas" class="panel" id="poro">
    <div class="phead"><h2>Oro en el Banco Central (USD millones)</h2></div>
    <div class="chartbox" style="height:340px"><canvas id="c26" aria-label="Valor diario del oro en las reservas del BCRA"></canvas></div>
    <p class="n" id="noro" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="brasil" class="panel" id="pbrres">
    <div class="phead"><h2>Brasil: stock de reservas y dólar</h2>
      <div class="seg" role="group" aria-label="Período">
        <button type="button" data-br="1" aria-pressed="false">1 año</button>
        <button type="button" data-br="2022" aria-pressed="true">Desde 2022</button>
        <button type="button" data-br="6" aria-pressed="false">6 años</button>
      </div></div>
    <div class="gobs" id="brcards"></div>
    <div class="chartbox" style="height:360px"><canvas id="c22" aria-label="Reservas internacionales de Brasil y tipo de cambio real por dólar"></canvas></div>
    <p class="n" id="nbr" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="brasil" class="panel" id="preal">
    <div class="phead"><h2>Real brasileño a precios de hoy (ITCRB Brasil)</h2>
      <div class="seg" role="group" aria-label="Período">
        <button type="button" data-rb="0" aria-pressed="true">Desde 1997</button>
        <button type="button" data-rb="10" aria-pressed="false">10 años</button>
        <button type="button" data-rb="2" aria-pressed="false">2 años</button>
      </div></div>
    <div class="gobs" id="realcards" style="grid-template-columns:repeat(5,minmax(0,1fr))"></div>
    <div class="chartbox" style="height:380px"><canvas id="c21" aria-label="Precio del real brasileño en pesos a precios de hoy desde 1997"></canvas></div>
    <p class="n" id="nreal" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="brasil" class="panel" id="pmepbr">
    <div class="phead"><h2 id="mepbrt">Dólar MEP real ajustado por tipo de cambio real con Brasil</h2></div>
    <div class="chartbox" style="height:360px"><canvas id="c17" aria-label="Dólar MEP ajustado por el tipo de cambio real bilateral con Brasil desde 2001"></canvas></div>
    <p class="n" id="nmepbr" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="adrs" class="panel" id="prend">
    <div class="phead"><h2 id="rendt">Rendimientos del año en pesos</h2></div>
    <div class="chartbox" style="height:380px"><canvas id="c34" aria-label="Rendimiento en pesos de cada activo en el año, comparado con la inflación"></canvas></div>
    <p class="n" id="nrend" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="adrs" class="panel" id="pmerc">
    <div class="phead"><h2>Futuros de índices y commodities</h2><span class="n" id="mercts"></span></div>
    <div class="tablewrap"><table class="mkt" id="tmerc"></table></div>
    <p class="n" style="margin:8px 0 0">Último precio de los contratos de futuros más cercanos (el de los índices se negocia casi las 24 horas, también antes de que abra Wall Street). Soja, maíz y trigo pasados a dólares por tonelada. Variación del día contra el cierre anterior. Se actualiza con cada ejecución del tablero (cada 15 minutos en horario hábil), con unos 10 a 15 minutos de demora. Fuente: Yahoo Finance (CME, ICE, NYMEX, COMEX y CBOT).</p>
  </section>

  <section data-sec="adrs" class="panel" id="padr">
    <div class="phead"><h2>ADRs argentinos en Nueva York</h2></div>
    <div class="tablewrap"><table class="mkt" id="tadr"></table></div>
    <p class="n" style="margin:8px 0 0">Precio en USD y variación porcentual (cierre o último precio disponible). Fuente: Yahoo Finance.</p>
  </section>

  <section data-sec="adrs" class="panel" id="pmerv">
    <div class="phead"><h2 id="mervt">Merval ajustado por inflación desde diciembre 2001</h2></div>
    <div class="chartbox" style="height:340px"><canvas id="c12" aria-label="Índice Merval ajustado por inflación desde diciembre de 2001"></canvas></div>
    <p class="n" id="nmerv" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="ipc" class="panel" id="psal">
    <div class="phead"><h2 id="salt">Índice de salarios (INDEC)</h2>
      <div class="seg" role="group" aria-label="Vista">
        <button type="button" data-sal="mm" aria-pressed="true">Salario e inflación</button>
        <button type="button" data-sal="real" aria-pressed="false">Salario real</button>
      </div></div>
    <div class="gobs" id="salcards" style="grid-template-columns:repeat(5,minmax(0,1fr))"></div>
    <div class="chartbox" style="height:320px"><canvas id="c18" aria-label="Índice de salarios: variación mensual y salario real"></canvas></div>
    <p class="n" id="nsal" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="ipc" class="panel" id="prem">
    <div class="phead"><h2 id="remt">Salario promedio real del sector privado</h2>
      <div class="seg" role="group" aria-label="Frecuencia"><button type="button" data-remf="t" aria-pressed="true">Trimestral</button><button type="button" data-remf="m" aria-pressed="false">Mensual</button></div></div>
    <div class="gobs" id="remcards"></div>
    <div class="chartbox" style="height:360px"><canvas id="c58" aria-label="Salario promedio real de los asalariados registrados del sector privado, a precios del último mes"></canvas></div>
    <p class="n" id="remn" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="ipc" class="panel" id="prel">
    <div class="phead"><h2 id="relt">Ajuste de precios relativos</h2></div>
    <div class="chartbox" id="relbox" style="height:560px"><canvas id="c32" aria-label="Cambio del gasto mensual por rubro por el cambio de precios relativos"></canvas></div>
    <p class="n" id="nrel" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="ipc" class="panel" id="preg">
    <div class="phead"><h2 id="pregt"></h2></div>
    <div class="chartbox" style="height:320px"><canvas id="c41" aria-label="Ratio precios regulados sobre IPC general, base junio 2019"></canvas></div>
    <p class="n" id="pregn" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="ipc" class="panel" id="pveh">
    <div class="phead"><h2 id="pveht"></h2></div>
    <div class="chartbox" style="height:320px"><canvas id="c55" aria-label="Precio de los autos relativo al resto de los precios, base junio 2019 igual a 100"></canvas></div>
    <p class="n" id="pvehn" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="ipc" class="panel" id="pjub">
    <div class="phead"><h2 id="jubt">Jubilación mínima en términos reales</h2></div>
    <div class="gobs" id="jubcards"></div>
    <div class="chartbox" style="height:400px"><canvas id="c36" aria-label="Haber mínimo jubilatorio ajustado por inflación en los últimos 20 años"></canvas></div>
    <p class="n" id="njub" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="ipc" class="panel" id="psm">
    <div class="phead"><h2>Salario registrado ajustado por inflación por mandato (100 = mes previo a la asunción)</h2></div>
    <div class="gobs" id="smcards"></div>
    <div class="chartbox" style="height:380px"><canvas id="c29" aria-label="Salario registrado real desde el inicio de cada mandato presidencial"></canvas></div>
    <p class="n" id="nsm" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="ipc" class="panel" id="ppob">
    <div class="phead"><h2>Pobreza e indigencia: personas bajo cada línea (%), últimos 20 años</h2></div>
    <div class="gobs" id="pobcards" style="grid-template-columns:repeat(5,minmax(0,1fr))"></div>
    <div class="chartbox" style="height:340px"><canvas id="c16" aria-label="Porcentaje de personas bajo la línea de pobreza por semestre, según la EPH del INDEC"></canvas></div>
    <p class="n" id="npob" style="margin:8px 0 0"></p>
  </section>

  <section data-sec="ipc" class="panel" id="canasta">
    <div class="phead"><h2>Precios de alimentos: canasta en términos reales (base 100)</h2>
      <div class="seg" role="group" aria-label="Desde">
        <button type="button" data-cb="2023-12" aria-pressed="true">Desde dic-23</button>
        <button type="button" data-cb="12" aria-pressed="false">12 meses</button>
        <button type="button" data-cb="2016-12" aria-pressed="false">Desde 2016</button>
      </div></div>
    <div class="chartbox" style="height:340px"><canvas id="c15" aria-label="Evolución real de los precios de la canasta en índice base 100"></canvas></div>
    <div class="tablewrap"><table class="mkt" id="tcan"></table></div>
    <p class="n" id="ncan" style="margin:8px 0 0"></p>
  </section>

  <div id="avisos"></div>
  <footer>Fuente: API de Estadísticas Monetarias v4.0 del BCRA (variable 78, compras de divisas; 1, reservas; 4, dólar minorista promedio vendedor; 44 y 7, TAMAR y BADLAR de bancos privados en TNA). Riesgo país: índice EMBI de JP Morgan vía Ámbito y ArgentinaDatos. Bandas: variables 1187 y 1188 del BCRA. Alimentos: precios medios del IPC del INDEC en GBA, deflactados por IPC GBA (datos.gob.ar). Brechas: MEP y CCL implícitos en el AL30 (data912) y blue (DolarAPI, actualizado durante el día), contra el mayorista A3500 del mismo día o, en la rueda en curso, el último publicado (variable 5). Las tasas se publican con un día hábil de rezago. Los días marcados como provisorios salen del cierre informado por el BCRA o de tu carga manual, y se reemplazan por el dato oficial en la próxima ejecución. Las ruedas se comparan por orden dentro de cada mes, no por fecha.</footer>
</div>
<script>
const D = /*__DATOS__*/null;
// Diseño en PC: paneles de a dos columnas; los que tienen tablas, calculadoras o mucho detalle van a todo el ancho
(function(){
  const ANCHOS=["psemp","preal","pitc","pjub","psm","psec","pcom2","pvon","pmerc","prend","ptsem","psem","pbm","pene","prel","ppob","pbma","pfis","pbrres","psfs"], MEDIOS=["pk","rn"];
  document.querySelectorAll(".wrap>section.panel").forEach((p,i)=>{
    if(MEDIOS.includes(p.id)) return;  // tablas chicas que van de a dos, al lado de otro panel
    if(ANCHOS.includes(p.id)||p.querySelector("table,.calc,.duo")||i===0) p.classList.add("ancho");
  });
  // si un gráfico chico queda solo en su fila (por la pestaña elegida), ocupa todo el ancho en vez de dejar un hueco
  function acomodar(){
    // En TODO se respeta el orden: un gráfico chico que queda solo antes de uno ancho ocupa toda la fila.
    // En las demás pestañas los chicos se acomodan de a dos (la grilla rellena los huecos) y solo el último impar va a todo el ancho.
    const todo=!document.querySelector('#fk button[aria-pressed="true"]')||document.querySelector('#fk button[aria-pressed="true"]').dataset.tab==="todo";
    document.querySelector(".wrap").classList.toggle("tab",!todo);
    let racha=[];
    const cerrar=()=>{ if(racha.length%2===1) racha[racha.length-1].classList.add("solo"); racha=[]; };
    document.querySelectorAll(".wrap>section.panel").forEach(p=>{
      p.classList.remove("solo");
      if(p.offsetParent===null) return;          // oculto en esta pestaña
      if(p.classList.contains("ancho")){ if(todo) cerrar(); return; }
      racha.push(p);
    });
    cerrar();
  }
  window.acomodarPaneles=acomodar;
  // las notas de fuentes y metodología quedan plegadas para que los gráficos respiren
  document.querySelectorAll(".wrap>section.panel").forEach(p=>{
    p.querySelectorAll(":scope>p.n, :scope>p[id$='n']").forEach(n=>{
      if(n.closest("details")) return;
      const d=document.createElement("details"); d.className="nota";
      const sm=document.createElement("summary"); sm.textContent="Fuente y metodología"; d.appendChild(sm);
      n.parentNode.insertBefore(d,n); d.appendChild(n);
    });
  });
  document.addEventListener("click",e=>{ if(e.target.closest("#fk button")) setTimeout(acomodar,0); });
  window.addEventListener("hashchange",()=>setTimeout(acomodar,0));
  setTimeout(acomodar,0); window.addEventListener("load",acomodar);
  if(window.Chart){
    Chart.defaults.font.family='"IBM Plex Mono",Consolas,monospace';
    Chart.defaults.plugins.tooltip.backgroundColor="rgba(10,10,10,.95)";
    Chart.defaults.plugins.tooltip.borderColor="#ffb000"; Chart.defaults.plugins.tooltip.borderWidth=1;
    Chart.defaults.plugins.tooltip.padding=10; Chart.defaults.plugins.tooltip.titleColor="#ffb000";
    Chart.defaults.plugins.tooltip.cornerRadius=3;
    Chart.defaults.plugins.legend.labels.usePointStyle=true; Chart.defaults.plugins.legend.labels.pointStyleWidth=14;
    Chart.defaults.elements.point.hoverRadius=5; Chart.defaults.elements.line.borderCapStyle="round"; Chart.defaults.elements.line.borderJoinStyle="round";
    Chart.defaults.elements.bar.borderRadius=2;
    // Zoom por selección: arrastrar sobre cualquier gráfico marca un tramo y lo amplía (el eje Y se reajusta
    // a lo visible). Doble clic o el botón "↺ Ver todo" vuelve a la vista completa.
    const zoomVolver=ch=>{const z=ch.$zs; if(!z||!z.orig) return;
      const S=ch.config.options.scales; S.x.min=z.orig.x.min; S.x.max=z.orig.x.max;
      Object.entries(z.orig.y).forEach(([id,v])=>{S[id].min=v.min; S[id].max=v.max;});
      z.orig=null; z.btn?.remove(); z.btn=null; ch.update("none");};
    const zoomAplicar=(ch,pa,pb)=>{const x=ch.scales.x, z=ch.$zs; if(!x) return;
      let lo=x.getValueForPixel(pa), hi=x.getValueForPixel(pb);
      if(x.type==="category"){lo=Math.round(lo); hi=Math.round(hi); if(hi-lo<2) return;}
      const O=ch.config.options, S=O.scales||(O.scales={}); S.x=S.x||{};   // opciones originales (no el proxy resuelto)
      if(!z.orig) z.orig={x:{min:S.x.min,max:S.x.max},y:{}};
      S.x.min=lo; S.x.max=hi;
      Object.values(ch.scales).filter(sc=>sc.axis==="y"&&!sc.options.stacked).forEach(sc=>{
        const o=S[sc.id]||(S[sc.id]={});
        if(!(sc.id in z.orig.y)) z.orig.y[sc.id]={min:o.min,max:o.max};
        let mn=Infinity, mx=-Infinity, barra=false;
        ch.data.datasets.forEach((d,i)=>{ if(!ch.isDatasetVisible(i)||(d.yAxisID||"y")!==sc.id) return;
          const vals=d.data.map(v=>v&&typeof v==="object"?v.y:v).filter(v=>v!=null&&isFinite(v));
          if(new Set(vals).size<=2) return;            // líneas de referencia (promedio, mediana): no estiran la escala
          if((d.type||ch.config.type)==="bar") barra=true;
          d.data.forEach((v,j)=>{let xv=j, yv=v; if(v&&typeof v==="object"){if(typeof v.x==="number") xv=v.x; yv=v.y;}
            if(yv==null||!isFinite(yv)||xv<lo||xv>hi) return; mn=Math.min(mn,yv); mx=Math.max(mx,yv);});});
        if(!isFinite(mn)) return;
        if(barra){mn=Math.min(mn,0); mx=Math.max(mx,0);}
        if(sc.type==="logarithmic"){o.min=mn*0.9; o.max=mx*1.1; return;}
        const r=(mx-mn)||Math.abs(mx)*0.1||1, p10=Math.pow(10,Math.floor(Math.log10(r/5))),
          paso=[1,2,2.5,5,10].map(k=>k*p10).find(k=>r/k<=6)||10*p10;   // límites redondos para que el eje quede prolijo
        o.min=barra&&mn===0?0:Math.floor((mn-r*0.04)/paso)*paso; o.max=Math.ceil((mx+r*0.04)/paso)*paso;});
      ch.update("none");
      if(!z.btn){const box=ch.canvas.parentNode; if(getComputedStyle(box).position==="static") box.style.position="relative";
        const bt=document.createElement("button"); bt.type="button"; bt.className="zbtn"; bt.textContent="↺ Ver todo";
        bt.onclick=()=>zoomVolver(ch); box.appendChild(bt); z.btn=bt;}};
    Chart.register({id:"zoomSel",
      afterInit(ch){if(ch.config.options.indexAxis==="y") return;   // barras horizontales (rankings): sin zoom
        const cv=ch.canvas, z=ch.$zs={a:null,b:null,on:false}; cv.style.touchAction="pan-y";
        const px=e=>{const r=cv.getBoundingClientRect(), p=e.touches?(e.touches[0]||e.changedTouches[0]):e; return p.clientX-r.left;};
        const down=e=>{if(e.button>0||(e.touches&&e.touches.length>1)) return; const x=px(e), A=ch.chartArea; if(!A||x<A.left||x>A.right) return; z.a=z.b=x; z.on=true;};
        const move=e=>{if(!z.on||!ch.canvas) return; const A=ch.chartArea; z.b=Math.max(A.left,Math.min(A.right,px(e)));
          if(Math.abs(z.b-z.a)>6){ch.draw(); if(e.touches&&e.cancelable) e.preventDefault();}};
        const up=()=>{if(!z.on||!ch.canvas) return; z.on=false; const a=Math.min(z.a,z.b), b=Math.max(z.a,z.b); z.a=z.b=null; ch.draw(); if(b-a>14) zoomAplicar(ch,a,b);};
        const cancel=()=>{z.on=false; z.a=z.b=null; ch.draw();};
        const dbl=()=>zoomVolver(ch), L=[[cv,"mousedown",down],[window,"mousemove",move],[window,"mouseup",up],
          [cv,"touchstart",down,{passive:true}],[cv,"touchmove",move,{passive:false}],[cv,"touchend",up],[cv,"touchcancel",cancel],[cv,"dblclick",dbl]];
        L.forEach(([t,ev,f,o])=>t.addEventListener(ev,f,o));
        z.limpiar=()=>L.forEach(([t,ev,f])=>t.removeEventListener(ev,f));},   // al recrear el gráfico no quedan escuchas viejas
      afterDestroy(ch){ch.$zs?.limpiar?.(); ch.$zs?.btn?.remove();},
      afterDraw(ch){const z=ch.$zs; if(!z||z.a==null||Math.abs(z.b-z.a)<=6) return; const {ctx,chartArea:A}=ch;
        const x=Math.min(z.a,z.b), w=Math.abs(z.b-z.a); ctx.save(); ctx.fillStyle="rgba(255,176,0,.14)"; ctx.fillRect(x,A.top,w,A.bottom-A.top);
        ctx.strokeStyle="#ffb000"; ctx.setLineDash([4,3]); ctx.strokeRect(x+.5,A.top+.5,w-1,A.bottom-A.top-1); ctx.restore();}});
    Chart.defaults.scale.grid.color="rgba(255,255,255,.06)";
  }
})();
const MESES=["enero","febrero","marzo","abril","mayo","junio","julio","agosto","septiembre","octubre","noviembre","diciembre"];
const fmt=(v,d=0)=>v.toLocaleString("es-AR",{minimumFractionDigits:d,maximumFractionDigits:d});
const ym=f=>f.slice(0,7), dmy=f=>f.split("-").reverse().join("/");
const lab=k=>{const[y,m]=k.split("-");const s=MESES[+m-1];return s[0].toUpperCase()+s.slice(1)+" "+y;};
const shift=(k,n)=>{let[y,m]=k.split("-").map(Number);m+=n;while(m<1){m+=12;y--;}while(m>12){m-=12;y++;}return y+"-"+String(m).padStart(2,"0");};
const css=v=>getComputedStyle(document.documentElement).getPropertyValue(v).trim();
let mode="daily",c1,c2;

const keys=[...new Set(D.compras.map(x=>ym(x.fecha)))].sort().reverse().slice(0,12);
let sel=keys.includes(D.mesInicial)?D.mesInicial:keys[0];
const s=document.getElementById("mes");
s.innerHTML=keys.map(k=>`<option value="${k}"${k===sel?" selected":""}>${lab(k)}</option>`).join("");
s.onchange=e=>{sel=e.target.value;render();};
const ultimo=D.compras[D.compras.length-1].fecha;
document.getElementById("status").innerHTML=`Datos oficiales hasta el <b>${dmy(D.ultimoOficial)}</b>${ultimo!==D.ultimoOficial?`, con provisorios hasta el <b>${dmy(ultimo)}</b>`:""}. Generado el ${D.generado}.`;

function comprasCards(){
  const C=D.compras||[]; if(!C.length) return "";
  const u=C[C.length-1], a=C.length>1?C[C.length-2]:null, mes=u.fecha.slice(0,7);
  const delMes=C.filter(x=>x.fecha.startsWith(mes)), tot=delMes.reduce((t,x)=>t+x.valor,0);
  const M=["enero","febrero","marzo","abril","mayo","junio","julio","agosto","septiembre","octubre","noviembre","diciembre"][+mes.slice(5)-1];
  let pill="";
  if(a){const d=u.valor-a.valor; pill=Math.abs(d)<0.05?`<span class="pill">Igual que el ${dmy(a.fecha).slice(0,5)}</span>`:`<span class="pill ${d>0?"good":"bad"}">${d>0?"▲":"▼"} ${fmt(Math.abs(d),1)} M vs ${dmy(a.fecha).slice(0,5)}</span>`;}
  return `<div style="--a:var(--cur)"><div class="k">Compra BCRA del día (USD)</div><div class="v ${u.valor<0?"down":""}">${fmt(u.valor,1)} M</div><div class="d">Rueda ${delMes.length} · ${dmy(u.fecha).slice(0,5)}${u.prov?" (provisorio)":""}</div>${pill}</div>`+
    `<div style="--a:var(--cur)"><div class="k">Compras de ${M} (USD)</div><div class="v ${tot<0?"down":""}">${fmt(tot,1)} M</div><div class="d">${delMes.length} ruedas · prom. ${fmt(tot/delMes.length,1)} M</div></div>`;
}
function inflCards(){
  const F=D.inflacion||{}, M=F.mensual||[];
  if(!M.length) return "";
  const mesTxt=k=>{const[y,m]=k.split("-");return MESES[+m-1];};
  const u=M[M.length-1], a=M.length>1?M[M.length-2]:null, anio=u.mes.slice(0,4);
  const acum=F.acumulado&&F.acumulado.anio===anio?F.acumulado.valor:(M.filter(x=>x.mes.startsWith(anio)).reduce((f,x)=>f*(1+x.valor/100),1)-1)*100;
  const ia=(F.interanual||[]).slice(-1)[0];
  let pill="";
  if(a){const d=u.valor-a.valor; pill=Math.abs(d)<0.005?`<span class="pill">Igual que ${mesTxt(a.mes)}</span>`:`<span class="pill ${d<0?"good":"bad"}">${d>0?"▲":"▼"} ${fmt(Math.abs(d),1)} pp vs ${mesTxt(a.mes)}</span>`;}
  return `<div style="--a:var(--bad)"><div class="k">IPC ${mesTxt(u.mes)} (INDEC)</div><div class="v">${fmt(u.valor,1)} %</div><div class="d">${ia?"Interanual "+fmt(ia.valor,1)+" %":""}</div>${pill}</div>`+
    `<div style="--a:var(--bad)" id="infn"><div class="k">IPC últimos <select class="nm" id="nmeses" aria-label="Cantidad de meses">${Array.from({length:12},(_,i)=>`<option value="${i+1}"${i===11?" selected":""}>${i+1}</option>`).join("")}</select> meses</div><div class="v" id="infnv">–</div><div class="d" id="infnd"></div></div>`+
    `<div style="--a:var(--bad)"><div class="k">IPC acumulado ${anio}</div><div class="v">${fmt(acum,1)} %</div><div class="d">Enero a ${mesTxt(u.mes)}</div></div>`;
}
function inflUltimos(n){
  const F=D.inflacion||{}, M=F.mensual||[]; if(!M.length) return null;
  const idx=Object.fromEntries(F.indice||[]), meses=M.slice(-n), fin=meses[meses.length-1].mes;
  const prev=k=>{let[y,m]=k.split("-").map(Number);m--;if(!m){m=12;y--;}return y+"-"+String(m).padStart(2,"0");};
  const base=prev(meses[0].mes);
  let nivel=1, desde=base;
  if(idx[base]){const conIdx=meses.map(x=>x.mes).filter(k=>idx[k]); if(conIdx.length){desde=conIdx[conIdx.length-1]; nivel=idx[desde]/idx[base];}}
  for(const x of meses) if(x.mes>desde) nivel*=1+x.valor/100;
  const ia=(F.interanual||[]).find(x=>x.mes===fin);
  if(n===12&&ia) return {valor:ia.valor, desde:meses[0].mes, hasta:fin};  // dato oficial interanual
  return {valor:(nivel-1)*100, desde:meses[0].mes, hasta:fin};
}
function pintarUltimos(){
  const sel=document.getElementById("nmeses"); if(!sel) return;
  const r=inflUltimos(+sel.value); if(!r) return;
  const mes=k=>{const[y,m]=k.split("-");return MESES[+m-1].slice(0,3)+" "+y.slice(2);};
  document.getElementById("infnv").textContent=fmt(r.valor,1)+" %";
  document.getElementById("infnd").textContent=r.desde===r.hasta?mes(r.hasta):`${mes(r.desde)} a ${mes(r.hasta)}`;
}
(function indicadores(){
  const I=D.indicadores, out=[];
  const card=(tit,arr,f,unidad,dec,acc,bueno)=>{
    if(!arr||!arr.length) return `<div style="--a:var(${acc})"><div class="k">${tit}</div><div class="v">s/d</div></div>`;
    const u=arr[arr.length-1], a=arr.length>1?arr[arr.length-2]:null;
    let d="";
    if(a){const x=u.valor-a.valor;
      const c=x===0?"":((x>0)!==(bueno===false)?"good":"bad");  // verde = mejora: si subir es malo (riesgo país), se invierte
      d=x===0?`<span class="pill">Sin cambios vs ${dmy(a.fecha).slice(0,5)}</span>`
        :`<span class="pill ${c}">${x>0?"▲":"▼"} ${fmt(Math.abs(x),dec)} ${unidad} vs ${dmy(a.fecha).slice(0,5)}</span>`;}
    return `<div style="--a:var(${acc})"><div class="k">${tit}</div><div class="v">${f(u.valor)}</div><div class="d">Al ${dmy(u.fecha).slice(0,5)}${u.prov?" (provisorio)":""}</div>${d}</div>`;};
  document.getElementById("ind").innerHTML=comprasCards()+
    card("Reservas brutas (USD)",I.reservas,v=>`${fmt(v)} M`,"M",0,"--res",true)+
    card("Riesgo país",I.riesgo,v=>`${fmt(v)} pb`,"pb",0,"--risk",false)+
    card("Dólar minorista",I.minorista,v=>`$ ${fmt(v,2)}`,"$",2,"--fx",null)+
    card("TAMAR privados (TNA)",I.tamar,v=>`${fmt(v,2)} %`,"pp",2,"--tamar",null)+
    card("BADLAR privados (TNA)",I.badlar,v=>`${fmt(v,2)} %`,"pp",2,"--badlar",null)+inflCards();
})();
(function dolar(){
  const X=D.dolar||{}, el=document.getElementById("dol");
  const M=X.mayorista||[];
  const u=M[M.length-1], a=M.length>1?M[M.length-2]:null;
  const dm=a?u.valor-a.valor:0;
  const pill=a?`<span class="pill">${dm===0?"Sin cambios":(dm>0?"▲":"▼")+" $ "+fmt(Math.abs(dm),2)} vs ${dmy(a.fecha).slice(0,5)}</span>`:"";
  let banda="";
  if(X.piso&&X.techo){
    const hi=X.techo.valor, falta=hi-u.valor, pf=(hi/u.valor-1)*100;
    banda=`<div class="d" style="margin-top:8px">Banda del día: $ ${fmt(X.piso.valor,2)} a $ ${fmt(hi,2)}</div>
      <div class="d">Al techo le faltan <b style="color:var(--ink)">$ ${fmt(falta,2)} (${fmt(pf,1)} %)</b></div>`;
  }
  const br=(tit,arr,acc)=>{
    if(!arr||!arr.length) return `<div style="--a:var(${acc})"><div class="k">${tit}</div><div class="v">s/d</div></div>`;
    const h=arr[arr.length-1], y=arr.length>1?arr[arr.length-2]:null;
    let p="";
    if(y&&h.brecha!=null&&y.brecha!=null){const d=h.brecha-y.brecha;
      p=Math.abs(d)<0.005?`<span class="pill">Sin cambios vs ${dmy(y.fecha).slice(0,5)}</span>`
        :`<span class="pill ${d<0?"good":"bad"}">${d>0?"▲":"▼"} ${fmt(Math.abs(d),2)} pp vs ${dmy(y.fecha).slice(0,5)}</span>`;}
    return `<div style="--a:var(${acc})"><div class="k">${tit}</div><div class="v">${h.brecha!=null?fmt(h.brecha,1)+" %":"s/d"}</div><div class="d">$ ${fmt(h.precio,2)} al ${dmy(h.fecha).slice(0,5)}</div>${p}</div>`;};
  const B=X.brechas||{};
  let cm="";
  const CM=X.ccl_mep||[];
  if(CM.length){const h=CM[CM.length-1], y=CM.length>1?CM[CM.length-2]:null; let p="";
    if(y){const d=h.valor-y.valor; p=Math.abs(d)<0.005?`<span class="pill">Sin cambios vs ${dmy(y.fecha).slice(0,5)}</span>`
      :`<span class="pill ${d<0?"good":"bad"}">${d>0?"▲":"▼"} ${fmt(Math.abs(d),2)} pp vs ${dmy(y.fecha).slice(0,5)}</span>`;}
    cm=`<div style="--a:var(--badlar)"><div class="k">Brecha CCL / MEP</div><div class="v">${fmt(h.valor,2)} %</div><div class="d">CCL $ ${fmt(h.ccl,2)} · MEP $ ${fmt(h.mep,2)}</div>${p}</div>`;}
  el.innerHTML=br("Brecha MEP",B.mep,"--fx")+br("Brecha CCL",B.ccl,"--risk")+br("Brecha blue",B.blue,"--tamar")+cm;
})();
// Gráfico de bandas
let c3, bDias=90;
function bandas(){
  const H=(D.dolar||{}).hist; const box=document.getElementById("c3");
  if(!H||!H.techo||!H.techo.length){box.parentElement.innerHTML='<p class="n">Sin datos de bandas.</p>';return;}
  const fechas=[...new Set([...H.techo.map(x=>x.fecha),...H.mayorista.map(x=>x.fecha)])].sort();
  let desde=fechas[0];
  if(bDias){const d=new Date(H.mayorista[H.mayorista.length-1].fecha);d.setDate(d.getDate()-bDias);desde=d.toISOString().slice(0,10);}
  const L=fechas.filter(f=>f>=desde), mp=a=>Object.fromEntries(a.map(x=>[x.fecha,x.valor]));
  const T=mp(H.techo),P=mp(H.piso),M=mp(H.mayorista);
  const m=css("--muted"),g=css("--line"),font={family:"IBM Plex Mono",size:11};
  c3?.destroy();
  c3=new Chart(box,{type:"line",data:{labels:L.map(f=>dmy(f).slice(0,5)+(bDias&&bDias<=90?"":"/"+f.slice(2,4))),datasets:[
    {label:"Techo",data:L.map(f=>T[f]??null),borderColor:css("--bad"),borderWidth:2,borderDash:[6,4],pointRadius:0,spanGaps:true,fill:false},
    {label:"Piso",data:L.map(f=>P[f]??null),borderColor:css("--good"),backgroundColor:css("--good")+"18",borderWidth:2,borderDash:[6,4],pointRadius:0,spanGaps:true,fill:"-1"},
    {label:"Mayorista",data:L.map(f=>M[f]??null),borderColor:css("--ink"),borderWidth:3,pointRadius:0,spanGaps:false,tension:.15}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},tooltip:{callbacks:{label:it=>it.raw==null?null:`${it.dataset.label}: $ ${fmt(it.raw,2)}`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:8,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>"$ "+fmt(v)}}}}});
}
document.querySelectorAll("[data-b]").forEach(b=>b.onclick=()=>{bDias=+b.dataset.b;document.querySelectorAll("[data-b]").forEach(x=>x.setAttribute("aria-pressed",x===b));bandas();});
bandas();

// Alimentos
let c4, prod=null, vista="real";
function alimentos(){
  if(!document.getElementById("alim")) return;  // panel retirado: los datos los usa la canasta
  const A=D.alimentos, panel=document.getElementById("alim");
  if(!A||!A.productos||!Object.keys(A.productos).length){panel.style.display="none";return;}
  const keys=Object.keys(A.productos); if(!prod) prod=keys[0];
  document.getElementById("chips").innerHTML=keys.map(k=>`<button type="button" data-p="${k}" aria-pressed="${k===prod}">${A.productos[k].nombre}</button>`).join("");
  document.querySelectorAll("[data-p]").forEach(b=>b.onclick=()=>{prod=b.dataset.p;alimentos();});
  const S=A.productos[prod].serie, v=S.map(x=>x[vista]), u=S[S.length-1];
  const mes=f=>{const[y,m]=f.split("-");return MESES[+m-1].slice(0,3)+" "+y;};
  const hace=S.find(x=>x.fecha===shift(u.fecha.slice(0,7),-12)+"-01");
  const mx=S.reduce((a,b)=>b.real>a.real?b:a), mn=S.reduce((a,b)=>b.real<a.real?b:a);
  const prom=S.reduce((s,x)=>s+x.real,0)/S.length;
  const pc=(a,b)=>{const p=(a/b-1)*100;return `<b class="${p>=0?"up":"down"}">${p>0?"+":""}${fmt(p,1)} %</b>`;};
  document.getElementById("fstats").innerHTML=
    `<div><div class="k">Precio ${mes(u.fecha)}</div><div class="v">$ ${fmt(u.nominal,0)}</div></div>`+
    `<div><div class="k">Contra hace un año (real)</div><div class="v">${hace?pc(u.real,hace.real):"s/d"}</div></div>`+
    `<div><div class="k">Contra el promedio histórico</div><div class="v">${pc(u.real,prom)}</div></div>`+
    `<div><div class="k">Máximo real</div><div class="v">$ ${fmt(mx.real,0)}</div><div class="n">${mes(mx.fecha)}</div></div>`+
    `<div><div class="k">Mínimo real</div><div class="v">$ ${fmt(mn.real,0)}</div><div class="n">${mes(mn.fecha)}</div></div>`;
  const m=css("--muted"),g=css("--line"),font={family:"IBM Plex Mono",size:11};
  c4?.destroy();
  c4=new Chart(document.getElementById("c4"),{type:"line",data:{labels:S.map(x=>mes(x.fecha)),
    datasets:[{label:A.productos[prod].nombre,data:v,borderColor:css("--cur"),backgroundColor:css("--cur")+"22",fill:true,borderWidth:2.5,pointRadius:0,tension:.2}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{display:false},tooltip:{callbacks:{label:it=>`$ ${fmt(it.raw,0)}${vista==="real"?" de "+mes(A.base):""}`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:10,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>"$ "+fmt(v)}}}}});
  document.getElementById("t4").textContent=vista==="real"?"Precios de alimentos ajustados por inflación":"Precios de alimentos (nominales)";
  document.getElementById("fnote").textContent=`Precio promedio en GBA según INDEC. ${vista==="real"?`Ajustado por IPC GBA, en pesos de ${mes(A.base)}.`:"Valores corrientes, sin ajustar."} Verde: más barato en términos reales; rojo: más caro.`;
}
document.querySelectorAll("[data-v]").forEach(b=>b.onclick=()=>{vista=b.dataset.v;document.querySelectorAll("[data-v]").forEach(x=>x.setAttribute("aria-pressed",x===b));alimentos();});
alimentos();

// Canasta en índice base 100 (precios reales)
const CAN_COL=["#ffb000","#00d26a","#3a8ee6","#ff3b3b","#b388ff","#5fd3e6","#ff66c4"];
let c15, canDesde="2023-12";
function canasta(){
  const A=D.alimentos, panel=document.getElementById("canasta");
  if(!A||!A.productos){panel.style.display="none";return;}
  const keys=Object.keys(A.productos), m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const meses=[...new Set(keys.flatMap(k=>A.productos[k].serie.map(x=>x.fecha.slice(0,7))))].sort();
  let base=canDesde;
  if(/^\d+$/.test(canDesde)){base=meses[Math.max(0,meses.length-1-+canDesde)];}
  if(!meses.includes(base)) base=meses.find(x=>x>=base)||meses[0];
  const L=meses.filter(x=>x>=base);
  const series=keys.map(k=>{const mp=Object.fromEntries(A.productos[k].serie.map(x=>[x.fecha.slice(0,7),x.real])); const b=mp[base];
    return {k,nombre:A.productos[k].nombre,data:L.map(x=>b&&mp[x]!=null?mp[x]/b*100:null)};}).filter(sr=>sr.data[0]!=null);
  const prom=L.map((_,i)=>{const v=series.map(sr=>sr.data[i]).filter(x=>x!=null);return v.length?v.reduce((a,b)=>a+b,0)/v.length:null;});
  c15?.destroy();
  c15=new Chart(document.getElementById("c15"),{type:"line",data:{labels:L.map(mesCorto),datasets:[
      ...series.map((sr,i)=>({label:sr.nombre,data:sr.data,borderColor:CAN_COL[i%CAN_COL.length],borderWidth:1.6,pointRadius:0,tension:.2})),
      {label:"Promedio canasta",data:prom,borderColor:"#ffffff",borderWidth:3,borderDash:[6,4],pointRadius:0,tension:.2},
      {label:"Base 100",data:L.map(()=>100),borderColor:"#555",borderWidth:1,pointRadius:0}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font,filter:it=>it.text!=="Base 100"}},tooltip:{callbacks:{label:it=>it.raw==null||it.dataset.label==="Base 100"?null:`${it.dataset.label}: ${fmt(it.raw,1)}`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:12,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font}}}}});
  const filas=series.map(sr=>{const S=A.productos[sr.k].serie, u=S[S.length-1]; return {n:sr.nombre,v:sr.data[sr.data.length-1],p:u.nominal,f:u.fecha};}).sort((a,b)=>b.v-a.v);
  const pc=v=>{const x=v-100;return `<td class="pc ${x>0?"up":x<0?"down":""}">${x>0?"+":""}${fmt(x,1)} %</td>`;};
  document.getElementById("tcan").innerHTML=`<thead><tr><th>Producto</th><th>Precio ${filas.length?mesCorto(filas[0].f.slice(0,7)):""}</th><th>Índice</th><th>Variación real</th></tr></thead><tbody>`+
    filas.map(f=>`<tr><td class="t">${f.n}</td><td>$ ${fmt(f.p,0)}</td><td>${fmt(f.v,1)}</td>${pc(f.v)}</tr>`).join("")+
    `<tr style="font-weight:700"><td class="t" style="color:#fff">PROMEDIO CANASTA</td><td></td><td>${fmt(prom[prom.length-1],1)}</td>${pc(prom[prom.length-1])}</tr></tbody>`;
  document.getElementById("ncan").textContent=`Precio de cada producto ajustado por inflación, igual a 100 en ${mesCorto(base)}. Arriba de 100: se encareció más que la inflación; abajo: se abarató en términos reales. Último dato: ${mesCorto(L[L.length-1])}. Fuente: INDEC, precios promedio en GBA.`;
}
document.querySelectorAll("[data-cb]").forEach(b=>b.onclick=()=>{canDesde=b.dataset.cb;document.querySelectorAll("[data-cb]").forEach(x=>x.setAttribute("aria-pressed",x===b));canasta();});
setTimeout(canasta,0);  // espera a que se definan las utilidades de fechas

pintarUltimos();
document.getElementById("nmeses")?.addEventListener("change",pintarUltimos);

// Brecha CCL/MEP
let c5, cmDias=365;
function cclmep(){
  const S=(D.dolar||{}).ccl_mep||[], box=document.getElementById("c5");
  if(!S.length){box.closest(".panel").style.display="none";return;}
  let desde=S[0].fecha;
  if(cmDias){const d=new Date(S[S.length-1].fecha);d.setDate(d.getDate()-cmDias);desde=d.toISOString().slice(0,10);}
  const P=S.filter(x=>x.fecha>=desde), prom=P.reduce((a,x)=>a+x.valor,0)/P.length;
  const m=css("--muted"),g=css("--line"),font={family:"IBM Plex Mono",size:11};
  c5?.destroy();
  c5=new Chart(box,{type:"line",data:{labels:P.map(x=>dmy(x.fecha).slice(0,5)+"/"+x.fecha.slice(2,4)),datasets:[
    {label:"Brecha CCL/MEP",data:P.map(x=>x.valor),borderColor:css("--cur"),backgroundColor:css("--cur")+"1f",fill:true,borderWidth:2,pointRadius:0,tension:.15},
    {label:"Promedio del período",data:P.map(()=>prom),borderColor:css("--muted"),borderDash:[5,4],borderWidth:1.5,pointRadius:0}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},tooltip:{callbacks:{label:it=>`${it.dataset.label}: ${fmt(it.raw,2)} %`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:9,maxRotation:0}},y:{beginAtZero:true,grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v)+" %"}}}}});
  const u=S[S.length-1], mx=P.reduce((a,b)=>b.valor>a.valor?b:a), mn=P.reduce((a,b)=>b.valor<a.valor?b:a);
  document.getElementById("ncm").textContent=`Hoy ${fmt(u.valor,2)} %, promedio del período ${fmt(prom,2)} %, máximo ${fmt(mx.valor,2)} % (${dmy(mx.fecha)}), mínimo ${fmt(mn.valor,2)} % (${dmy(mn.fecha)}). MEP y CCL implícitos en el AL30 al cierre de cada rueda (data912).`;
}
document.querySelectorAll("[data-cm]").forEach(b=>b.onclick=()=>{cmDias=+b.dataset.cm;document.querySelectorAll("[data-cm]").forEach(x=>x.setAttribute("aria-pressed",x===b));cclmep();});
cclmep();

// Compras por mes (12 meses)
let c6;
function meses12(){
  const tot={}, n={}, prov={};
  for(const x of D.compras){const k=ym(x.fecha); tot[k]=(tot[k]||0)+x.valor; n[k]=(n[k]||0)+1; if(x.prov) prov[k]=true;}
  const ks=Object.keys(tot).sort().slice(-12), ult=ks[ks.length-1];
  const vals=ks.map(k=>Math.round(tot[k]*10)/10);
  let acc=0; const cum=vals.map(v=>Math.round((acc+=v)*10)/10);
  const mes=k=>{const[y,m]=k.split("-");return MESES[+m-1].slice(0,3)+" "+y.slice(2);};
  const m=css("--muted"),g=css("--line"),font={family:"IBM Plex Mono",size:11};
  c6?.destroy();
  c6=new Chart(document.getElementById("c6"),{data:{labels:ks.map(k=>mes(k)+(k===ult?"*":"")),datasets:[
    {type:"bar",label:"Compras del mes",data:vals,yAxisID:"y",order:1,borderRadius:4,
      backgroundColor:vals.map((v,i)=>v<0?css("--bad"):(ks[i]===ult?css("--prev"):css("--cur")))},
    {type:"line",label:"Acumulado 12 meses",data:cum,yAxisID:"y2",order:0,borderColor:css("--ink"),backgroundColor:css("--ink"),borderWidth:2.5,borderDash:[6,4],pointRadius:3,tension:.25}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},tooltip:{callbacks:{
        title:it=>{const k=ks[it[0].dataIndex];return lab(k)+(k===ult?" (mes en curso)":"");},
        label:it=>it.datasetIndex===0?`Compras: USD ${fmt(it.raw,1)} M en ${n[ks[it.dataIndex]]} ruedas${prov[ks[it.dataIndex]]?" (incluye provisorios)":""}`:`Acumulado: USD ${fmt(it.raw,0)} M`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font}},
        y:{grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v)+" M"},title:{display:true,text:"Por mes",color:m,font}},
        y2:{position:"right",grid:{display:false},ticks:{color:m,font,callback:v=>fmt(v)+" M"},title:{display:true,text:"Acumulado",color:m,font}}}}});
  const total=cum[cum.length-1], best=ks[vals.indexOf(Math.max(...vals))];
  document.getElementById("m12tot").innerHTML=`Total: <b style="color:var(--ink)">USD ${fmt(total,0)} M</b>`;
  document.getElementById("m12n").textContent=`Mejor mes: ${lab(best)} con USD ${fmt(Math.max(...vals),1)} M. * Mes en curso, todavía incompleto. Fuente: BCRA, variable 78.`;
}
meses12();

// Inflación INDEC
let c8;
function inflacion(){
  const F=D.inflacion||{}, M=(F.mensual||[]).slice(-24), IA=Object.fromEntries((F.interanual||[]).map(x=>[x.mes,x.valor]));
  const m=css("--muted"),g=css("--line"),font={family:"IBM Plex Mono",size:11};
  const mes=k=>{const[y,mm]=k.split("-");return MESES[+mm-1].slice(0,3)+" "+y.slice(2);};
  if(M.length){
    const vals=M.map(x=>x.valor), ult=M.length-1;
    c8?.destroy();
    c8=new Chart(document.getElementById("c8"),{data:{labels:M.map(x=>mes(x.mes)),datasets:[
      {type:"bar",label:"Mensual",data:vals,yAxisID:"y",order:1,borderRadius:4,backgroundColor:vals.map((v,i)=>i===ult?css("--bad"):css("--cur"))},
      {type:"line",label:"Interanual",data:M.map(x=>IA[x.mes]??null),yAxisID:"y2",order:0,borderColor:css("--ink"),backgroundColor:css("--ink"),borderDash:[6,4],borderWidth:2,pointRadius:2,tension:.25}]},
      options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
        plugins:{legend:{labels:{color:m,boxWidth:12,font}},tooltip:{callbacks:{label:it=>`${it.dataset.label}: ${fmt(it.raw,1)} %`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxRotation:0,autoSkip:true}},
          y:{beginAtZero:true,grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v,1)+" %"},title:{display:true,text:"Mensual",color:m,font}},
          y2:{position:"right",beginAtZero:true,grid:{display:false},ticks:{color:m,font,callback:v=>fmt(v)+" %"},title:{display:true,text:"Interanual",color:m,font}}}}});
    document.getElementById("infsub").textContent="Últimos 24 meses · fuente: INDEC vía BCRA";
  } else document.getElementById("pinf").style.display="none";

}
inflacion();

// Históricos: dólar real (ITCRM) y Merval real
const PRESIDENTES=[["2002-01","DUHALDE"],["2003-05","N. KIRCHNER"],["2007-12","C. FERNÁNDEZ"],["2015-12","MACRI"],["2019-12","A. FERNÁNDEZ"],["2023-12","MILEI"]];
const lineasVert={id:"lineasVert",afterDatasetsDraw(ch,_,o){const L=o&&o.marcas; if(!L) return; const {ctx,chartArea:a,scales:{x}}=ch;
  ctx.save(); ctx.font='10px "IBM Plex Mono",monospace'; ctx.textAlign="left";
  L.forEach(([idx,txt])=>{ if(idx<0) return; const px=x.getPixelForValue(idx); if(px<a.left-1||px>a.right+1) return; ctx.strokeStyle="#b36b00"; ctx.lineWidth=1; ctx.beginPath(); ctx.moveTo(px,a.top); ctx.lineTo(px,a.bottom); ctx.stroke();
    ctx.fillStyle="#ffb000"; ctx.fillText(txt,px+3,a.top+10); }); ctx.restore();}};
const mesCorto=k=>{const[y,m]=k.split("-");return MESES[+m-1].slice(0,3)+"-"+y.slice(2);};
let c11,c12;
function historicos(){
  const H=D.historicos||{}, m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const T=H.tcr;
  if(T&&T.serie.length){
    const S=T.serie, L=S.map(x=>x[0]), of=S.map(x=>x[1]), cc=S.map(x=>x[2]);
    const prom=a=>{const v=a.filter(x=>x!=null);return v.reduce((s,x)=>s+x,0)/v.length;};
    const min17=Math.min(...S.filter(x=>x[0].startsWith("2017")).map(x=>x[1]));
    const pba=S.filter(x=>x[0]>="2025-09"&&x[0]<="2025-10"&&x[2]!=null).map(x=>x[2]); const maxPBA=pba.length?Math.max(...pba):null;
    const pO=prom(of), pC=prom(cc), cte=v=>L.map(()=>v);
    const ref=(lbl,v,col)=>({label:lbl,data:cte(v),borderColor:col,borderDash:[5,4],borderWidth:1.3,pointRadius:0});
    c11?.destroy();
    c11=new Chart(document.getElementById("c11"),{type:"line",data:{labels:L.map(mesCorto),datasets:[
      {label:"Dólar CCL",data:cc,borderColor:"#00d26a",borderWidth:1.8,pointRadius:0,spanGaps:false,tension:.15,order:2},
      {label:"Dólar oficial",data:of,borderColor:"#ffb000",borderWidth:1.8,pointRadius:0,tension:.15,order:1},
      ref("Mín. 2017",min17,"#ff3b3b"), ref("Prom. oficial",pO,"#3a8ee6"), ref("Prom. CCL",pC,"#ff9a3c"),
      ...(maxPBA?[ref("Máx. tras elección PBA",maxPBA,"#b388ff")]:[])]},
      options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
        plugins:{lineasVert:{marcas:PRESIDENTES.map(([k,n])=>[L.indexOf(k),n])},legend:{labels:{color:m,boxWidth:12,font}},
          tooltip:{callbacks:{label:it=>it.raw==null?null:`${it.dataset.label}: $ ${fmt(it.raw,0)}`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:14,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>"$ "+fmt(v)}}}},plugins:[lineasVert]});
    const u=S[S.length-1];
    document.getElementById("tcrt").textContent=`Dólar oficial y CCL ajustados por ITCRM (${T.base.length>7?"en pesos de hoy, "+dmy(T.base):"base "+mesCorto(T.base)})`;
    document.getElementById("ntcr").textContent=`Cuánto valdría hoy cada dólar del pasado si se mantuviera el mismo tipo de cambio real multilateral. Último: oficial $ ${fmt(u[1],0)}, CCL $ ${u[2]?fmt(u[2],0):"s/d"}. Promedio desde 2001: oficial $ ${fmt(pO,0)}, CCL $ ${fmt(pC,0)}. Mínimo de 2017: $ ${fmt(min17,0)}. El CCL coincide con el oficial antes del cepo de nov-2011; entre nov-2011 y dic-2012 no hay datos. Fuentes: BCRA (ITCRM, A3500), ArgentinaDatos (CCL).`;
  } else document.getElementById("ptcr").style.display="none";
  const M=H.merval;
  if(M&&M.serie.length){
    const S=M.serie, L=S.map(x=>x[0]), v=S.map(x=>x[1]), med=v.reduce((a,b)=>a+b,0)/v.length;
    c12?.destroy();
    c12=new Chart(document.getElementById("c12"),{type:"line",data:{labels:L.map(mesCorto),datasets:[
      {label:"Merval real",data:v,borderColor:"#3a8ee6",backgroundColor:"#3a8ee622",fill:true,borderWidth:1.8,pointRadius:0,tension:.15},
      {label:"Media",data:L.map(()=>med),borderColor:"#00d26a",borderDash:[5,4],borderWidth:1.3,pointRadius:0}]},
      options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
        plugins:{lineasVert:{marcas:PRESIDENTES.map(([k,n])=>[L.indexOf(k),n])},legend:{labels:{color:m,boxWidth:12,font}},tooltip:{callbacks:{label:it=>`${it.dataset.label}: ${fmt(it.raw,0)}`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:14,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font,callback:x=>fmt(x/1e6,1)+" M"}}}},plugins:[lineasVert]});
    const u=v[v.length-1], mx=Math.max(...v), mxk=L[v.indexOf(mx)];
    document.getElementById("mervt").textContent=`Merval ajustado por inflación desde diciembre 2001 (en puntos de ${mesCorto(M.base)})`;
    document.getElementById("nmerv").textContent=`Hoy ${fmt(u,0)} puntos reales, ${fmt((u/med-1)*100,0)} % ${u>=med?"arriba":"abajo"} de la media (${fmt(med,0)}) y ${fmt((u/mx-1)*100,0)} % contra el máximo de ${mesCorto(mxk)}. Inflación: INDEC hasta 2006 y desde 2017; IPC de San Luis entre 2007 y 2016, cuando el INDEC estuvo intervenido. El 16/10/2026 el S&P Merval fue reemplazado por el MSCI Merval (base 100.000); desde entonces se empalma multiplicando por 28,43 para mantener la serie. Fuentes: Ámbito y Rava (Merval), INDEC, datos.gob.ar.`;
  } else document.getElementById("pmerv").style.display="none";
}
historicos();

// MEP real contra Brasil
let c17;
function mepBrasil(){
  const M=(D.historicos||{}).mep_brasil, panel=document.getElementById("pmepbr");
  if(!M||!M.serie.length){panel.style.display="none";return;}
  const S=M.serie, L=S.map(x=>x[0]), V=S.map(x=>x[1]), m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const ok=S.filter(x=>x[1]!=null), mx=ok.reduce((a,b)=>b[1]>a[1]?b:a), mn=ok.reduce((a,b)=>b[1]<a[1]?b:a), u=ok[ok.length-1], prom=ok.reduce((a,x)=>a+x[1],0)/ok.length;
  c17?.destroy();
  c17=new Chart(document.getElementById("c17"),{type:"line",data:{labels:L.map(mesCorto),datasets:[
    {label:"MEP real (Brasil)",data:V,borderColor:"#3a8ee6",borderWidth:2,pointRadius:0,spanGaps:false,tension:.1},
    {label:"Promedio",data:L.map(()=>prom),borderColor:"#ffb000",borderDash:[5,4],borderWidth:1.3,pointRadius:0}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},lineasVert:{marcas:PRESIDENTES.map(([k,n])=>[L.indexOf(k),n])},
        tooltip:{callbacks:{label:it=>it.raw==null?null:`${it.dataset.label}: $ ${fmt(it.raw,0)}`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:14,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>"$ "+fmt(v)}}}},plugins:[lineasVert]});
  document.getElementById("mepbrt").textContent=`Dólar MEP real ajustado por tipo de cambio real con Brasil (en pesos de ${mesCorto(M.base)})`;
  document.getElementById("nmepbr").textContent=`Cuánto valdría hoy el MEP de cada mes si se mantuviera el tipo de cambio real con Brasil. Último: $ ${fmt(u[1],0)} (${mesCorto(u[0])}), ${fmt((u[1]/prom-1)*100,0)} % contra el promedio ($ ${fmt(prom,0)}). Máximo: $ ${fmt(mx[1],0)} (${mesCorto(mx[0])}); mínimo: $ ${fmt(mn[1],0)} (${mesCorto(mn[0])}). Antes de 2018 se usa el CCL (casi igual al MEP) y antes del cepo de 2011, el oficial; nov-2011 a dic-2012 sin datos. Fuentes: BCRA (ITCRB Brasil, A3500), ArgentinaDatos.`;
}

// Salarios
let c18, salVista="mm";
function salarios(){
  const W=(D.historicos||{}).salarios, panel=document.getElementById("psal");
  if(!W){panel.style.display="none";return;}
  const N=W.nominal, I=W.ipc, m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const SEC=[["total","Total","#ffffff"],["registrado","Registrado","#3a8ee6"],["privado","Privado registrado","#00d26a"],["publico","Público","#b388ff"],["noreg","Privado no registrado","#ffb000"]];
  const ks=Object.keys(N.total).sort(), u=ks[ks.length-1], an=u.slice(0,4);
  const pct=(a,b)=>a!=null&&b?(a/b-1)*100:null, ant=k=>{let[y,mm]=k.split("-").map(Number);mm--;if(!mm){mm=12;y--;}return y+"-"+String(mm).padStart(2,"0");};
  const ia=k=>`${+k.slice(0,4)-1}${k.slice(4)}`;
  document.getElementById("salcards").innerHTML=SEC.map(([k,n,c])=>{const S=N[k]; const uk=Object.keys(S).sort().pop();
    const vm=pct(S[uk],S[ant(uk)]), vi=pct(S[uk],S[ia(uk)]), va=pct(S[uk],S[`${+uk.slice(0,4)-1}-12`]);
    const real=I[uk]&&I[ia(uk)]?((S[uk]/I[uk])/(S[ia(uk)]/I[ia(uk)])-1)*100:null;
    return `<div style="--c:${c}"><div class="nm">${n.toUpperCase()}</div><div class="fe">${mesCorto(uk)}</div><div class="pc">${vm!=null?fmt(vm,1)+" %":"s/d"}</div>
      <div class="ab">v.ia. ${fmt(vi,1)} % · v.a. ${fmt(va,1)} %</div><div class="rg">Real i.a.: <b style="color:${real>=0?"var(--good)":"var(--bad)"}">${real>0?"+":""}${fmt(real,1)} %</b></div></div>`;}).join("");
  c18?.destroy();
  if(salVista==="mm"){
    const L=ks.slice(-13);
    const priv=L.map(x=>pct(N.privado[x],N.privado[ant(x)])), tot=L.map(x=>pct(N.total[x],N.total[ant(x)]));
    const Lx=[...L]; const ultI=Object.keys(I).sort().pop();
    while(Lx[Lx.length-1]<ultI){let[y,mm]=Lx[Lx.length-1].split("-").map(Number);mm++;if(mm>12){mm=1;y++;}Lx.push(y+"-"+String(mm).padStart(2,"0"));}
    const ipcm=Lx.map(x=>pct(I[x],I[ant(x)]));
    const lab=[]; const n=Lx.length;
    const marca=(di,arr,col)=>{const vals=arr.map((v,i)=>[v,i]).filter(x=>x[0]!=null); if(!vals.length) return;
      const mx=vals.reduce((a,b)=>b[0]>a[0]?b:a); const last=vals.slice(-3); [mx,...last].forEach(([v,i],k)=>{ if(!lab.some(l=>l[0]===di&&l[1]===i)) lab.push([di,i,fmt(v,1)+"%",col,di===0]); });};
    marca(0,priv,"#5fd3e6"); marca(1,ipcm,"#ffffff");
    c18=new Chart(document.getElementById("c18"),{type:"line",data:{labels:Lx.map(mesCorto),datasets:[
      {label:"Salario: privado registrado",data:Lx.map((x,i)=>priv[i]??null),borderColor:"#5fd3e6",backgroundColor:"#5fd3e6",borderWidth:3,pointRadius:4,tension:0},
      {label:"Inflación (IPC)",data:ipcm,borderColor:"#ffffff",backgroundColor:"#ffffff",borderWidth:3,pointRadius:4,tension:0},
      {label:"Salario: total",data:Lx.map((x,i)=>tot[i]??null),borderColor:"#777",borderDash:[4,3],borderWidth:1.5,pointRadius:0,tension:0}]},
      options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
        plugins:{legend:{labels:{color:m,boxWidth:12,font}},etiquetas:{lista:lab},tooltip:{callbacks:{label:it=>it.raw==null?null:`${it.dataset.label}: ${fmt(it.raw,1)} %`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v,1)+" %"}}}},plugins:[etiquetas]});
    document.getElementById("salt").textContent="Salario e inflación (variación mensual)";
  } else {
    const base="2023-11", L=ks.filter(x=>x>=base&&I[x]);
    const ds=SEC.filter(([k])=>N[k][base]&&k!=="noreg").map(([k,n,c])=>({label:n,data:L.map(x=>N[k][x]&&I[x]?(N[k][x]/I[x])/(N[k][base]/I[base])*100:null),borderColor:c,borderWidth:k==="total"?3:1.8,pointRadius:0,tension:.2}));
    c18=new Chart(document.getElementById("c18"),{type:"line",data:{labels:L.map(mesCorto),datasets:[...ds,{label:"Base 100",data:L.map(()=>100),borderColor:"#555",borderWidth:1,pointRadius:0}]},
      options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
        plugins:{legend:{labels:{color:m,boxWidth:12,font,filter:it=>it.text!=="Base 100"}},tooltip:{callbacks:{label:it=>it.raw==null||it.dataset.label==="Base 100"?null:`${it.dataset.label}: ${fmt(it.raw,1)}`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:12,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font}}}}});
    document.getElementById("salt").textContent="Salario real (deflactado por IPC), noviembre 2023 = 100";
  }
  document.getElementById("nsal").textContent=`v.m.: variación mensual; v.ia.: interanual; v.a.: acumulada en el año; real i.a.: variación interanual descontada la inflación. El INDEC publica el índice con unos dos meses de rezago, y el dato del sector no registrado tiene cinco meses de rezago adicional (por eso no se incluye en el gráfico de salario real y su variación real está sobrestimada). Fuente: INDEC vía datos.gob.ar.`;
}
document.querySelectorAll("[data-sal]").forEach(b=>b.onclick=()=>{salVista=b.dataset.sal;document.querySelectorAll("[data-sal]").forEach(x=>x.setAttribute("aria-pressed",x===b));salarios();});

// Ajuste de precios relativos
let c32;
const etiquetasRel={id:"etiquetasRel",afterDatasetsDraw(ch,_,o){const L=o&&o.lista; if(!L) return; const {ctx}=ch; ctx.save(); ctx.font='11px "IBM Plex Mono",monospace'; ctx.textBaseline="middle"; ctx.fillStyle="#ddd";
  L.forEach((txt,i)=>{const pt=ch.getDatasetMeta(0).data[i]; if(!pt) return; const neg=ch.data.datasets[0].data[i]<0; ctx.textAlign=neg?"right":"left"; ctx.fillText(txt,pt.x+(neg?-6:6),pt.y);}); ctx.restore();}};
function relativos(){
  const R=(D.historicos||{}).relativos, panel=document.getElementById("prel");
  if(!R||!R.rubros||!R.rubros.length){panel.style.display="none";return;}
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const L=R.rubros.map(x=>x.rubro), V=R.rubros.map(x=>x.pesos), mx=Math.max(...V.map(Math.abs));
  const txt=R.rubros.map(x=>`${x.pesos>0?"+":"−"}$ ${fmt(Math.abs(x.pesos),0)} (${x.real>0?"+":""}${fmt(x.real,0)} % real)`);
  document.getElementById("relbox").style.height=Math.max(380,L.length*28+60)+"px";
  c32?.destroy();
  c32=new Chart(document.getElementById("c32"),{type:"bar",data:{labels:L,datasets:[{data:V,backgroundColor:V.map(v=>v>0?"#ff3b3b":"#00d26a"),barPercentage:.75}]},
    options:{indexAxis:"y",responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},etiquetasRel:{lista:txt},
      tooltip:{callbacks:{label:it=>txt[it.dataIndex]}}},
      scales:{x:{min:-Math.ceil(mx*1.6/25000)*25000,max:Math.ceil(mx*1.6/25000)*25000,grid:{color:g},ticks:{color:m,font,callback:v=>(v>0?"+":"")+"$ "+fmt(v,0)}},y:{grid:{display:false},ticks:{color:"#ddd",font,autoSkip:false}}}},plugins:[etiquetasRel]});
  document.getElementById("relt").textContent=`Ajuste de precios relativos: cambio en el gasto mensual desde ${mesCorto(R.base)} (precios de ${mesCorto(R.mes)})`;
  document.getElementById("nrel").textContent=`Cuánto más (rojo) o menos (verde) paga por mes un hogar del GBA que gasta $ ${fmt(R.gasto,0)} y consume lo mismo que en ${mesCorto(R.base)}, porque el precio de cada rubro subió más o menos que la inflación general. Se calcula con el peso del rubro en la canasta del IPC del GBA, actualizado al mes base, y su variación de precio real. El mes base y el gasto del hogar se cambian en config.json. Fuente: INDEC, IPC por aperturas y ponderaciones.`;
}
setTimeout(relativos,0);

// Jubilación mínima real
let c36;
function jubilacion(){
  const J=(D.historicos||{}).jubilacion, panel=document.getElementById("pjub");
  if(!J||!J.serie.length){panel.style.display="none";return;}
  const S=J.serie, L=S.map(x=>x[0]), SB=S.map(x=>x[1]), CB=S.map(x=>x[2]), m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const iU=S.length-1, iMx=SB.indexOf(Math.max(...SB)), iMn=SB.indexOf(Math.min(...SB)), i23=L.indexOf("2023-11");
  const pc=(a,b)=>`${a>=b?"+":""}${fmt((a/b-1)*100,0)} %`, u=S[iU];
  const lab=[[0,iMx,`Máx. $ ${fmt(SB[iMx],0)} (${mesCorto(L[iMx])})`,"#ff3b3b"],[0,iMn,`Mín. $ ${fmt(SB[iMn],0)} (${mesCorto(L[iMn])})`,"#ff3b3b",false],[0,iU,"$ "+fmt(SB[iU],0),"#ffb000",false]];
  if(CB[iU]) lab.push([1,iU,"$ "+fmt(CB[iU],0),"#00d26a"]);
  c36?.destroy();
  c36=new Chart(document.getElementById("c36"),{type:"line",data:{labels:L.map(mesCorto),datasets:[
      {label:"Haber mínimo (sin bono)",data:SB,borderColor:"#ffb000",borderWidth:2.4,pointRadius:0,tension:.1},
      {label:"Haber mínimo + bono",data:CB,borderColor:"#00d26a",borderWidth:2.4,pointRadius:0,tension:.1}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},lineasVert:{marcas:PRESIDENTES.map(([k,n])=>[L.indexOf(k),n]).filter(x=>x[0]>=0)},etiquetas:{lista:lab},
        tooltip:{callbacks:{label:it=>it.raw==null?null:`${it.dataset.label}: $ ${fmt(it.raw,0)} (nominal: $ ${fmt(S[it.dataIndex][3]+(it.datasetIndex===1?S[it.dataIndex][4]:0),0)})`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:12,maxRotation:0}},y:{beginAtZero:true,suggestedMax:Math.max(...SB)*1.12,grid:{color:g},ticks:{color:m,font,callback:v=>"$ "+fmt(v,0)}}}},plugins:[etiquetas,lineasVert]});
  document.getElementById("jubcards").innerHTML=
    `<div style="--c:#ffb000"><div class="nm">HABER MÍNIMO · ${mesCorto(u[0])}</div><div class="pc">$ ${fmt(u[3],0)}</div><div class="rg">sin bono</div></div>`+
    `<div style="--c:#00d26a"><div class="nm">CON BONO</div><div class="pc">$ ${fmt(u[3]+(u[4]||0),0)}</div><div class="rg">bono de $ ${fmt(u[4]||0,0)}${u[4]?" (congelado)":""}</div></div>`+
    (i23>=0?`<div style="--c:${SB[iU]>=SB[i23]?"#00d26a":"#ff3b3b"}"><div class="nm">REAL VS NOV-23 (SIN BONO)</div><div class="pc">${pc(SB[iU],SB[i23])}</div><div class="rg">nov-23: $ ${fmt(SB[i23],0)} de hoy</div></div>`:"")+
    `<div style="--c:#ff3b3b"><div class="nm">REAL VS MÁXIMO</div><div class="pc">${pc(SB[iU],SB[iMx])}</div><div class="rg">máximo en ${mesCorto(L[iMx])}: $ ${fmt(SB[iMx],0)}</div></div>`;
  document.getElementById("jubt").textContent=`Jubilación mínima en términos reales · últimos 20 años (en pesos de ${mesCorto(J.base)})`;
  document.getElementById("njub").textContent=`Haber mínimo jubilatorio de cada mes llevado a pesos de ${mesCorto(J.base)} con la inflación (IPC del INDEC; IPC de San Luis entre 2007 y 2016)${J.ipc_estimado?"; la inflación del último mes es estimada con la anterior":""}. La línea verde suma el bono extraordinario (desde dic-23; los bonos de 2022-2023 no están incluidos). Hasta 2024 la movilidad era trimestral o semestral, por eso la forma de serrucho. Se actualiza sola con el haber oficial; el haber de un mes ya anunciado pero no cargado y el monto del bono se ajustan en config.json, bloque "jubilacion". Fuentes: ANSES / Secretaría de Seguridad Social vía datos.gob.ar, INDEC.`;
}
setTimeout(jubilacion,0);

// Salario promedio real del sector privado (SIPA, desestacionalizado), a precios del último mes
let c58=null, remFrec="t";
function remuneracion(){
  const R=(D.historicos||{}).remuneracion, ipc=((D.historicos||{}).salarios||{}).ipc||{}, panel=document.getElementById("prem");
  const ks=R?Object.keys(R).filter(k=>ipc[k]).sort():[];
  if(ks.length<24){panel.style.display="none";return;}
  const ult=ks[ks.length-1], base=ipc[ult], real=Object.fromEntries(ks.map(k=>[k,R[k]*base/ipc[k]]));
  const MES=["ene","feb","mar","abr","may","jun","jul","ago","sep","oct","nov","dic"], TR=["I","II","III","IV"];
  let P=[];
  if(remFrec==="t"){const Q={};ks.filter(k=>k>="2017-01").forEach(k=>{const q=`${k.slice(0,4)}-${Math.floor((+k.slice(5)-1)/3)}`;(Q[q]=Q[q]||[]).push(real[k]);});
    P=Object.entries(Q).filter(([,v])=>v.length===3).map(([q,v])=>({k:q,t:`${TR[+q.slice(5)]} trim. ${q.slice(0,4)}`,c:`${TR[+q.slice(5)]}-${q.slice(2,4)}`,v:v.reduce((a,b)=>a+b,0)/3}));}
  else P=ks.filter(k=>k>="2017-01").map(k=>({k,t:`${MES[+k.slice(5)-1]} ${k.slice(0,4)}`,c:`${MES[+k.slice(5)-1]}-${k.slice(2,4)}`,v:real[k]}));
  const V=P.map(x=>x.v), u=P[P.length-1], hace=P[P.length-1-(remFrec==="t"?4:12)];
  const iMx=V.indexOf(Math.max(...V)), iMn=V.indexOf(Math.min(...V));
  const pc=(a,b)=>b?(a/b-1)*100:null, cell=(t,v,sub)=>`<div style="--c:${v==null?"#777":v>=0?"#00d26a":"#ff3b3b"}"><div class="nm">${t}</div><div class="pc">${v==null?"s/d":(v>0?"▲ +":"▼ ")+fmt(v,1)+" %"}</div><div class="rg">${sub}</div></div>`;
  const desde23=P.find(x=>remFrec==="t"?x.k==="2023-3":x.k==="2023-11");
  document.getElementById("remcards").innerHTML=
    `<div style="--c:#ffb000"><div class="nm">${u.t.toUpperCase()}</div><div class="pc">$ ${fmt(u.v,0)}</div><div class="rg">por mes, a precios de ${MES[+ult.slice(5)-1]} ${ult.slice(0,4)}</div></div>`+
    cell("EN UN AÑO",pc(u.v,hace&&hace.v),hace?`vs. ${hace.t}`:"")+
    cell("VS. MÁXIMO",pc(u.v,V[iMx]),`${P[iMx].t}: $ ${fmt(V[iMx],0)}`)+
    cell("VS. ANTES DE MILEI",desde23?pc(u.v,desde23.v):null,desde23?`${desde23.t}: $ ${fmt(desde23.v,0)}`:"");
  // rótulos: máximo, mínimo, hace un año y último (pocos, para que no se pisen)
  const iHace=hace?P.indexOf(hace):-1, lab=[[0,iMx,`Máx. $ ${fmt(V[iMx]/1e6,2)} M`,"#3fd0a8",false],[0,iMn,`Mín. $ ${fmt(V[iMn]/1e6,2)} M`,"#ff6b6b",false],
    [0,P.length-1,`$ ${fmt(u.v/1e6,2)} M`,"#ffb000"]];
  if(iHace>=0&&innerWidth>=700) lab.push([0,iHace,`hace un año: $ ${fmt(hace.v/1e6,2)} M`,"#9b6fd0",false]);
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  c58?.destroy();
  c58=new Chart(document.getElementById("c58"),{type:"line",data:{labels:P.map(x=>x.c),datasets:[
      {label:"Salario promedio real",data:V,borderColor:"#12a07e",backgroundColor:"#12a07e",borderWidth:2.6,tension:.2,
       pointRadius:P.map((x,i)=>lab.some(l=>l[1]===i)?4:(remFrec==="t"?2:0)),pointBackgroundColor:P.map((x,i)=>i===P.length-1?"#ffb000":lab.some(l=>l[1]===i)?"#9b6fd0":"#12a07e")}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},etiquetas:{lista:lab},
        lineasVert:{marcas:PRESIDENTES.map(([k,n])=>{const kk=remFrec==="t"?`${k.slice(0,4)}-${Math.floor((+k.slice(5)-1)/3)}`:k;return [P.findIndex(x=>x.k===kk),n];}).filter(x=>x[0]>0)},
        tooltip:{callbacks:{title:it=>P[it[0].dataIndex].t,label:it=>`Salario real: $ ${fmt(it.raw,0)}`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:innerWidth<700?5:12,maxRotation:0}},
        y:{grace:"6%",grid:{color:g},ticks:{color:m,font,callback:v=>`$ ${fmt(v/1e6,1)} M`}}}},plugins:[etiquetas,lineasVert]});
  document.getElementById("remt").textContent=`Salario promedio real del sector privado · ${u.t}: $ ${fmt(u.v,0)}`;
  document.getElementById("remn").textContent=`Remuneración bruta promedio (por todo concepto) de los asalariados registrados del sector privado, serie sin estacionalidad, llevada a precios de ${MES[+ult.slice(5)-1]} ${ult.slice(0,4)} con el IPC nacional. ${remFrec==="t"?"Cada punto es el promedio de los tres meses del trimestre. ":""}Es el promedio (no la mediana): lo empujan los sueldos altos. Sale con unos tres meses de atraso. Fuente: Secretaría de Trabajo (SIPA, cuadro A.4) e INDEC (IPC).`;
}
document.querySelectorAll("[data-remf]").forEach(b=>b.onclick=()=>{remFrec=b.dataset.remf;document.querySelectorAll("[data-remf]").forEach(x=>x.setAttribute("aria-pressed",x===b));remuneracion();});

// Salario real por mandato
let c29;
function salarioMandatos(){
  const M=(D.historicos||{}).salario_mandatos, panel=document.getElementById("psm");
  if(!M||!Object.keys(M).length){panel.style.display="none";return;}
  const COL={"CFK 2011":"#3a8ee6","Macri 2015":"#ffb000","A. Fernández 2019":"#00d26a","Milei 2023":"#b388ff"};
  const n=Math.max(...Object.values(M).map(x=>x.serie.length)), L=Array.from({length:n},(_,i)=>`Mes ${i}`);
  const noms=Object.keys(M), m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const lab=[[0,0,"100","#ffffff"]];
  noms.forEach((k,di)=>{const S=M[k].serie, iU=S.length-1; lab.push([di,iU,fmt(S[iU],0),COL[k]]);});
  c29?.destroy();
  c29=new Chart(document.getElementById("c29"),{type:"line",data:{labels:L,datasets:noms.map(k=>({label:k,data:M[k].serie,borderColor:COL[k],backgroundColor:COL[k],
      borderWidth:k.startsWith("Milei")?3.5:2.2,pointRadius:0,tension:.2}))},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},etiquetas:{lista:lab},tooltip:{callbacks:{label:it=>`${it.dataset.label}: ${fmt(it.raw,1)}`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:13,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font}}}},plugins:[etiquetas]});
  const mi=M["Milei 2023"];
  document.getElementById("smcards").innerHTML=noms.map(k=>{const S=M[k].serie, iU=S.length-1, eq=mi?Math.min(iU,mi.serie.length-1):iU;
      return `<div style="--c:${COL[k]}"><div class="nm">${k.toUpperCase()}</div><div class="pc">${fmt(S[iU],0)}</div>
        <div class="rg">mes ${iU}${k!=="Milei 2023"&&mi?` · en el mes ${mi.serie.length-1}: ${fmt(S[mi.serie.length-1],0)}`:""}</div></div>`;}).join("");
  document.getElementById("nsm").textContent=`Poder de compra del salario registrado mes a mes desde la asunción de cada presidente, deflactado por inflación (INDEC; IPC de San Luis entre 2007 y 2016). Desde 2015 se usa el índice de salarios del sector privado registrado del INDEC; para el mandato de 2011, que es anterior, la remuneración promedio de los asalariados privados registrados (SIPA) sin aguinaldo. El mes 0 es noviembre, el último mes completo antes de cada asunción; arriba de 100, el salario real está mejor que al inicio del mandato. La caída de diciembre 2023 refleja el salto inflacionario de la devaluación. Para 2011-2015 la inflación se mide con el IPC de San Luis (el INDEC estaba intervenido): con el IPC oficial de entonces, el salario real de ese mandato daría bastante más alto. Fuentes: INDEC y Secretaría de Trabajo (SIPA) vía datos.gob.ar.`;
}
setTimeout(salarioMandatos,0);

// Etiquetas sobre puntos elegidos: options.plugins.etiquetas = [[datasetIndex, pointIndex, texto, color]]
const etiquetas={id:"etiquetas",afterDatasetsDraw(ch,_,o){const L=o&&o.lista; if(!L) return; const {ctx}=ch; ctx.save(); ctx.font='bold 11px "IBM Plex Mono",monospace';
  L.forEach(([di,pi,txt,col,arriba])=>{const meta=ch.getDatasetMeta(di); const pt=meta&&meta.data[pi]; if(!pt||meta.hidden||pt.x<ch.chartArea.left-1||pt.x>ch.chartArea.right+1) return;
    const w=ctx.measureText(txt).width+8, x=Math.min(Math.max(pt.x-w/2,ch.chartArea.left),ch.chartArea.right-w), y=arriba===false?pt.y+8:pt.y-24;
    if(o.simple){ctx.font='10px "IBM Plex Mono",monospace'; ctx.fillStyle=col; ctx.textAlign="center"; ctx.fillText(txt,pt.x,arriba===false?pt.y+15:pt.y-8); return;}
    ctx.fillStyle="rgba(0,0,0,.75)"; ctx.fillRect(x,y,w,16); ctx.strokeStyle=col; ctx.strokeRect(x,y,w,16); ctx.fillStyle=col; ctx.textAlign="left"; ctx.fillText(txt,x+4,y+12);}); ctx.restore();}};

// Probabilidad de reelección (riesgo país) + ICG
let c23, rePer="anio";
function reeleccion(){
  const R=(D.historicos||{}).reeleccion, panel=document.getElementById("preel");
  if(!R||!R.riesgo.length){panel.style.display="none";return;}
  const prob=v=>Math.max(0,Math.min(100,(R.pierde-v)/(R.pierde-R.gana)*100));
  const ult=R.riesgo[R.riesgo.length-1][0];
  const desde=rePer==="anio"?`${+ult.slice(0,4)-1}-12-31`:rePer==="12"?(()=>{const d=new Date(ult);d.setFullYear(d.getFullYear()-1);return d.toISOString().slice(0,10);})():"2024-01-01";
  const S=R.riesgo.filter(x=>x[0]>=desde), L=S.map(x=>x[0]), P=S.map(x=>prob(x[1]));
  const icgM=Object.fromEntries(R.icg); const icg=L.map(f=>{let v=null; for(const [k,x] of R.icg){ if(k<=f.slice(0,7)) v=x; } return v;});
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const iU=P.length-1, iMax=P.indexOf(Math.max(...P)), iMin=P.indexOf(Math.min(...P));
  const lab=[[0,iU,`${fmt(P[iU],0)}%`,"#3a8ee6"],[0,iMax,`${fmt(P[iMax],0)}%`,"#3a8ee6"]]; if(iMin!==iU) lab.push([0,iMin,`${fmt(P[iMin],0)}%`,"#3a8ee6",false]);
  const iI=icg.length-1; if(icg[iI]!=null) lab.push([1,iI,fmt(icg[iI],2),"#ffb000",false]);
  c23?.destroy();
  c23=new Chart(document.getElementById("c23"),{type:"line",data:{labels:L.map(f=>dmy(f).slice(0,5)),datasets:[
      {label:"Probabilidad de reelección implícita en el riesgo país",data:P,borderColor:"#3a8ee6",borderWidth:2.2,pointRadius:0,tension:.1,yAxisID:"y"},
      {label:"Confianza en el Gobierno (ICG UTDT, der.)",data:icg,borderColor:"#ffb000",borderWidth:2,pointRadius:0,stepped:true,yAxisID:"y2"}]},
    options:{responsive:true,maintainAspectRatio:false,animation:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},etiquetas:{lista:lab},tooltip:{callbacks:{title:it=>dmy(L[it[0].dataIndex]),
        label:it=>it.raw==null?null:it.datasetIndex===0?`Prob. reelección: ${fmt(it.raw,0)} % (riesgo ${fmt(S[it.dataIndex][1],0)} pb)`:`ICG: ${fmt(it.raw,2)}`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:14,maxRotation:0}},
        y:{grid:{color:g},ticks:{color:"#3a8ee6",font,callback:v=>v+" %"},title:{display:true,text:"Probabilidad",color:m,font}},
        y2:{position:"right",grid:{display:false},ticks:{color:"#ffb000",font,callback:v=>fmt(v,1)},title:{display:true,text:"ICG (0 a 5)",color:m,font}}}},plugins:[etiquetas]});
  const u=S[S.length-1], a=S.find(x=>x[0]>=desde)||S[0], ic=R.icg[R.icg.length-1], icA=R.icg[R.icg.length-2];
  const MES=["ene","feb","mar","abr","may","jun","jul","ago","sep","oct","nov","dic"];
  document.getElementById("recards").innerHTML=
    `<div style="--c:#3a8ee6"><div class="nm">PROB. REELECCIÓN · ${dmy(u[0])}</div><div class="pc">${fmt(prob(u[1]),0)} %</div><div class="rg">riesgo país ${fmt(u[1],0)} pb</div></div>`+
    `<div style="--c:${prob(u[1])>=prob(a[1])?"#00d26a":"#ff3b3b"}"><div class="nm">VS INICIO DEL PERÍODO</div><div class="pc">${prob(u[1])-prob(a[1])>0?"+":""}${fmt(prob(u[1])-prob(a[1]),0)} pp</div><div class="rg">${fmt(prob(a[1]),0)} % el ${dmy(a[0])}</div></div>`+
    `<div style="--c:#3a8ee6"><div class="nm">MÁXIMO DEL PERÍODO</div><div class="pc">${fmt(P[iMax],0)} %</div><div class="rg">${dmy(L[iMax])}</div></div>`+
    `<div style="--c:#ffb000"><div class="nm">ICG UTDT · ${MES[+ic[0].slice(5)-1]}-${ic[0].slice(2,4)}</div><div class="pc">${fmt(ic[1],2)}</div><div class="rg">${icA?`${ic[1]-icA[1]>0?"▲ +":"▼ "}${fmt(ic[1]-icA[1],2)} vs mes anterior`:""}</div></div>`;
  document.getElementById("nre").textContent=`La probabilidad interpola el riesgo país entre ${fmt(R.gana,0)} pb (si Milei es reelecto) y ${fmt(R.pierde,0)} pb (si pierde): a menor riesgo país, mayor probabilidad implícita. Los dos extremos se editan en config.json y están calibrados para replicar la serie de FMyA. El ICG de la Universidad Torcuato Di Tella va de 0 a 5 y es mensual. Fuentes: Ámbito y ArgentinaDatos (riesgo país), UTDT vía datos.gob.ar.`;
}
document.querySelectorAll("[data-re]").forEach(b=>b.onclick=()=>{rePer=b.dataset.re;document.querySelectorAll("[data-re]").forEach(x=>x.setAttribute("aria-pressed",x===b));reeleccion();});
setTimeout(reeleccion,0);

// Polymarket: presidenciales 2027
let c50, poPer="todo";
const POCOL=["#a78bfa","#3a8ee6","#00d26a","#ffb000","#ff6b9a"];
function polymarket(){
  const P=(D.historicos||{}).polymarket, panel=document.getElementById("ppoly");
  if(!P||!P.candidatos||!P.candidatos.length){panel.style.display="none";return;}
  const C=P.candidatos.filter(c=>c.serie&&c.serie.length>1).slice(0,5);
  const fechas=[...new Set(C.flatMap(c=>c.serie.map(x=>x[0])))].sort();
  const ult=fechas[fechas.length-1]; let desde=fechas[0];
  if(poPer==="90"){const d=new Date(ult);d.setDate(d.getDate()-90);desde=d.toISOString().slice(0,10);}
  const L=fechas.filter(f=>f>=desde);
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const ds=C.map((c,i)=>{const mp=Object.fromEntries(c.serie); let v=null;
    return {label:c.nombre,data:L.map(f=>{if(mp[f]!=null) v=mp[f]; return v;}),borderColor:POCOL[i],borderWidth:i<2?2.4:1.6,pointRadius:0,tension:.15,spanGaps:true};});
  const usados=[];  // etiqueta al final de la línea solo si no se pisa con otra (los valores igual están en las tarjetas)
  const lab=ds.map((d,i)=>[i,d.data.length-1,`${fmt(C[i].prob,1)}%`,POCOL[i]]).filter((x,i)=>{
    if(i>2||usados.some(u=>Math.abs(u-C[i].prob)<6)) return false; usados.push(C[i].prob); return true;});
  c50?.destroy();
  c50=new Chart(document.getElementById("c50"),{type:"line",data:{labels:L.map(f=>dmy(f).slice(0,5)),datasets:ds},
    options:{responsive:true,maintainAspectRatio:false,animation:false,interaction:{mode:"index",intersect:false},layout:{padding:{right:40}},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},etiquetas:{lista:lab},tooltip:{callbacks:{title:it=>dmy(L[it[0].dataIndex]),label:it=>it.raw==null?null:`${it.dataset.label}: ${fmt(it.raw,1)} %`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:innerWidth<700?5:12,maxRotation:0}},
        y:{min:0,grid:{color:g},ticks:{color:m,font,callback:v=>v+" %"},title:{display:true,text:"Probabilidad de ganar",color:m,font}}}},plugins:[etiquetas]});
  const col=n=>{const i=C.findIndex(c=>c.nombre===n); return i>=0?POCOL[i]:"#888";};
  document.getElementById("pocards").innerHTML=P.candidatos.slice(0,4).map(c=>
    `<div style="--c:${col(c.nombre)}"><div class="nm">${c.nombre.toUpperCase()}</div><div class="pc">${fmt(c.prob,1)} %</div><div class="rg">${c.d1?`${c.d1>0?"▲ +":"▼ "}${fmt(c.d1,1)} pp en el día`:"sin cambios en el día"}</div></div>`).join("");
  const otros=P.candidatos.slice(4).filter(c=>c.prob>=0.5).map(c=>`${c.nombre} ${fmt(c.prob,1)} %`).join(", ");
  document.getElementById("npo").textContent=`Precio del contrato "sí" de cada candidato en el mercado de predicción Polymarket (punto medio entre compra y venta): 48 centavos equivale a 48 % de probabilidad. Elección: 24/10/2027. Volumen operado: USD ${fmt(P.volumen,0)}.${otros?` Resto: ${otros}.`:""} Ojo: Polymarket está bloqueado por la Justicia en Argentina; el tablero solo muestra sus precios públicos, que se consultan desde los servidores de GitHub.`;
}
document.querySelectorAll("[data-po]").forEach(b=>b.onclick=()=>{poPer=b.dataset.po;document.querySelectorAll("[data-po]").forEach(x=>x.setAttribute("aria-pressed",x===b));polymarket();});
setTimeout(polymarket,0);

// Probabilidad de default implícita: λ = spread/(1−recupero), PD(T) = 1 − e^(−λ·T)
let c51, pdPer="todo", pdRec=null;
function probDefault(){
  const R=(D.historicos||{}).default, panel=document.getElementById("pdef");
  if(!R||!R.riesgo.length){panel.style.display="none";return;}
  const rec=pdRec??R.recovery??0.25;
  const pd=(s,T)=>(1-Math.exp(-s/1e4/(1-rec)*T))*100;
  const ult=R.riesgo[R.riesgo.length-1][0];
  let desde="1990-01-01"; if(pdPer!=="todo"){const d=new Date(ult);d.setFullYear(d.getFullYear()-(+pdPer));desde=d.toISOString().slice(0,10);}
  let S=R.riesgo.filter(x=>x[0]>=desde);
  if(S.length>1500){const w={}; S.forEach(x=>{const d=new Date(x[0]); const k=x[0].slice(0,4)+"-"+Math.floor((d-new Date(x[0].slice(0,4)+"-01-01"))/864e5/7); w[k]=x;}); S=Object.values(w); S.push(R.riesgo[R.riesgo.length-1]); S=[...new Map(S.map(x=>[x[0],x])).values()].sort((a,b)=>a[0]<b[0]?-1:1);}  // semanal para la serie larga
  const L=S.map(x=>x[0]);
  const T=[[1,"#3a8ee6","1 año"],[5,"#00d26a","5 años"],[10,"#ffb000","10 años"]];
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const ds=T.map(([t,c,n])=>({label:`PD ${n}`,data:S.map(x=>pd(x[1],t)),borderColor:c,borderWidth:t===1?1.6:2,pointRadius:0,tension:.05}));
  const lab=ds.map((d,i)=>[i,d.data.length-1,`${fmt(d.data[d.data.length-1],1)}%`,T[i][1]]);
  c51?.destroy();
  c51=new Chart(document.getElementById("c51"),{type:"line",data:{labels:L.map(f=>pdPer==="1"?dmy(f).slice(0,5):pdPer==="5"?dmy(f).slice(3):f.slice(0,4)),datasets:ds},
    options:{responsive:true,maintainAspectRatio:false,animation:false,interaction:{mode:"index",intersect:false},layout:{padding:{right:40}},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},etiquetas:{lista:lab},tooltip:{callbacks:{title:it=>`${dmy(L[it[0].dataIndex])} · riesgo ${fmt(S[it[0].dataIndex][1],0)} pb`,label:it=>`${it.dataset.label}: ${fmt(it.raw,1)} %`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:12,maxRotation:0}},
        y:{min:0,max:100,grid:{color:g},ticks:{color:m,font,callback:v=>v+" %"},title:{display:true,text:"PD acumulada",color:m,font}}}},plugins:[etiquetas]});
  const all=R.riesgo, u=all[all.length-1];
  const hace=(()=>{const d=new Date(u[0]);d.setDate(d.getDate()-30);const k=d.toISOString().slice(0,10);return [...all].reverse().find(x=>x[0]<=k)||all[0];})();
  document.getElementById("pdcards").innerHTML=T.map(([t,c,n])=>{const v=pd(u[1],t), dv=v-pd(hace[1],t);
    return `<div style="--c:${c}"><div class="nm">${n.toUpperCase()}</div><div class="pc">${fmt(v,1)} %</div><div class="rg">${dv>0?"▲ +":"▼ "}${fmt(dv,1)} pp en 30 días</div></div>`;}).join("")+
    `<div style="--c:#ddd"><div class="nm">RIESGO PAÍS · ${dmy(u[0])}</div><div class="pc">${fmt(u[1],0)} pb</div><div class="rg">${u[1]-hace[1]>0?"+":""}${fmt(u[1]-hace[1],0)} pb en 30 días</div></div>`;
  document.getElementById("npd").textContent=`Probabilidad acumulada de que Argentina entre en default dentro de 1, 5 y 10 años, despejada del riesgo país con un riesgo de default constante: λ = spread / (1 − recupero) y PD(T) = 1 − e^(−λ·T). Con recupero de ${fmt(rec*100,0)} % por cada dólar. 25 % es la convención de los CDS de emergentes y se parece a lo que se recuperó en el canje de 2005; 40 % es el precio de los bonos en el estrés de 2019-20 y 55 %, el valor del canje de 2020. Es una probabilidad "neutral al riesgo": incluye el premio que piden los inversores, así que exagera la probabilidad real. Mismo método que BondTerminal. Fuente: riesgo país de ArgentinaDatos y Ámbito; desde 1999.`;
}
document.querySelectorAll("[data-pd]").forEach(b=>b.onclick=()=>{pdPer=b.dataset.pd;document.querySelectorAll("[data-pd]").forEach(x=>x.setAttribute("aria-pressed",x===b));probDefault();});
document.querySelectorAll("[data-rec]").forEach(b=>b.onclick=()=>{pdRec=+b.dataset.rec;document.querySelectorAll("[data-rec]").forEach(x=>x.setAttribute("aria-pressed",x===b));probDefault();});
setTimeout(probDefault,0);

// BT-SFS de BondTerminal contra spread
let c52, sfsReg="todo", sfsEsc="lin";
const SFSCOL={A:"#22c55e",BBB:"#3a8ee6",BB:"#ffb000",B:"#ff3b3b",CCC:"#c084fc",NR:"#888",DEF:"#888"};
const SFSTOPE=750;
const etiquetasSfs={id:"etiquetasSfs",afterDatasetsDraw(ch){const {ctx}=ch; ctx.save(); ctx.font='bold 10px "IBM Plex Mono",monospace'; ctx.textAlign="center";
  ch.data.datasets.forEach((d,i)=>{ if(!d.puntos) return; const meta=ch.getDatasetMeta(i); meta.data.forEach((el,j)=>{const p=d.puntos[j], A=ch.chartArea; if(!p||el.x<A.left||el.x>A.right||el.y<A.top-12||el.y>A.bottom) return;
    ctx.fillStyle=p.cod==="AR"?"#fff":"#bbb";
    if(p.fuera&&p.spread!=null&&p.spread<1){ ctx.fillText(`${p.cod} ${p.fuera}`,el.x,el.y-10); return; }
    if(p.fuera){ ctx.fillText(p.cod,el.x,el.y-11); ctx.font='9px "IBM Plex Mono",monospace'; ctx.fillStyle="#999"; ctx.fillText(p.fuera,el.x,el.y+17); ctx.font='bold 10px "IBM Plex Mono",monospace'; return; }
    ctx.fillText(p.cod,el.x,el.y-(p.cod==="AR"?11:9)); }); }); ctx.restore();}};
function sfs(){
  const S=(D.historicos||{}).sfs, panel=document.getElementById("psfs");
  if(!S||!S.paises||!S.paises.length){panel.style.display="none";return;}
  const V=S.paises.filter(p=>p.score!=null&&(sfsReg==="todo"||p.region===sfsReg));
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const ds=[];
  ["A","BBB","BB","B","CCC","NR"].forEach(cat=>{
    const pts=V.filter(p=>p.cat===cat&&p.spread!=null&&p.spread<=SFSTOPE&&p.spread>=(sfsEsc==="log"?1:0));
    if(pts.length) ds.push({label:cat,type:"scatter",data:pts.map(p=>({x:p.score,y:p.spread})),puntos:pts,backgroundColor:SFSCOL[cat],borderColor:pts.map(p=>p.cod==="AR"?"#fff":SFSCOL[cat]),borderWidth:pts.map(p=>p.cod==="AR"?2:0),pointRadius:pts.map(p=>p.cod==="AR"?8:5.5),pointHoverRadius:8});
  });
  const fuera=V.filter(p=>p.spread==null||p.spread>SFSTOPE||p.spread<(sfsEsc==="log"?1:0));
  if(fuera.length) ds.push({label:"Fuera de escala / default",type:"scatter",data:fuera.map(p=>({x:p.score,y:p.spread!=null&&p.spread<1?(sfsEsc==="log"?10:0):SFSTOPE})),
    puntos:fuera.map(p=>({...p,fuera:p.spread==null?"default":fmt(p.spread,0)})),pointStyle:"triangle",backgroundColor:"transparent",borderColor:fuera.map(p=>SFSCOL[p.cat]||"#888"),borderWidth:1.5,pointRadius:7});
  const [a,b]=S.curva, xs=[]; for(let x=12;x<=84;x+=1) xs.push({x,y:Math.exp(a+b*x)});
  ds.push({label:"Curva ajustada",type:"line",data:xs.filter(p=>p.y<=SFSTOPE),borderColor:"#ffb000",borderDash:[6,4],borderWidth:1.6,pointRadius:0,fill:false});
  c52?.destroy();
  c52=new Chart(document.getElementById("c52"),{data:{datasets:ds},
    options:{responsive:true,maintainAspectRatio:false,animation:false,
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},tooltip:{filter:it=>!!it.dataset.puntos,callbacks:{label:it=>{const p=it.dataset.puntos[it.dataIndex];
        return [`${p.nombre} (${p.rating||"sin calif."})`,`BT-SFS ${fmt(p.score,1)} · puesto ${p.rank}`,p.spread!=null?`Spread ${fmt(p.spread,0)} pb${p.residuo!=null?` · ${p.residuo>0?"+":""}${fmt(p.residuo,0)} pb vs la curva`:""}`:"En default: sin spread",p.bono?`Bono: ${p.bono}`:""].filter(Boolean);}}}},
      scales:{x:{type:"linear",min:0,max:100,grid:{color:g},ticks:{color:m,font},title:{display:true,text:"← peores fundamentos · BT-SFS · mejores fundamentos →",color:m,font}},
        y:sfsEsc==="log"?{type:"logarithmic",min:10,max:SFSTOPE+50,grid:{color:g},ticks:{color:m,font,callback:v=>[10,20,50,100,200,500].includes(v)?v:null},title:{display:true,text:"Spread (pb)",color:m,font}}
          :{min:0,max:SFSTOPE+40,grid:{color:g},ticks:{color:m,font,stepSize:150,callback:v=>v%150===0?v:null},title:{display:true,text:"Spread (pb)",color:m,font}}}},plugins:[etiquetasSfs]});
  const ar=S.paises.find(p=>p.cod==="AR");
  if(ar){const fit=Math.exp(a+b*ar.score), n=S.paises.filter(p=>p.score!=null).length;
    document.getElementById("sfscards").innerHTML=
      `<div style="--c:#ff3b3b"><div class="nm">ARGENTINA · BT-SFS</div><div class="pc">${fmt(ar.score,1)}</div><div class="rg">puesto ${ar.rank} de ${n}</div></div>`+
      `<div style="--c:#ddd"><div class="nm">SPREAD DEL BONO</div><div class="pc">${fmt(ar.spread,0)} pb</div><div class="rg">${ar.bono||""}</div></div>`+
      `<div style="--c:#ffb000"><div class="nm">SPREAD SEGÚN FUNDAMENTOS</div><div class="pc">${fmt(fit,0)} pb</div><div class="rg">lo que da la curva para su puntaje</div></div>`+
      `<div style="--c:${ar.spread-fit>0?"#ff3b3b":"#00d26a"}"><div class="nm">EXCESO SOBRE LA CURVA</div><div class="pc">${ar.spread-fit>0?"+":""}${fmt(ar.spread-fit,0)} pb</div><div class="rg">${ar.spread>fit?"paga más de lo que justifican sus números":"paga menos de lo que justifican sus números"}</div></div>`;}
  document.getElementById("nsfs").textContent=`El BT-SFS ${S.version||""} de BondTerminal es un puntaje de 0 a 100 armado solo con datos públicos fiscales, externos, macro e institucionales; no usa precios de mercado. El eje vertical es el spread del bono soberano en dólares de referencia de cada país, al ${S.fecha?dmy(S.fecha):""}. La curva punteada es el spread que "corresponde" a cada puntaje (ajuste exponencial de BondTerminal): los países arriba de la curva pagan más de lo que justifican sus fundamentos. Colores por calificación crediticia. Los triángulos arriba están fuera de escala (más de ${SFSTOPE} pb) o en default. Fuente: bondterminal.com.`;
}
document.querySelectorAll("[data-sr]").forEach(b=>b.onclick=()=>{sfsReg=b.dataset.sr;document.querySelectorAll("[data-sr]").forEach(x=>x.setAttribute("aria-pressed",x===b));sfs();});
document.querySelectorAll("[data-ss]").forEach(b=>b.onclick=()=>{sfsEsc=b.dataset.ss;document.querySelectorAll("[data-ss]").forEach(x=>x.setAttribute("aria-pressed",x===b));sfs();});
setTimeout(sfs,0);

// Mora del crédito
let c28, moAnios=2;
function mora(){
  const M=(D.historicos||{}).mora, panel=document.getElementById("pmora");
  if(!M||!M.total){panel.style.display="none";return;}
  const SER=[["total","Total sector privado","#ffffff",3],["familias","Familias","#ff3b3b",2.5],["empresas","Empresas","#3a8ee6",2.5],
             ["familias_personales","Familias: préstamos personales","#ff9a3c",1.4],["familias_tarjetas","Familias: tarjetas","#b388ff",1.4]].filter(x=>M[x[0]]);
  const E=(D.historicos||{}).mora_est||{}, mesesE=Object.keys(E).sort();
  const ult=M.total[M.total.length-1][0];
  const desde=moAnios?`${+ult.slice(0,4)-moAnios}${ult.slice(4)}`:"2010-01";
  const L=[...M.total.map(x=>x[0]).filter(k=>k>=desde),...mesesE], m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const mp=k=>Object.fromEntries(M[k]);
  const lab=[]; SER.slice(0,3).forEach(([k,n,c],di)=>{const iO=L.indexOf(ult), v=mp(k)[ult]; if(v!=null) lab.push([di,iO,fmt(v,2)+"%",c]);
    if(mesesE.length){const ke=mesesE[mesesE.length-1], ve=E[ke][k]; if(ve!=null) lab.push([SER.length+di,L.length-1,fmt(ve,2)+"% est.",c,false]);}});
  const est=SER.slice(0,3).map(([k,n,c])=>({label:`${n} (estimado)`,data:L.map(x=>x===ult?mp(k)[x]:(E[x]&&E[x][k]!=null?E[x][k]:null)),borderColor:c,borderWidth:2,borderDash:[2,4],pointRadius:L.map(x=>E[x]?4:0),pointStyle:"rectRot",spanGaps:true,tension:0}));
  c28?.destroy();
  c28=new Chart(document.getElementById("c28"),{type:"line",data:{labels:L.map(mesCorto),datasets:SER.map(([k,n,c,w],i)=>({label:n,data:L.map(x=>mp(k)[x]??null),borderColor:c,borderWidth:w,
      borderDash:i>=3?[4,3]:[],pointRadius:i<3?2:0,tension:.2,hidden:i>=3&&moAnios===0})).concat(mesesE.length?est:[])},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font,filter:it=>!it.text.endsWith("(estimado)")}},etiquetas:{lista:lab},tooltip:{callbacks:{label:it=>it.raw==null||(it.dataset.label.endsWith("(estimado)")&&L[it.dataIndex]===ult)?null:`${it.dataset.label}: ${fmt(it.raw,2)} %`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:14,maxRotation:0}},y:{beginAtZero:true,grid:{color:g},ticks:{color:m,font,callback:v=>v+" %"}}}},plugins:[etiquetas]});
  const card=(k,n,c)=>{const S=[...M[k],...mesesE.filter(x=>E[x][k]!=null).map(x=>[x,E[x][k]])]; const u=S[S.length-1], a=S[S.length-2], a3=S[S.length-4], ia=S.find(x=>x[0]===`${+u[0].slice(0,4)-1}${u[0].slice(4)}`);
    const esEst=!!E[u[0]];
    const d1=u[1]-a[1], d3=u[1]-a3[1]; const t=Math.abs(d3)<0.15?["ESTABLE","#ffb000"]:d3>0?["SUBIENDO","#ff3b3b"]:["BAJANDO","#00d26a"];
    return `<div style="--c:${c}"><div class="nm">${n} · ${mesCorto(u[0])}${esEst?" (EST.)":""}</div><div class="pc">${fmt(u[1],2)} %</div>
      <div class="ab" style="color:${t[1]}">${t[0]} · ${d3>0?"+":""}${fmt(d3,2)} pp en 3 meses</div>
      <div class="rg">${d1>0?"▲ +":"▼ "}${fmt(d1,2)} pp vs mes anterior${ia?` · ${u[1]-ia[1]>0?"+":""}${fmt(u[1]-ia[1],1)} pp i.a.`:""}</div></div>`;};
  const mx=M.familias?M.familias.reduce((a,b)=>b[1]>a[1]?b:a):null;
  document.getElementById("mocards").innerHTML=card("total","TOTAL SECTOR PRIVADO","#ffffff")+(M.familias?card("familias","FAMILIAS","#ff3b3b"):"")+(M.empresas?card("empresas","EMPRESAS","#3a8ee6"):"")+
    (mx?`<div style="--c:#777"><div class="nm">MÁXIMO FAMILIAS</div><div class="pc">${fmt(mx[1],2)} %</div><div class="rg">${mesCorto(mx[0])}</div></div>`:"");
  document.getElementById("nmo").textContent=`Porcentaje del crédito al sector privado en situación irregular (deudores en situación 3 a 6 de la Central de Deudores: más de 90 días de atraso o en gestión judicial). La tendencia compara el último dato con el de tres meses antes: sube o baja si cambió más de 0,15 pp. El BCRA publica el Informe sobre Bancos con unos dos meses de rezago${mesesE.length?`; los puntos punteados (${mesesE.map(mesCorto).join(", ")}) son estimaciones privadas cargadas en config.json (${E[mesesE[mesesE.length-1]].fuente||"estimación privada"}) y se reemplazan solas por el dato oficial`:""}. Fuente: BCRA, anexo del Informe sobre Bancos.`;
}
document.querySelectorAll("[data-mo]").forEach(b=>b.onclick=()=>{moAnios=+b.dataset.mo;document.querySelectorAll("[data-mo]").forEach(x=>x.setAttribute("aria-pressed",x===b));mora();});
setTimeout(mora,0);

// Brent y nafta
let c30, enVista="usd";
function energia(){
  const E=(D.historicos||{}).energia, panel=document.getElementById("pene");
  if(!E||!E.brent.length||!Object.keys(E.nafta.super||{}).length){panel.style.display="none";return;}
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11}, BL="#3a8ee6", AM="#ffb000", VE="#00d26a";
  const bmes={}; E.brent.forEach(([f,v])=>{(bmes[f.slice(0,7)]??=[]).push(v);}); const bm=k=>bmes[k]?bmes[k].reduce((a,b)=>a+b,0)/bmes[k].length:null;
  const S=E.nafta.super, P=E.nafta.premium, MEP=E.mep;
  const mesesN=Object.keys(S).sort(), uN=mesesN[mesesN.length-1], ia=`${+uN.slice(0,4)-1}${uN.slice(4)}`;
  const [fB,vB]=E.brent[E.brent.length-1];
  const usd=(o,k)=>o[k]&&MEP[k]?o[k]/MEP[k]:null, pc=(a,b)=>a!=null&&b?(a/b-1)*100:null, sg=v=>v==null?"s/d":`${v>0?"+":""}${fmt(v,0)} %`;
  const bAnio=E.brent.find(x=>x[0]>=`${+fB.slice(0,4)-1}${fB.slice(4)}`);
  document.getElementById("encards").innerHTML=
    `<div style="--c:${AM}"><div class="nm">SÚPER YPF CABA · ${mesCorto(uN)}</div><div class="pc">$ ${fmt(S[uN],0)}</div><div class="rg">USD ${fmt(usd(S,uN)||0,2)} al MEP · ${sg(pc(S[uN],S[ia]))} en pesos en 12 meses</div></div>`+
    `<div style="--c:${VE}"><div class="nm">PREMIUM YPF CABA · ${mesCorto(uN)}</div><div class="pc">$ ${fmt(P[uN],0)}</div><div class="rg">USD ${fmt(usd(P,uN)||0,2)} al MEP · ${sg(pc(P[uN],P[ia]))} en pesos en 12 meses</div></div>`+
    `<div style="--c:${BL}"><div class="nm">BRENT · ${dmy(fB)}</div><div class="pc">USD ${fmt(vB,1)}</div><div class="rg">${bAnio?sg(pc(vB,bAnio[1]))+" en 12 meses":""}</div></div>`+
    `<div style="--c:#777"><div class="nm">SÚPER EN USD VS ${mesCorto(ia).toUpperCase()}</div><div class="pc">${sg(pc(usd(S,uN),usd(S,ia)))}</div><div class="rg">Brent promedio: ${sg(pc(bm(uN),bm(ia)))}</div></div>`;
  c30?.destroy();
  const cv=document.getElementById("c30");
  if(enVista==="usd"){
    const L=mesesN.filter(k=>MEP[k]&&bm(k)!=null).slice(-24);
    const su=L.map(k=>usd(S,k)), pr=L.map(k=>usd(P,k)), br=L.map(k=>bm(k));
    const lab=[]; L.forEach((_,i)=>{lab.push([0,i,fmt(pr[i],2),VE]); lab.push([1,i,fmt(su[i],2),AM,false]); lab.push([2,i,fmt(br[i],0),BL,false]);});
    c30=new Chart(cv,{type:"line",data:{labels:L.map(mesCorto),datasets:[
        {label:"Premium (USD por litro)",data:pr,borderColor:VE,backgroundColor:VE,borderWidth:2.4,pointRadius:3.5,tension:0,yAxisID:"y"},
        {label:"Súper (USD por litro)",data:su,borderColor:AM,backgroundColor:AM,borderWidth:2.4,pointRadius:3.5,tension:0,yAxisID:"y"},
        {label:"Brent promedio del mes (USD/bbl, der.)",data:br,borderColor:BL,backgroundColor:BL,borderWidth:2,borderDash:[6,4],pointRadius:3,pointStyle:"rect",tension:0,yAxisID:"y2"}]},
      options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
        plugins:{legend:{labels:{color:m,boxWidth:12,font}},etiquetas:{lista:lab,simple:true},tooltip:{callbacks:{label:it=>it.datasetIndex===2?`Brent: USD ${fmt(it.raw,1)}`:`${it.dataset.label.split(" (")[0]}: USD ${fmt(it.raw,2)} por litro`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxRotation:45}},
          y:{grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v,2)},title:{display:true,text:"USD por litro (MEP)",color:m,font}},
          y2:{position:"right",grid:{display:false},suggestedMin:Math.min(...br)*0.6,ticks:{color:BL,font},title:{display:true,text:"Brent USD/bbl",color:BL,font}}}},plugins:[etiquetas]});
    document.getElementById("enet").textContent="Nafta en dólares vs Brent · mes a mes, últimos 2 años";
  } else if(enVista==="brent"){
    const B=E.brent, L=B.map(x=>x[0]), V=B.map(x=>x[1]), iU=V.length-1, iMx=V.indexOf(Math.max(...V)), iMn=V.indexOf(Math.min(...V));
    c30=new Chart(cv,{type:"line",data:{labels:L.map(f=>dmy(f).slice(0,5)+"/"+f.slice(2,4)),datasets:[{label:"Brent (USD/bbl)",data:V,borderColor:BL,backgroundColor:BL+"1f",fill:true,borderWidth:1.6,pointRadius:0,tension:0}]},
      options:{responsive:true,maintainAspectRatio:false,animation:false,interaction:{mode:"index",intersect:false},
        plugins:{legend:{display:false},etiquetas:{lista:[[0,iMx,"Máx. "+fmt(V[iMx],1),"#ff3b3b"],[0,iMn,"Mín. "+fmt(V[iMn],1),"#00d26a",false],[0,iU,"Hoy "+fmt(V[iU],1),"#ffffff"]]},tooltip:{callbacks:{label:it=>`USD ${fmt(it.raw,2)}`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:12,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font}}}},plugins:[etiquetas]});
    document.getElementById("enet").textContent="Petróleo Brent · diario, últimos 5 años (USD por barril)";
  } else {
    const desde=`${+uN.slice(0,4)-5}${uN.slice(4)}`, L=mesesN.filter(k=>k>=desde);
    c30=new Chart(cv,{type:"line",data:{labels:L.map(mesCorto),datasets:[
        {label:"Premium (Infinia)",data:L.map(k=>P[k]??null),borderColor:VE,backgroundColor:VE,borderWidth:2.2,pointRadius:2,tension:0},
        {label:"Súper",data:L.map(k=>S[k]??null),borderColor:AM,backgroundColor:AM,borderWidth:2.2,pointRadius:2,tension:0}]},
      options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
        plugins:{legend:{labels:{color:m,boxWidth:12,font}},etiquetas:{lista:[[0,L.length-1,"$ "+fmt(P[uN],0),VE],[1,L.length-1,"$ "+fmt(S[uN],0),AM,false]]},tooltip:{callbacks:{label:it=>`${it.dataset.label}: $ ${fmt(it.raw,0)}`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:14,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>"$ "+fmt(v)}}}},plugins:[etiquetas]});
    document.getElementById("enet").textContent="Nafta YPF en CABA · pesos por litro, mensual, últimos 5 años";
  }
  document.getElementById("nene").textContent=`Nafta: precio de YPF en CABA, promedio mensual (el mes en curso, precio vigente). En dólares: precio en pesos dividido por el dólar MEP promedio del mes. Brent: futuro ICE; en la vista mensual, promedio del mes (el mes en curso, parcial). Fuentes: Surtidores.com.ar, data912 (MEP con el AL30), Yahoo Finance.`;
}
document.querySelectorAll("[data-en]").forEach(b=>b.onclick=()=>{enVista=b.dataset.en;document.querySelectorAll("[data-en]").forEach(x=>x.setAttribute("aria-pressed",x===b));energia();});
setTimeout(energia,0);

// EMAE con cambios de gobierno
let c24;
function emae(){
  const E=(D.historicos||{}).emae||[], panel=document.getElementById("pemae");
  if(!E.length){panel.style.display="none";return;}
  const L=E.map(x=>x[0]), V=E.map(x=>x[1]), m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const hitos=[["2011-12","CFK2"],["2015-12","Macri"],["2019-12","AF"],["2023-12","Milei"]].map(([k,n])=>[L.indexOf(k),n]).filter(x=>x[0]>=0);
  const marc=V.map((v,i)=>hitos.some(h=>h[0]===i)?v:null);
  const ic=L.indexOf("2020-04"); const lab=hitos.map(([i,n])=>[1,i,n,"#8fd14f"]); if(ic>=0) lab.push([0,ic,"Covid",css("--muted"),false]);
  const iU=V.length-1; lab.push([0,iU,fmt(V[iU],1),"#3a8ee6"]);
  const iMx=V.indexOf(Math.max(...V)); if(iMx!==iU) lab.push([0,iMx,"Máx. "+fmt(V[iMx],1),"#3a8ee6"]);
  c24?.destroy();
  c24=new Chart(document.getElementById("c24"),{data:{labels:L.map(mesCorto),datasets:[
      {type:"line",label:"EMAE desestacionalizado",data:V,borderColor:"#3a8ee6",borderWidth:2.2,pointRadius:0,tension:.1},
      {type:"line",label:"Cambio de gobierno",data:marc,borderColor:"#8fd14f",backgroundColor:"#8fd14f",pointRadius:8,showLine:false}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},etiquetas:{lista:lab},tooltip:{callbacks:{label:it=>it.raw==null||it.datasetIndex===1?null:`EMAE: ${fmt(it.raw,1)}`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:16,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font}}}},plugins:[etiquetas]});
  const u=E[iU], a=E[iU-1], ia=E.find(x=>x[0]===`${+u[0].slice(0,4)-1}${u[0].slice(4)}`);
  document.getElementById("nemae").textContent=`Último dato: ${mesCorto(u[0])} ${fmt(u[1],1)} (${fmt((u[1]/a[1]-1)*100,1)} % contra el mes anterior${ia?`, ${fmt((u[1]/ia[1]-1)*100,1)} % contra un año antes`:""}). Máximo de la serie: ${fmt(V[iMx],1)} en ${mesCorto(L[iMx])}. Los puntos verdes marcan el inicio de cada gobierno. Fuente: INDEC (Estimador Mensual de Actividad Económica) vía datos.gob.ar.`;
}
setTimeout(emae,0);

// Balance comercial
let c25;
function comercio(){
  const C=(D.historicos||{}).comercio||[], panel=document.getElementById("pcom");
  if(!C.length){panel.style.display="none";return;}
  const L=C.map(x=>x[0]), X=C.map(x=>x[1]), M=C.map(x=>x[2]), m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const n=L.length-1, lab=[];
  const marca=(di,arr,col,ab)=>{const vs=arr.map((v,i)=>[v,i]); const mx=vs.slice(-12).reduce((a,b)=>b[0]>a[0]?b:a), mn=vs.slice(-12).reduce((a,b)=>b[0]<a[0]?b:a);
    [[arr[n],n],mx,mn].forEach(([v,i])=>{if(!lab.some(l=>l[0]===di&&l[1]===i)) lab.push([di,i,fmt(v,0),col,i===mn[1]&&i!==n?false:ab]);});};
  marca(0,X,"#3a8ee6",true); marca(1,M,"#5fd3e6",false);
  c25?.destroy();
  c25=new Chart(document.getElementById("c25"),{data:{labels:L.map(mesCorto),datasets:[
      {type:"line",label:"Exportaciones",data:X,borderColor:"#3a8ee6",borderWidth:2.5,pointRadius:0,tension:0},
      {type:"line",label:"Importaciones",data:M,borderColor:"#5fd3e6",borderWidth:2.5,pointRadius:0,tension:0},
      {type:"bar",label:"Saldo (der.)",data:X.map((x,i)=>x-M[i]),yAxisID:"y2",backgroundColor:X.map((x,i)=>x-M[i]>=0?"#00d26a40":"#ff3b3b40")}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},etiquetas:{lista:lab},tooltip:{callbacks:{label:it=>`${it.dataset.label}: USD ${fmt(it.raw,0)} M`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:14,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v)}},
        y2:{position:"right",grid:{display:false},suggestedMax:Math.max(...X.map((x,i)=>x-M[i]))*3,ticks:{color:"#00d26a",font,callback:v=>fmt(v)}}}},plugins:[etiquetas]});
  const k=(y,mm)=>`${y}-${String(mm).padStart(2,"0")}`, u=L[n], y=+u.slice(0,4), mo=+u.slice(5);
  const sum=(yy,i)=>C.filter(x=>x[0]>=k(yy,1)&&x[0]<=k(yy,mo)).reduce((a,x)=>a+x[i],0);
  const sal=X[n]-M[n], sy=sum(y,1)-sum(y,2), sy1=sum(y-1,1)-sum(y-1,2);
  const ia=C.find(x=>x[0]===k(y-1,mo));
  document.getElementById("comcards").innerHTML=
    `<div style="--c:#3a8ee6"><div class="nm">EXPORTACIONES · ${mesCorto(u)}</div><div class="pc">USD ${fmt(X[n],0)} M</div><div class="rg">${ia?`${fmt((X[n]/ia[1]-1)*100,1)} % i.a.`:""}</div></div>`+
    `<div style="--c:#5fd3e6"><div class="nm">IMPORTACIONES · ${mesCorto(u)}</div><div class="pc">USD ${fmt(M[n],0)} M</div><div class="rg">${ia?`${fmt((M[n]/ia[2]-1)*100,1)} % i.a.`:""}</div></div>`+
    `<div style="--c:${sal>=0?"#00d26a":"#ff3b3b"}"><div class="nm">SALDO DEL MES</div><div class="pc">USD ${fmt(sal,0)} M</div></div>`+
    `<div style="--c:${sy>=0?"#00d26a":"#ff3b3b"}"><div class="nm">SALDO ENE-${mesCorto(u).slice(0,3).toUpperCase()} ${y}</div><div class="pc">USD ${fmt(sy,0)} M</div><div class="rg">${y-1}: USD ${fmt(sy1,0)} M</div></div>`;
  document.getElementById("ncom").textContent=`Intercambio comercial argentino (INDEC), en millones de dólares corrientes. El INDEC publica cada mes hacia el día 20; datos.gob.ar suele cargarlo unas semanas después. Fuente: INDEC vía datos.gob.ar.`;
}
setTimeout(comercio,0);

// ITCRM diario con promedios y calculadora
let c33, itAnios="milei";
function itcrm(){
  const T=(D.historicos||{}).itcrm, panel=document.getElementById("pitc");
  if(!T||!T.serie.length){panel.style.display="none";return;}
  const ALL=[...T.serie,...T.estimado], m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const prom=a=>a.reduce((s,x)=>s+x[1],0)/a.length;
  const pH=prom(T.serie), gob=T.serie.filter(x=>x[0]>="2023-12-11"), pG=prom(gob);
  const u=ALL[ALL.length-1], esEst=T.estimado.length>0, ultO=T.serie[T.serie.length-1];
  const pct=T.serie.filter(x=>x[1]<=u[1]).length/T.serie.length*100;
  const desde=itAnios==="milei"?"2023-12-01":+itAnios?(()=>{const d=new Date(u[0]);d.setFullYear(d.getFullYear()-+itAnios);return d.toISOString().slice(0,10);})():"1997-01-01";
  const iAsun=S0=>S0.findIndex(x=>x[0]>="2023-12-11");
  const S=ALL.filter(x=>x[0]>=desde), L=S.map(x=>x[0]), nO=S.filter(x=>x[0]<=ultO[0]).length;
  const vs=(a,b)=>`${a>=b?"+":""}${fmt((a/b-1)*100,0)} %`;
  document.getElementById("itcards").innerHTML=
    `<div style="--c:#3a8ee6"><div class="nm">ITCRM · ${dmy(u[0])}${esEst?" (EST.)":""}</div><div class="pc">${fmt(u[1],1)}</div><div class="rg">${esEst?`oficial ${fmt(ultO[1],1)} al ${dmy(ultO[0])}`:"dato oficial"}</div></div>`+
    `<div style="--c:#ffb000"><div class="nm">VS PROMEDIO DESDE 1997</div><div class="pc">${vs(u[1],pH)}</div><div class="rg">promedio ${fmt(pH,1)} · dólar equivalente $ ${fmt(T.a3500*pH/u[1],0)}</div></div>`+
    `<div style="--c:#b388ff"><div class="nm">VS PROMEDIO GOBIERNO MILEI</div><div class="pc">${vs(u[1],pG)}</div><div class="rg">promedio ${fmt(pG,1)} · dólar equivalente $ ${fmt(T.a3500*pG/u[1],0)}</div></div>`+
    `<div style="--c:#777"><div class="nm">PERCENTIL DESDE 1997</div><div class="pc">${fmt(pct,0)}</div><div class="rg">más bajo = peso más apreciado</div></div>`;
  // calculadora
  const inp=document.getElementById("itdol"), res=document.getElementById("itres");
  if(!inp.value) inp.value=Math.round(T.a3500);
  const calc=()=>{const x=parseFloat(inp.value); if(!(x>0)){res.textContent="";return;}
    const it=u[1]*x/T.a3500, p=T.serie.filter(y=>y[1]<=it).length/T.serie.length*100;
    res.innerHTML=`→ ITCRM <b style="color:var(--amb)">${fmt(it,1)}</b> · ${vs(it,pH)} contra el promedio histórico · ${vs(it,pG)} contra el del gobierno · percentil ${fmt(p,0)} (hoy A3500 $ ${fmt(T.a3500,2)})`;};
  inp.oninput=calc; calc();
  c33?.destroy();
  c33=new Chart(document.getElementById("c33"),{type:"line",data:{labels:L.map(f=>dmy(f).slice(0,5)+"/"+f.slice(2,4)),datasets:[
      {label:"ITCRM (BCRA)",data:S.map((x,i)=>i<nO?x[1]:null),borderColor:"#3a8ee6",borderWidth:2,pointRadius:0,tension:0},
      {label:"Estimado (días sin dato oficial)",data:S.map((x,i)=>i>=nO-1?x[1]:null),borderColor:"#3a8ee6",borderDash:[3,3],borderWidth:2,pointRadius:0,tension:0},
      {label:`Promedio desde 1997 (${fmt(pH,1)})`,data:L.map(()=>pH),borderColor:"#ffb000",borderDash:[6,4],borderWidth:1.4,pointRadius:0},
      {label:`Promedio gobierno Milei (${fmt(pG,1)})`,data:L.map(()=>pG),borderColor:"#b388ff",borderDash:[6,4],borderWidth:1.4,pointRadius:0}]},
    options:{responsive:true,maintainAspectRatio:false,animation:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},lineasVert:{marcas:[[iAsun(S),"ASUME MILEI"]]},etiquetas:{lista:[[esEst?1:0,S.length-1,fmt(u[1],1),"#ffffff"]]},tooltip:{filter:it=>it.datasetIndex<2&&it.raw!=null,callbacks:{title:it=>dmy(L[it[0].dataIndex]),label:it=>`ITCRM${it.datasetIndex===1?" (est.)":""}: ${fmt(it.raw,1)}`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:12,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font}}}},plugins:[etiquetas,lineasVert]});
  document.getElementById("nitc").textContent=`Índice de tipo de cambio real multilateral del BCRA (base 17-12-2015 = 100): más alto, peso más depreciado; más bajo, peso más apreciado. El BCRA lo publica con unas dos semanas de rezago; los días posteriores (línea punteada) se estiman con el A3500, las monedas de los principales socios (Banco Central Europeo) ponderadas como en el índice y la diferencia entre la inflación argentina del último mes y la de los socios. La calculadora mantiene fijos los precios y las demás monedas de hoy. Fuentes: BCRA, Banco Central Europeo.`;
}
document.querySelectorAll("[data-it]").forEach(b=>b.onclick=()=>{itAnios=b.dataset.it;document.querySelectorAll("[data-it]").forEach(x=>x.setAttribute("aria-pressed",x===b));itcrm();});
setTimeout(itcrm,0);

// Rendimientos del año
let c34;
function rendimientos(){
  const R=D.rendimientos, panel=document.getElementById("prend");
  if(!R||!R.activos||!R.activos.length){panel.style.display="none";return;}
  const A=R.activos, I=R.inflacion, inf=I?I.estimada:null, m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const col=v=>v<0?"#ff3b3b":inf!=null&&v>=inf?"#00d26a":"#3a8ee6";
  c34?.destroy();
  c34=new Chart(document.getElementById("c34"),{data:{labels:A.map(x=>x.activo),datasets:[
      {type:"bar",label:"Rendimiento en pesos",data:A.map(x=>x.rend),backgroundColor:A.map(x=>col(x.rend)),order:2},
      ...(inf!=null?[{type:"line",label:`Inflación estimada a hoy (${fmt(inf,1)} %)`,data:A.map(()=>inf),borderColor:"#ff3b3b",borderDash:[8,5],borderWidth:2.5,pointRadius:0,order:1}]:[])]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{labels:{color:m,boxWidth:12,font}},
      etiquetas:{lista:A.map((x,i)=>[0,i,(x.rend>0?"+":"")+fmt(x.rend,1)+"%",x.rend<0?"#ff3b3b":"#dddddd",x.rend>=0]),simple:true},
      tooltip:{callbacks:{label:it=>it.datasetIndex===0?`${fmt(it.raw,1)} % en pesos${inf!=null?` · real: ${fmt(((1+it.raw/100)/(1+inf/100)-1)*100,1)} %`:""}`:it.dataset.label}}},
      scales:{x:{grid:{display:false},ticks:{color:"#ddd",font,maxRotation:0,autoSkip:false}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>v+" %"}}}},plugins:[etiquetas]});
  const gan=A.filter(x=>inf!=null&&x.rend>=inf).map(x=>x.activo);
  document.getElementById("rendt").textContent=`Rendimientos ${R.desde.slice(0,4)==="2025"?"2026":+R.desde.slice(0,4)+1} en pesos (desde el ${dmy(R.desde)})`;
  document.getElementById("nrend").textContent=`Variación en pesos desde el último cierre del año anterior. Verde: le ganó a la inflación; azul: positivo pero debajo de la inflación; rojo: negativo. ${I?`Inflación: ${fmt(I.oficial,1)} % oficial hasta ${mesCorto(I.hasta)} y ${fmt(I.estimada,1)} % estimada a hoy (el mes en curso, proporcional a la inflación del último mes). `:""}${gan.length?`Le ganan a la inflación: ${gan.join(", ")}. `:""}Bonos GD30 y AL30 con cupones y amortizaciones cobrados; S&P 500 y Bitcoin pasados a pesos al MEP; plazo fijo renovando a la tasa promedio a 30 días; UVA más 1 % anual. Fuentes: data912, Yahoo Finance, BCRA, ArgentinaDatos, DolarAPI, INDEC.`;
}
setTimeout(rendimientos,0);

// Big Mac
let c27, bmVista="sel";
const BM_SEL=["CHE","URY","NOR","GBR","SWE","EUZ","DNK","TUR","MEX","USA","ARG","CHL","BRA","CHN","KOR","JPN","IND"];
function bigmac(){
  const B=(D.historicos||{}).bigmac, panel=document.getElementById("pbm");
  if(!B||!B.ranking.length){panel.style.display="none";return;}
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const MES=["enero","febrero","marzo","abril","mayo","junio","julio","agosto","septiembre","octubre","noviembre","diciembre"];
  const fe=`${MES[+B.fecha.slice(5,7)-1]} de ${B.fecha.slice(0,4)}`;
  const R=B.ranking, ar=R.find(x=>x[2]==="ARG"), us=R.find(x=>x[2]==="USA"), pos=R.findIndex(x=>x[2]==="ARG")+1;
  const X=(D.dolar||{}).brechas||{}, mep=(X.mep||[]).slice(-1)[0], may=((D.dolar||{}).mayorista||[]).slice(-1)[0];
  document.getElementById("bmcards").innerHTML=
    `<div style="--c:#ff3b3b"><div class="nm">ARGENTINA · ${fe.toUpperCase()}</div><div class="pc">USD ${fmt(ar[1],2)}</div><div class="rg">$ ${fmt(B.arg_local,0)} a $ ${fmt(B.arg_tc,0)} por dólar</div></div>`+
    `<div style="--c:#ffb000"><div class="nm">CONTRA EE.UU.</div><div class="pc">${ar[1]>=us[1]?"+":""}${fmt((ar[1]/us[1]-1)*100,0)} %</div><div class="rg">EE.UU.: USD ${fmt(us[1],2)} · ${ar[1]<us[1]?"Argentina más barata":"Argentina más cara"}</div></div>`+
    `<div style="--c:#3a8ee6"><div class="nm">PUESTO</div><div class="pc">${pos} de ${R.length}</div><div class="rg">del más caro al más barato</div></div>`+
    (mep?`<div style="--c:#777"><div class="nm">A DÓLAR MEP DE HOY</div><div class="pc">USD ${fmt(B.arg_local/mep.precio,2)}</div><div class="rg">mismo precio en pesos a $ ${fmt(mep.precio,0)} (sin ajustar por inflación)</div></div>`:"");
  c27?.destroy();
  const box=document.getElementById("bmbox");
  if(bmVista==="hist"){
    box.style.height="380px";
    const NOM={ARG:"Argentina",USA:"Estados Unidos",URY:"Uruguay",EUZ:"Zona euro",BRA:"Brasil",CHL:"Chile"}, COL={ARG:"#3a8ee6",USA:"#ffb000",URY:"#00d26a",EUZ:"#ff3b3b",BRA:"#b388ff",CHL:"#5fd3e6"};
    const fechas=[...new Set(Object.values(B.hist).flatMap(a=>a.map(x=>x[0])))].sort();
    c27=new Chart(document.getElementById("c27"),{type:"line",data:{labels:fechas.map(f=>f.slice(0,7)),datasets:Object.keys(NOM).filter(k=>B.hist[k]).map(k=>{const mp=Object.fromEntries(B.hist[k]);
        return {label:NOM[k],data:fechas.map(f=>mp[f]??null),spanGaps:true,borderColor:COL[k],borderWidth:k==="ARG"?3.5:2,pointRadius:0,tension:.15,hidden:k==="BRA"||k==="CHL"};})},
      options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
        plugins:{legend:{labels:{color:m,boxWidth:12,font}},tooltip:{callbacks:{label:it=>it.raw==null?null:`${it.dataset.label}: USD ${fmt(it.raw,2)}`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:14,maxRotation:0,callback:function(v){const l=this.getLabelForValue(v);return l.slice(0,4);}}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>"USD "+fmt(v)}}}}});
    document.getElementById("bmt").textContent="Precio del Big Mac en dólares: evolución";
  } else {
    const L=bmVista==="sel"?R.filter(x=>BM_SEL.includes(x[2])):R;
    box.style.height=Math.max(380,L.length*22+60)+"px";
    c27=new Chart(document.getElementById("c27"),{type:"bar",data:{labels:L.map(x=>x[0]),datasets:[{label:"USD",data:L.map(x=>x[1]),
        backgroundColor:L.map(x=>x[2]==="ARG"?"#ff3b3b":x[2]==="USA"?"#ffb000":"#3a8ee6")}]},
      options:{indexAxis:"y",responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},
        etiquetas:{lista:L.map((x,i)=>[0,i,fmt(x[1],2),"#dddddd"])},tooltip:{callbacks:{label:it=>`USD ${fmt(it.raw,2)}`}}},
        scales:{x:{beginAtZero:true,grid:{color:g},ticks:{color:m,font}},y:{grid:{display:false},ticks:{color:m,font,autoSkip:false}}}},plugins:[etiquetasBarra]});
    document.getElementById("bmt").textContent=`Precio del Big Mac en dólares · última observación: ${fe}`;
  }
  document.getElementById("nbm").textContent=`Precio local del Big Mac convertido a dólares al tipo de cambio del momento del relevamiento. Es una forma sencilla de comparar si un país está caro o barato en dólares. The Economist lo releva dos veces por año (enero y julio) y el tablero toma la edición nueva sola. Fuente: The Economist, Big Mac index (datos abiertos en GitHub).`;
}
// etiqueta al final de cada barra horizontal
const etiquetasBarra={id:"etiquetasBarra",afterDatasetsDraw(ch,_,o){const L=ch.options.plugins.etiquetas&&ch.options.plugins.etiquetas.lista; if(!L) return; const {ctx}=ch; ctx.save(); ctx.font='11px "IBM Plex Mono",monospace'; ctx.fillStyle="#ddd"; ctx.textBaseline="middle";
  L.forEach(([di,pi,txt])=>{const pt=ch.getDatasetMeta(di).data[pi]; if(pt) ctx.fillText(txt,pt.x+4,pt.y);}); ctx.restore();}};
document.querySelectorAll("[data-bm]").forEach(b=>b.onclick=()=>{bmVista=b.dataset.bm;document.querySelectorAll("[data-bm]").forEach(x=>x.setAttribute("aria-pressed",x===b));bigmac();});
setTimeout(bigmac,0);

// Base monetaria amplia real
let c35;
function bmaReal(){
  const B=(D.historicos||{}).bma, panel=document.getElementById("pbma");
  if(!B||!B.amplia||!B.amplia.length){panel.style.display="none";return;}
  const L=B.amplia.map(x=>x[0]), V=B.amplia.map(x=>x[1]), LF=Object.fromEntries(B.lefi), m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const iU=V.length-1, iMx=V.indexOf(Math.max(...V)), i23=L.indexOf("2023-11");
  c35?.destroy();
  c35=new Chart(document.getElementById("c35"),{type:"line",data:{labels:L.map(mesCorto),datasets:[
      {label:"Base monetaria amplia real",data:V,borderColor:"#3a8ee6",borderWidth:2.2,pointRadius:0,tension:.15},
      {label:"Incluyendo LEFI",data:L.map(k=>LF[k]??null),borderColor:"#5fd3e6",borderDash:[4,3],borderWidth:1.8,pointRadius:0,tension:.15},
      {label:"Nov-23 = 100",data:L.map(()=>100),borderColor:"#ffb000",borderDash:[6,4],borderWidth:1.2,pointRadius:0}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},lineasVert:{marcas:PRESIDENTES.map(([k,n])=>[L.indexOf(k),n])},
        etiquetas:{lista:[[0,iU,`${mesCorto(L[iU])}: ${fmt(V[iU],0)}`,"#ffffff"],[0,iMx,`Máx. ${fmt(V[iMx],0)}`,"#3a8ee6"]]},
        tooltip:{filter:it=>it.datasetIndex<2&&it.raw!=null,callbacks:{label:it=>`${it.dataset.label}: ${fmt(it.raw,1)}`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:14,maxRotation:0}},y:{beginAtZero:true,grid:{color:g},ticks:{color:m,font}}}},plugins:[etiquetas,lineasVert]});
  const a=V[iU-12]!=null?V[iU-12]:null;
  document.getElementById("nbma").textContent=`Base monetaria + LEBAC/NOBAC + LELIQ + pases pasivos del BCRA, promedio mensual, deflactada por inflación (IPC del INDEC; IPC de San Luis entre 2007 y 2016; el mes en curso, con la última inflación publicada). Índice noviembre 2023 = 100. Último: ${fmt(V[iU],1)} en ${mesCorto(L[iU])} (mes en curso, promedio hasta ${B.ultimo_dia?dmy(B.ultimo_dia):"hoy"})${a!=null?`; hace un año: ${fmt(a,1)}`:""}. La línea punteada suma las LEFI (2024-2025). Se actualiza con cada dato diario del BCRA. Fuente: BCRA, API de estadísticas monetarias.`;
}
setTimeout(bmaReal,0);

// Paneles de actividad, precios y fiscal (series oficiales, se actualizan solas)
const graf={};
function nuevo(id,cfg){graf[id]?.destroy(); cfg.options.layout={padding:{top:24,right:48,bottom:4}}; graf[id]=new Chart(document.getElementById(id),cfg);}
function txt(pid,t,n){document.getElementById(pid+"t").textContent=t; document.getElementById(pid+"n").textContent=n;}
function panelesExtra(){
  const H=D.historicos||{}, m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const ocultar=id=>document.getElementById(id).style.display="none";
  // 1) Actividad por sectores
  if(H.sectores){const COL={"Agro":"#3a8ee6","Industria":"#ff66c4","Comercio":"#00d26a","Energía y minería":"#b388ff","Construcción":"#ff9a3c"};
    const L=H.sectores.Agro.map(x=>x[0]); const lab=[];
    const ds=Object.entries(H.sectores).map(([n,v],i)=>{lab.push([i,v.length-1,fmt(v[v.length-1][1],0),COL[n]]); return {label:n,data:v.map(x=>x[1]),borderColor:COL[n],borderWidth:2.4,pointRadius:0,tension:.2};});
    nuevo("c37",{type:"line",data:{labels:L.map(mesCorto),datasets:[...ds,{label:"_100",data:L.map(()=>100),borderColor:"#777",borderWidth:1,pointRadius:0}]},
      options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},plugins:{legend:{labels:{color:m,boxWidth:12,font,filter:it=>!it.text.startsWith("_")}},etiquetas:{lista:lab,simple:true},
        tooltip:{filter:it=>it.datasetIndex<5,callbacks:{label:it=>`${it.dataset.label}: ${fmt(it.raw,1)}`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:14,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font}}}},plugins:[etiquetas]});
    txt("psec",`Actividad económica por sectores (desestacionalizada, nov-23 = 100) · hasta ${mesCorto(L[L.length-1])}`,`EMAE del INDEC por sector, desestacionalizado por el tablero (razón a la media móvil de 12 meses), con base 100 en noviembre de 2023. Energía y minería = explotación de minas y canteras. Arriba de 100: produce más que al inicio del gobierno. Fuente: INDEC vía datos.gob.ar.`);
  } else ocultar("psec");
  // 2) Consumo privado
  if(H.consumo){const C=H.consumo, V=C.map(x=>x[1]), iU=V.length-1, iMx=V.indexOf(Math.max(...V)), iMn=V.indexOf(Math.min(...V.slice(C.findIndex(x=>x[2]>="2023-10"))));
    nuevo("c38",{type:"line",data:{labels:C.map(x=>x[0]),datasets:[{label:"Consumo privado (I-17 = 100)",data:V,borderColor:"#b388ff",borderWidth:2.6,pointRadius:2,tension:.2}]},
      options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},etiquetas:{lista:[[0,iU,`${C[iU][0]}: ${fmt(V[iU],1)}`,"#b388ff"],[0,iMx,`Máx. ${C[iMx][0]}`,"#00d26a"],[0,iMn,`Mín. ${C[iMn][0]}`,"#ff3b3b",false]]},tooltip:{callbacks:{label:it=>fmt(it.raw,1)}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxRotation:90}},y:{grid:{color:g},ticks:{color:m,font}}}},plugins:[etiquetas]});
    txt("pcons","Consumo privado (desestacionalizado, I-17 = 100)",`Consumo privado trimestral en pesos constantes del INDEC (cuentas nacionales), desestacionalizado por el tablero. Último: ${C[iU][0]}, ${fmt(V[iU],1)}. Se actualiza con cada informe de avance del nivel de actividad. Fuente: INDEC vía datos.gob.ar.`);
  } else ocultar("pcons");
  // 3) Crecimiento del PBI
  if(H.pbi){const P=H.pbi.filter(x=>+x[0]>=2015), u=P[P.length-1];
    nuevo("c39",{type:"bar",data:{labels:P.map(x=>x[2]<12?`${x[0]}*`:x[0]),datasets:[{data:P.map(x=>x[1]),backgroundColor:P.map(x=>x[2]<12?"#3a8ee6":x[1]>=0?"#c9b38a":"#c9b38a")}]},
      options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},etiquetas:{lista:P.map((x,i)=>[0,i,(x[1]>0?"+":"")+fmt(x[1],1)+"%","#ddd",x[1]>=0]),simple:true},tooltip:{callbacks:{label:it=>`${fmt(it.raw,1)} %`}}},
        scales:{x:{grid:{display:false},ticks:{color:"#ddd",font}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>v+" %"}}}},plugins:[etiquetas]});
    txt("ppbi","Crecimiento de la actividad (variación anual en %)",`Variación del promedio anual del EMAE desestacionalizado del INDEC, que anticipa el PBI. * ${u[0]}: primeros ${u[2]} meses contra los mismos meses del año anterior (en azul). Fuente: INDEC vía datos.gob.ar.`);
  } else ocultar("ppbi");
  // 4) Balanza energética
  if(H.energia_bal){const B=H.energia_bal, V=B.map(x=>x[1]), iU=V.length-1, iMn=V.indexOf(Math.min(...V));
    nuevo("c40",{type:"line",data:{labels:B.map(x=>mesCorto(x[0])),datasets:[{label:"Saldo energético 12 meses",data:V,borderColor:"#1aa3b5",borderWidth:2.6,pointRadius:0,tension:.2,fill:{target:"origin",above:"#1aa3b522",below:"#ff3b3b22"}}]},
      options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},etiquetas:{lista:[[0,iU,"USD "+fmt(V[iU],0)+" M","#1aa3b5"],[0,iMn,"USD "+fmt(V[iMn],0)+" M","#ff3b3b",false]]},tooltip:{callbacks:{label:it=>`USD ${fmt(it.raw,0)} M`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:14,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v,0)}}}},plugins:[etiquetas]});
    txt("pbal",`Balanza comercial energética (suma de 12 meses, millones de USD) · a ${mesCorto(B[iU][0])}`,`Exportaciones de combustibles y energía menos importaciones de combustibles y lubricantes (INDEC, intercambio comercial). Récord actual: USD ${fmt(V[iU],0)} M en 12 meses; mínimo USD ${fmt(V[iMn],0)} M en ${mesCorto(B[iMn][0])}. Fuente: INDEC vía datos.gob.ar.`);
  } else ocultar("pbal");
  // 5) Ratio precios regulados / IPC, con proyección de cuándo vuelve a jun-19 = 1
  if(H.regulados){const R=H.regulados, V=R.map(x=>x[1]), iU=V.length-1,
      iMx=V.indexOf(Math.max(...V)), iMn=V.indexOf(Math.min(...V));
    const sumaMes=(k,n)=>{let [y,m]=k.split("-").map(Number); m+=n; y+=Math.floor((m-1)/12); m=((m-1)%12+12)%12+1; return `${y}-${String(m).padStart(2,"0")}`;};
    // ritmo mensual promedio del ratio en los últimos n meses y meses que faltan para llegar a 1 a ese ritmo
    const ritmo=n=>iU>=n?Math.pow(V[iU]/V[iU-n],1/n)-1:null;
    const faltan=g=>g>0&&V[iU]<1?Math.ceil(Math.log(1/V[iU])/Math.log(1+g)):null;
    const esc=[[6,ritmo(6)],[12,ritmo(12)],[24,ritmo(24)]].map(([n,g])=>({n,g,m:faltan(g)}));
    const base=esc[1], llega=base.m&&base.m<=72?sumaMes(R[iU][0],base.m):null;
    const keys=R.map(x=>x[0].slice(0,7)); let proy=null;
    if(llega){for(let i=1;i<=base.m;i++) keys.push(sumaMes(R[iU][0],i));
      proy=keys.map((k,i)=>i<iU?null:Math.min(1,V[iU]*Math.pow(1+base.g,i-iU)));}
    const lab=[[0,iMx,`${mesCorto(R[iMx][0])}: ${fmt(V[iMx],2)}`,"#9ad"],[0,iMn,`${mesCorto(R[iMn][0])}: ${fmt(V[iMn],2)}`,"#ff3b3b",false],[0,iU,fmt(V[iU],2),"#5fb3ff",false]];
    if(llega) lab.push([2,keys.length-1,`≈ ${mesCorto(llega)}`,"#ffb000"]);
    nuevo("c41",{type:"line",data:{labels:keys.map(mesCorto),datasets:[
        {label:"Regulados / IPC",data:V,borderColor:"#5fb3ff",borderWidth:2.8,pointRadius:0,tension:.2},
        {label:"Nivel de jun-19",data:keys.map(()=>1),borderColor:"#777",borderDash:[5,4],borderWidth:1.2,pointRadius:0},
        ...(proy?[{label:"Proyección al ritmo de los últimos 12 meses",data:proy,borderColor:"#ffb000",borderDash:[6,4],borderWidth:2,pointRadius:0}]:[])]},
      options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},etiquetas:{lista:lab},
          lineasVert:{marcas:PRESIDENTES.map(([k,n])=>[keys.indexOf(k),n]).filter(x=>x[0]>0)},
          tooltip:{filter:it=>it.raw!=null,callbacks:{label:it=>it.datasetIndex===1?"Nivel de jun-19: 1,00":`${it.datasetIndex===2?"Proyección":"Regulados / IPC"}: ${fmt(it.raw,3)}`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:innerWidth<700?5:12,maxRotation:0}},
          y:{grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v,2)}}}},plugins:[etiquetas,lineasVert]});
    const falta=(1/V[iU]-1)*100;
    const txtEsc=esc.filter(e=>e.m).map(e=>`al ritmo de los últimos ${e.n} meses (${fmt(e.g*100,2)} % por mes) llegaría en ${mesCorto(sumaMes(R[iU][0],e.m))}`).join("; ");
    txt("preg",`Ratio precios regulados / IPC (jun-19 = 1) · a ${mesCorto(R[iU][0])}${llega?` · recomposición ≈ ${mesCorto(llega)}`:""}`,`Precios regulados (tarifas de luz, gas y agua, transporte, combustibles, prepagas, educación, telefonía, etc.) divididos por el IPC general, ambos nacionales. Por debajo de 1 están atrasados respecto de junio 2019. Mínimo: ${fmt(V[iMn],2)} en ${mesCorto(R[iMn][0])}; hoy ${fmt(V[iU],2)}: ${falta>0?`les falta subir ${fmt(falta,1)} % por encima de la inflación para volver al nivel de jun-19`:`ya están por encima del nivel de jun-19`}. ${txtEsc?`Proyección (línea ámbar, supone que el ratio sigue subiendo al ritmo reciente; no es un pronóstico oficial): ${txtEsc}.`:""} Fuente: INDEC vía datos.gob.ar.`);
  } else ocultar("preg");
  // 5b) Autos: adquisición de vehículos / IPC general (GBA), jun-19 = 100
  if(H.vehiculos){const R=H.vehiculos, V=R.map(x=>x[1]), iU=V.length-1, iMx=V.indexOf(Math.max(...V)), iMn=V.indexOf(Math.min(...V));
    const keys=R.map(x=>x[0]), i19=keys.indexOf("2019-06");
    const lab=[[0,iMx,`Máx. ${mesCorto(R[iMx][0])}: ${fmt(V[iMx],1)}`,"#9ad",false],[0,iU,`${mesCorto(R[iU][0])}: ${fmt(V[iU],1)}`,"#5fb3ff",false]];
    if(i19>=0) lab.push([0,i19,"jun-19: 100","#aaa",false]);
    nuevo("c55",{type:"line",data:{labels:keys.map(mesCorto),datasets:[
        {label:"Autos / IPC",data:V,borderColor:"#5fb3ff",borderWidth:2.6,pointRadius:0,tension:.2},
        {label:"Nivel de jun-19",data:keys.map(()=>100),borderColor:"#777",borderDash:[5,4],borderWidth:1.2,pointRadius:0}]},
      options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},etiquetas:{lista:lab},
          lineasVert:{marcas:PRESIDENTES.map(([k,n])=>[keys.indexOf(k),n]).filter(x=>x[0]>0)},
          tooltip:{callbacks:{label:it=>it.datasetIndex?"Nivel de jun-19: 100":`Autos / IPC: ${fmt(it.raw,1)}`}}},
        scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:innerWidth<700?5:12,maxRotation:0}},
          y:{grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v,0)}}}},plugins:[etiquetas,lineasVert]});
    const d=V[iU]-100, dMx=(V[iU]/V[iMx]-1)*100;
    txt("pveh",`Autos: ${d>=0?`${fmt(d,1)} % más caros`:`${fmt(-d,1)} % más baratos`} que en jun-19 frente al resto de los precios · ${mesCorto(R[iU][0])}`,
      `Índice de "Adquisición de vehículos" (autos 0 km y usados) dividido por el nivel general del IPC, región GBA del INDEC; junio 2019 = 100. Arriba de 100, los autos se encarecieron más que el resto de la canasta. Máximo: ${fmt(V[iMx],1)} en ${mesCorto(R[iMx][0])}; desde ahí bajaron ${fmt(-dMx,1)} % en términos reales. Mínimo de la serie: ${fmt(V[iMn],1)} en ${mesCorto(R[iMn][0])}. La serie del INDEC arranca en dic-16; la del IPC de la Ciudad (IDECBA) da valores parecidos pero no idénticos. Fuente: INDEC, serie_ipc_aperturas.`);
  } else ocultar("pveh");
  // 6) Resultado fiscal
  if(H.fiscal&&H.fiscal.anual.length){const A=[...H.fiscal.anual], mv=H.fiscal.movil; if(mv) A.push([`12m a ${mesCorto(mv[0])}`,mv[1],mv[2]]);
    nuevo("c42",{type:"bar",data:{labels:A.map(x=>x[0]),datasets:[
        {label:"Resultado financiero (con intereses)",data:A.map(x=>x[1]),backgroundColor:A.map(x=>x[1]>=0?"#b388ff":"#ffb000")},
        {label:"Resultado primario (sin intereses)",data:A.map(x=>x[2]),backgroundColor:A.map(x=>x[2]>=0?"#b388ff66":"#ffb00066")}]},
      options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{labels:{color:m,boxWidth:12,font}},etiquetas:{lista:A.map((x,i)=>[0,i,fmt(x[1],1),"#ddd",x[1]>=0]),simple:true},tooltip:{callbacks:{label:it=>`${it.dataset.label}: ${fmt(it.raw,2)} % del PBI`}}},
        scales:{x:{grid:{display:false},ticks:{color:"#ddd",font}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>v+" %"}}}},plugins:[etiquetas]});
    txt("pfis","Resultado fiscal del Sector Público Nacional (% del PBI)",`Resultado financiero (después de pagar intereses de la deuda) y primario del Sector Público Nacional no financiero, base caja, sobre el PBI nominal. La última barra es la suma de los últimos 12 meses contra el PBI de los últimos 4 trimestres publicados. Fuentes: Ministerio de Economía (IMIG) e INDEC vía datos.gob.ar.`);
  } else ocultar("pfis");
}
setTimeout(panelesExtra,0);

// Crecimiento por sector y empleo
const etiqSE={id:"etiqSE",afterDatasetsDraw(ch,_,o){const L=o&&o.lista; if(!L) return; const {ctx}=ch, x0=ch.scales.x.getPixelForValue(0); ctx.save(); ctx.font='11px "IBM Plex Mono",monospace'; ctx.textBaseline="middle"; ctx.textAlign="left"; ctx.fillStyle="#ddd";
  L.forEach((t,i)=>{const pt=ch.getDatasetMeta(0).data[i]; if(pt) ctx.fillText(t,Math.max(pt.x,x0)+6,pt.y);}); ctx.restore();}};
function sectorEmpleo(){
  const E=(D.historicos||{}).sec_empleo, panel=document.getElementById("psemp");
  if(!E||!E.filas||!E.filas.length){panel.style.display="none";return;}
  const F=E.filas, m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const col=v=>v>1?"#00d26a":v<-1?"#ff3b3b":"#ffb000", tope=16;
  const MES=["ene","feb","mar","abr","may","jun","jul","ago","sep","oct","nov","dic"], hasta=MES[+E.hasta.slice(5)-1], anio=E.hasta.slice(0,4);
  const tri=["I","II","III","IV"][(+E.trimestre.slice(5)-1)/3|0]+" trimestre "+E.trimestre.slice(0,4);
  const etiq=F.map(f=>`${f.g>0?"+":""}${fmt(f.g,1)} %${f.g>tope?" ►":""}  ·  ${fmt(f.emp/1000,2)} M de puestos (${fmt(f.sh,1)} %) · empleo ${f.demp>0?"+":""}${fmt(f.demp,1)} % i.a.`);
  nuevo("c43",{type:"bar",data:{labels:F.map(f=>f.s),datasets:[{data:F.map(f=>Math.max(Math.min(f.g,tope),-tope)),backgroundColor:F.map(f=>col(f.g)),barPercentage:.75}]},
    options:{indexAxis:"y",responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},etiqSE:{lista:etiq},tooltip:{callbacks:{label:it=>etiq[it.dataIndex]}}},
      scales:{x:{min:-5,max:45,grid:{color:g},ticks:{color:m,font,stepSize:5,callback:v=>v<=tope?v+" %":""}},y:{grid:{display:false},ticks:{color:"#ddd",font,autoSkip:false}}}},plugins:[etiqSE]});
  const cat=(fn)=>F.filter(fn).reduce((a,f)=>a+f.sh,0), crec=cat(f=>f.g>1), est=cat(f=>f.g>=-1&&f.g<=1), cae=cat(f=>f.g<-1);
  const pond=F.reduce((a,f)=>a+f.g*f.sh,0)/100;
  document.getElementById("psempc").innerHTML=
    `<div style="--c:#00d26a"><div class="nm">SECTORES QUE CRECEN (+1 %)</div><div class="pc">${fmt(crec,0)} %</div><div class="rg">del empleo</div></div>`+
    `<div style="--c:#ffb000"><div class="nm">ESTABLES (±1 %)</div><div class="pc">${fmt(est,0)} %</div><div class="rg">del empleo</div></div>`+
    `<div style="--c:#ff3b3b"><div class="nm">SECTORES QUE CAEN (−1 %)</div><div class="pc">${fmt(cae,0)} %</div><div class="rg">del empleo</div></div>`+
    `<div style="--c:#3a8ee6"><div class="nm">CRECIMIENTO PONDERADO POR EMPLEO</div><div class="pc">${pond>0?"+":""}${fmt(pond,1)} %</div><div class="rg">el sector del trabajador promedio</div></div>`;
  document.getElementById("psempt").textContent=`Crecimiento por sector (ene-${hasta} ${anio} vs ${+anio-1}) y cuánta gente trabaja en cada uno`;
  document.getElementById("psempn").textContent=`Barras: variación de la actividad de cada sector (EMAE del INDEC, serie original), acumulada de enero a ${hasta} contra el mismo período del año anterior; ► indica que la barra está recortada. Al lado: puestos de trabajo totales del sector (asalariados registrados, no registrados y no asalariados) y su variación interanual, de la Cuenta de generación del ingreso del INDEC (${tri}). El crecimiento ponderado por empleo muestra cómo le fue al sector donde trabaja el argentino promedio. No incluye servicio doméstico ni otros servicios comunitarios. Se actualiza solo: actividad cada mes, empleo cada trimestre. Fuente: INDEC vía datos.gob.ar.`;
}


// Monitor sectorial del EMAE
function monitorSectorial(){
  const M=(D.historicos||{}).monitor, panel=document.getElementById("pmon");
  if(!M||!M.filas||!M.filas.length){panel.style.display="none";return;}
  const MES=["ene","feb","mar","abr","may","jun","jul","ago","sep","oct","nov","dic"], mes=+M.hasta.slice(5), y=M.hasta.slice(0,4), ya=+y-1;
  const ini=MES[(mes-6+12)%12];
  const EST={crece:["EN CRECIMIENTO","#00d26a"],estanca:["ESTANCADO","#ffb000"],cae:["EN CAÍDA","#ff3b3b"]};
  const celda=(v,esc,d=1)=>{const a=Math.min(Math.abs(v)/esc,1), c=v>0?`rgba(0,210,106,${.15+.65*a})`:v<0?`rgba(255,59,59,${.15+.65*a})`:"rgba(255,176,0,.25)";
    return `<td class="c"><span style="background:${c}">${v>0?"+":""}${fmt(v,d)}%</span></td>`;};
  const fila=f=>`<tr><td class="t">${f.s}${f.aprox?"*":""}</td><td class="pc">${fmt(f.peso,1)}%</td>${celda(f.ia,10)}${celda(f.ac,10)}${celda(f.tr,1,2)}<td style="text-align:center"><span class="tag" style="background:${EST[f.est][1]}">${EST[f.est][0]}</span></td></tr>`;
  document.getElementById("tmon").innerHTML=`<thead><tr><th>Sector</th><th>Peso en el EMAE</th><th style="text-align:center">Interanual<br><small>${MES[mes-1]}-${y.slice(2)} vs ${MES[mes-1]}-${String(ya).slice(2)}</small></th><th style="text-align:center">Acum. ${y}<br><small>ene-${MES[mes-1]} vs ${ya}</small></th><th style="text-align:center">Tendencia<br><small>prom. últ. 6 meses</small></th><th style="text-align:center">Estado</th></tr></thead><tbody>`+
    M.filas.map(fila).join("")+`<tr class="tot"><td class="t" style="color:#fff">EMAE total (INDEC)</td><td class="pc">100,0%</td>${celda(M.total.ia,10)}${celda(M.total.ac,10)}${celda(M.total.tr,1,2)}<td style="text-align:center"><span class="tag" style="background:${EST[M.total.est][1]}">${EST[M.total.est][0]}</span></td></tr></tbody>`;
  const grupo=k=>{const g=M.filas.filter(f=>f.est===k); return [g.reduce((a,f)=>a+f.peso,0),g.length];};
  document.getElementById("pmonc").innerHTML=["crece","estanca","cae"].map(k=>{const [p,n]=grupo(k);
    return `<div style="--c:${EST[k][1]}"><div class="nm">${EST[k][0]}</div><div class="pc">${fmt(p,1)} %</div><div class="rg">del EMAE · ${n} de ${M.filas.length} sectores</div></div>`;}).join("");
  const [pc,nc]=grupo("cae");
  document.getElementById("pmont").textContent=`Monitor sectorial del EMAE · ${MES[mes-1]}-${y.slice(2)}: ${nc} de ${M.filas.length} sectores en caída`;
  document.getElementById("pmonn").textContent=`Interanual y acumulado: serie original del INDEC. Tendencia: promedio de las variaciones mensuales desestacionalizadas de ${ini} a ${MES[mes-1]}; en caída si es menor a −0,2 %, estancado entre −0,2 % y +0,2 %, en crecimiento si es mayor a +0,2 %. Los sectores se desestacionalizan con un método propio más simple que el X-13 del INDEC (factores mensuales sin los años de pandemia), así que la tendencia de algunos sectores puede diferir unas décimas de la de otras consultoras; el total usa la serie desestacionalizada oficial. Peso: participación en el valor agregado de 2004, año base del EMAE. *Agro y pesca: ajuste estacional menos preciso. Se actualiza solo cuando el INDEC publica el EMAE. Fuente: INDEC, EMAE por sector de actividad.`;
}
setTimeout(monitorSectorial,0);

// Ventas online y ventas en comercios
function ventasComercio(){
  const V=(D.historicos||{}).ventas, m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  if(!V){["pvon","pcom2"].forEach(id=>document.getElementById(id).style.display="none");return;}
  const sc={x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:10,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font}}};
  // online
  const S=V.online_sh, iU=S.length-1, iMx=S.reduce((a,x,i)=>x[1]>S[a][1]?i:a,0);
  nuevo("c44",{type:"line",data:{labels:S.map(x=>mesCorto(x[0])),datasets:[{label:"% online",data:S.map(x=>x[1]),borderColor:"#5fd3e6",backgroundColor:"#5fd3e61f",fill:true,borderWidth:2,pointRadius:0,tension:.2}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},title:{display:true,text:"Participación online (% de las ventas)",color:"#ffb000",font},
      etiquetas:{lista:[[0,iU,fmt(S[iU][1],1)+"%","#5fd3e6"],[0,iMx,"Máx. "+fmt(S[iMx][1],1)+"%","#ff3b3b"]]},tooltip:{callbacks:{label:it=>fmt(it.raw,2)+" %"}}},
      scales:{...sc,y:{...sc.y,beginAtZero:true,ticks:{color:m,font,callback:v=>v+" %"}}}},plugins:[etiquetas]});
  const O=V.online_r, SL=Object.fromEntries(V.salon_r), L2=O.map(x=>x[0]);
  nuevo("c45",{type:"line",data:{labels:L2.map(mesCorto),datasets:[
      {label:"Online",data:O.map(x=>x[1]),borderColor:"#5fd3e6",borderWidth:2.4,pointRadius:0,tension:.2},
      {label:"Salón",data:L2.map(k=>SL[k]??null),borderColor:"#ffb000",borderWidth:2.4,pointRadius:0,tension:.2},
      {label:"_100",data:L2.map(()=>100),borderColor:"#666",borderDash:[4,4],borderWidth:1,pointRadius:0}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{labels:{color:m,boxWidth:12,font,filter:it=>!it.text.startsWith("_")}},title:{display:true,text:"Ventas reales por canal (12 meses, 2019 = 100)",color:"#ffb000",font},
      etiquetas:{lista:[[0,O.length-1,fmt(O[O.length-1][1],0),"#5fd3e6"],[1,O.length-1,fmt(SL[L2[L2.length-1]],0),"#ffb000",false]]},tooltip:{filter:it=>it.datasetIndex<2,callbacks:{label:it=>`${it.dataset.label}: ${fmt(it.raw,1)}`}}},scales:sc},plugins:[etiquetas]});
  const u=S[iU], ua=S.find(x=>x[0]===`${+u[0].slice(0,4)-1}${u[0].slice(4)}`), pre=S.filter(x=>x[0]>="2019-01"&&x[0]<="2019-12"), p19=pre.reduce((a,x)=>a+x[1],0)/pre.length;
  document.getElementById("pvonc").innerHTML=
    `<div style="--c:#5fd3e6"><div class="nm">ONLINE · ${mesCorto(u[0])}</div><div class="pc">${fmt(u[1],1)} %</div><div class="rg">de las ventas de supermercados${ua?` · hace un año ${fmt(ua[1],1)} %`:""}</div></div>`+
    `<div style="--c:#777"><div class="nm">ANTES DE LA PANDEMIA (2019)</div><div class="pc">${fmt(p19,1)} %</div><div class="rg">máximo ${fmt(S[iMx][1],1)} % en ${mesCorto(S[iMx][0])}</div></div>`+
    `<div style="--c:#5fd3e6"><div class="nm">ONLINE REAL VS 2019</div><div class="pc">${O[O.length-1][1]>=100?"+":""}${fmt(O[O.length-1][1]-100,0)} %</div><div class="rg">suma de 12 meses</div></div>`+
    `<div style="--c:#ffb000"><div class="nm">SALÓN REAL VS 2019</div><div class="pc">${SL[L2[L2.length-1]]>=100?"+":""}${fmt(SL[L2[L2.length-1]]-100,0)} %</div><div class="rg">suma de 12 meses</div></div>`;
  document.getElementById("pvont").textContent=`Ventas online en supermercados · a ${mesCorto(u[0])}`;
  document.getElementById("pvonn").textContent=`Encuesta de supermercados del INDEC: ventas por canal (salón y canales on-line) a precios corrientes; las ventas reales se deflactan por el IPC y se suman los últimos 12 meses. Solo supermercados: no incluye otros comercios electrónicos como Mercado Libre. Fuente: INDEC vía datos.gob.ar.`;
  // comercios
  const C={"Supermercados":[V.super,"#00d26a"],"Mayoristas":[V.mayor,"#3a8ee6"],"Shoppings":[V.shop,"#ff66c4"]};
  const L=V.super.map(x=>x[0]); const lab=[];
  const ds=Object.entries(C).map(([n,[sr,c]],i)=>{const mp=Object.fromEntries(sr); lab.push([i,L.length-1,fmt(mp[L[L.length-1]]??sr[sr.length-1][1],0),c]); return {label:n,data:L.map(k=>mp[k]??null),borderColor:c,borderWidth:2.4,pointRadius:0,tension:.2};});
  nuevo("c46",{type:"line",data:{labels:L.map(mesCorto),datasets:[...ds,{label:"_100",data:L.map(()=>100),borderColor:"#666",borderDash:[4,4],borderWidth:1,pointRadius:0}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},plugins:{legend:{labels:{color:m,boxWidth:12,font,filter:it=>!it.text.startsWith("_")}},etiquetas:{lista:lab,simple:true},
      lineasVert:{marcas:PRESIDENTES.map(([k,n])=>[L.indexOf(k),n]).filter(x=>x[0]>=0)},tooltip:{filter:it=>it.datasetIndex<3,callbacks:{label:it=>`${it.dataset.label}: ${fmt(it.raw,1)}`}}},scales:sc},plugins:[etiquetas,lineasVert]});
  const ult=k=>{const sr=C[k][0], x=sr[sr.length-1], a=sr.find(y=>y[0]===`${+x[0].slice(0,4)-1}${x[0].slice(4)}`); return [x,a];};
  document.getElementById("pcom2c").innerHTML=Object.keys(C).map(k=>{const [x,a]=ult(k); const d=a?(x[1]/a[1]-1)*100:null;
    return `<div style="--c:${C[k][1]}"><div class="nm">${k.toUpperCase()} · ${mesCorto(x[0])}</div><div class="pc">${fmt(x[1],1)}</div><div class="rg">nov-23 = 100${d!=null?` · ${d>0?"+":""}${fmt(d,1)} % i.a.`:""}</div></div>`;}).join("");
  document.getElementById("pcom2t").textContent=`Ventas en comercios: supermercados, mayoristas y shoppings (reales, desestacionalizadas, nov-23 = 100)`;
  document.getElementById("pcom2n").textContent=`Ventas a precios constantes de las encuestas del INDEC. Supermercados y autoservicios mayoristas: serie desestacionalizada oficial; centros de compras (shoppings): desestacionalizada por el tablero y promediada en 3 meses, porque es muy volátil. Base 100 en noviembre de 2023. Fuente: INDEC vía datos.gob.ar.`;
}
setTimeout(ventasComercio,0);

// Destino de las compras de dólares para ahorro
function ahorroDestino(){
  const A=(D.historicos||{}).ahorro, panel=document.getElementById("pahorro");
  if(!A||!A.length){panel.style.display="none";return;}
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const L=A.map(x=>x[0]), dep=A.map(x=>x[1][0]), ext=A.map(x=>x[1][1]);
  const T=Object.fromEntries((((D.historicos||{}).tcr||{}).serie||[]).map(x=>[x[0],x[1]]));
  const tot=dep.map((d,i)=>d+ext[i]), iU=L.length-1;
  nuevo("c47",{data:{labels:L.map(mesCorto),datasets:[
      {type:"bar",label:"Quedan en bancos",data:dep,backgroundColor:"#2f6bff",stack:"a",yAxisID:"y",order:2},
      {type:"bar",label:"Se van (activos externos)",data:ext,backgroundColor:"#5fd3e6",stack:"a",yAxisID:"y",order:2},
      {type:"line",label:"Dólar real (der.)",data:L.map(k=>T[k]??null),borderColor:"#ffb000",backgroundColor:"#ffb000",borderWidth:3,pointRadius:3,tension:.25,yAxisID:"y2",order:1}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},etiquetas:{lista:tot.map((v,i)=>[1,i,fmt(v,0),"#dddddd"]),simple:true},
        tooltip:{callbacks:{label:it=>it.datasetIndex===2?`Dólar oficial ajustado por inflación: $ ${fmt(it.raw,0)}`:`${it.dataset.label}: USD ${fmt(it.raw,0)} M`}}},
      scales:{x:{stacked:true,grid:{display:false},ticks:{color:m,font}},y:{stacked:true,beginAtZero:true,grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v,0)},title:{display:true,text:"USD millones",color:m,font}},
        y2:{position:"right",grid:{display:false},ticks:{color:"#ffb000",font,callback:v=>"$ "+fmt(v,0)}}}},plugins:[etiquetas]});
  const sd=dep.reduce((a,b)=>a+b,0), se=ext.reduce((a,b)=>a+b,0);
  document.getElementById("pahorroc").innerHTML=
    `<div style="--c:#5b8cff"><div class="nm">QUEDARON EN BANCOS · ${mesCorto(L[iU])}</div><div class="pc">USD ${fmt(dep[iU],0)} M</div><div class="rg">${fmt(dep[iU]/tot[iU]*100,0)} % de lo ahorrado</div></div>`+
    `<div style="--c:#5fd3e6"><div class="nm">SE FUERON · ${mesCorto(L[iU])}</div><div class="pc">USD ${fmt(ext[iU],0)} M</div><div class="rg">${fmt(ext[iU]/tot[iU]*100,0)} % de lo ahorrado</div></div>`+
    `<div style="--c:#777"><div class="nm">ACUMULADO DESDE ${mesCorto(L[0]).toUpperCase()}</div><div class="pc">USD ${fmt(sd+se,0)} M</div><div class="rg">${fmt(sd/(sd+se)*100,0)} % quedó en bancos</div></div>`;
  document.getElementById("pahorron").textContent=`Estimación del BCRA en su informe mensual de mercado de cambios: de las compras de billetes y divisas sin fines específicos, qué parte quedó depositada en bancos locales y qué parte incrementó los activos externos (dólares fuera del sistema financiero local). No incluye lo usado para pagar tarjetas, turismo e importaciones, por eso la suma de las barras es menor que las compras netas de personas humanas del gráfico de abajo (que además incluyen pagos de servicios); el BCRA además redondea sus estimaciones. Activos externos: dólares fuera del sistema financiero local (cajas de seguridad, en casa o en el exterior). El BCRA publica esta apertura desde febrero de 2026; el tablero lee cada informe nuevo (sale a fin del mes siguiente). La línea es el dólar oficial en pesos de hoy, ajustado por el tipo de cambio real (ITCRM): cuanto más barato el dólar, más incentivo a comprar. Fuente: BCRA.`;
}
setTimeout(ahorroDestino,0);

// Oro del BCRA
let c26;
function oro(){
  const O=(D.historicos||{}).oro, panel=document.getElementById("poro");
  if(!O||!O.serie.length){panel.style.display="none";return;}
  const S=O.serie, L=S.map(x=>x[0]), V=S.map(x=>x[1]), m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const iU=V.length-1, iMx=V.indexOf(Math.max(...V));
  c26?.destroy();
  c26=new Chart(document.getElementById("c26"),{type:"line",data:{labels:L.map(f=>dmy(f).slice(0,5)+"/"+f.slice(2,4)),datasets:[
      {label:"Oro en el BCRA (USD M)",data:V,borderColor:"#ffb000",backgroundColor:"#ffb00018",fill:true,borderWidth:2,pointRadius:0,tension:.1}]},
    options:{responsive:true,maintainAspectRatio:false,animation:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{display:false},etiquetas:{lista:[[0,iU,fmt(V[iU],0),"#ffb000"],[0,iMx,fmt(V[iMx],0),"#ffb000"]]},tooltip:{callbacks:{label:it=>`USD ${fmt(it.raw,0)} M`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:12,maxRotation:0}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v)}}}},plugins:[etiquetas]});
  document.getElementById("noro").textContent=`Hoy USD ${fmt(V[iU],0)} M (${dmy(L[iU])}), ${fmt((V[iU]/V[iMx]-1)*100,0)} % contra el máximo de USD ${fmt(V[iMx],0)} M del ${dmy(L[iMx])}. Se calcula con la tenencia del BCRA (${fmt(O.onzas,2)} millones de onzas troy, editable en config.json) por el precio diario del oro (USD ${fmt(O.precio[1],0)} la onza). Fuente: BCRA (tenencia), Yahoo Finance (precio del oro, futuro COMEX).`;
}
setTimeout(oro,0);

// Preocupaciones (ranking UdeSA)
let c31;
function preocupaciones(){
  const P=(D.historicos||{}).preocupaciones, panel=document.getElementById("ppre");
  if(!P||!P.temas||!P.meses){panel.style.display="none";return;}
  const COL=["#ff3b3b","#ffb000","#b388ff","#00d26a","#3a8ee6","#5fd3e6","#ff66c4","#aaaaaa"];
  // eje mensual continuo: los meses sin medición quedan vacíos y la línea los une
  const sig=k=>{let[y,m]=k.split("-").map(Number);m++;if(m>12){m=1;y++;}return y+"-"+String(m).padStart(2,"0");};
  const L=[]; for(let k=P.meses[0]; k<=P.meses[P.meses.length-1]; k=sig(k)) L.push(k);
  const temas=Object.keys(P.temas), m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const serie=t=>L.map(k=>{const i=P.meses.indexOf(k); return i>=0?P.temas[t][i]:null;});
  const lab=[]; temas.forEach((t,di)=>{const v=serie(t); for(let i=v.length-1;i>=0;i--) if(v[i]!=null){lab.push([di,i,v[i]+"%",COL[di%COL.length]]); break;}});
  c31?.destroy();
  c31=new Chart(document.getElementById("c31"),{type:"line",data:{labels:L.map(mesCorto),datasets:temas.map((t,i)=>({label:t,data:serie(t),spanGaps:true,
      borderColor:COL[i%COL.length],backgroundColor:COL[i%COL.length],borderWidth:i<4?2.6:1.8,pointRadius:L.map(k=>P.meses.includes(k)?4:0),tension:.2}))},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},etiquetas:{lista:lab,simple:true},tooltip:{filter:it=>it.raw!=null,callbacks:{label:it=>`${it.dataset.label}: ${it.raw} %`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxRotation:0,autoSkip:false,callback:function(v){const k=L[v];return P.meses.includes(k)?mesCorto(k):"";}}},
        y:{beginAtZero:true,suggestedMax:45,grid:{color:g},ticks:{color:m,font,callback:v=>v+" %"}}}},plugins:[etiquetas]});
  // tabla de tendencia: último dato, contra la medición anterior disponible y contra la primera
  const filas=temas.map(t=>{const v=P.temas[t].map((x,i)=>[P.meses[i],x]).filter(x=>x[1]!=null); const u=v[v.length-1], a=v[v.length-2], pr=v[0];
    return {t,u,a,pr};}).sort((x,y)=>y.u[1]-x.u[1]);
  const pp=(x,y)=>{if(!y) return '<td class="pc">–</td>'; const d=x[1]-y[1]; return `<td class="pc ${d>0?"down":d<0?"up":""}">${d>0?"▲ +":d<0?"▼ ":"= "}${d!==0?d:""}${d!==0?" pp":""} <small>vs ${mesCorto(y[0])}</small></td>`;};
  const tend=f=>{if(!f.a) return "–"; const d=f.u[1]-f.a[1]; return d>=2?'<span style="color:var(--bad)">SUBE</span>':d<=-2?'<span style="color:var(--good)">BAJA</span>':'<span style="color:#ffb000">ESTABLE</span>';};
  document.getElementById("tpre").innerHTML=`<thead><tr><th>Problema</th><th>Último</th><th>Contra la medición anterior</th><th>Contra la primera medición</th><th>Tendencia</th></tr></thead><tbody>`+
    filas.map((f,i)=>`<tr${i<3?' style="background:#1a1300"':""}><td class="t">${i+1}. ${f.t}</td><td class="val">${f.u[1]} % <small>${mesCorto(f.u[0])}</small></td>${pp(f.u,f.a)}${f.pr[0]!==f.u[0]?pp(f.u,f.pr):'<td class="pc">–</td>'}<td>${tend(f)}</td></tr>`).join("")+"</tbody>";
  document.getElementById("pret").textContent=`Preocupaciones de los argentinos: % que menciona cada problema (${mesCorto(P.meses[0])} a ${mesCorto(P.meses[P.meses.length-1])})`;
  document.getElementById("npre").textContent=`Porcentaje de encuestados que menciona cada tema entre los principales problemas del país (se pueden elegir varios, por eso no suman 100). Los puntos son meses con medición publicada; la línea une los datos disponibles. Tendencia: sube o baja si cambió 2 puntos o más contra la medición anterior. En rojo, los temas cuya preocupación crece. Fuente: ${P.fuente}. Se actualiza a mano en config.json, en el bloque "preocupaciones".`;
}
setTimeout(preocupaciones,0);

// Brasil: reservas y dólar
let c22, brPer="2022";
function brasilRes(){
  const B=(D.historicos||{}).brasil, panel=document.getElementById("pbrres");
  if(!B||!B.res.length){panel.style.display="none";return;}
  const uR=B.res[B.res.length-1], uF=B.fx[B.fx.length-1];
  let desde=brPer==="2022"?"2022-01-01":(()=>{const d=new Date(uF[0]);d.setFullYear(d.getFullYear()-+brPer);return d.toISOString().slice(0,10);})();
  const R=Object.fromEntries(B.res.filter(x=>x[0]>=desde)), F=Object.fromEntries(B.fx.filter(x=>x[0]>=desde));
  const L=[...new Set([...Object.keys(R),...Object.keys(F)])].sort();
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const busca=(arr,f)=>{let r=null;for(const x of arr){if(x[0]<=f) r=x; else break;}return r;};
  const hace=(arr,dias)=>{const d=new Date(arr[arr.length-1][0]);d.setDate(d.getDate()-dias);return busca(arr,d.toISOString().slice(0,10));};
  const fin=a=>busca(a,`${+a[a.length-1][0].slice(0,4)-1}-12-31`);
  const pc=(a,b)=>b?(a/b-1)*100:null, sg=v=>v==null?"s/d":`${v>0?"+":""}${fmt(v,1)} %`, col=v=>v==null?"#777":v>=0?"#00d26a":"#ff3b3b";
  const r1=hace(B.res,365), fA=fin(B.fx), f1d=B.fx[B.fx.length-2], f30=hace(B.fx,30);
  document.getElementById("brcards").innerHTML=
    `<div style="--c:#3a8ee6"><div class="nm">RESERVAS · ${dmy(uR[0])}</div><div class="pc">USD ${fmt(uR[1],1)} mil M</div><div class="rg">${r1?`${sg(pc(uR[1],r1[1]))} en 12 meses (${fmt(uR[1]-r1[1],1)} mil M)`:""}</div></div>`+
    `<div style="--c:#5fd3e6"><div class="nm">DÓLAR EN BRASIL · ${dmy(uF[0])}</div><div class="pc">R$ ${fmt(uF[1],4)}</div><div class="rg">PTAX venta</div></div>`+
    `<div style="--c:${col(pc(uF[1],f1d[1]))}"><div class="nm">VAR. DÍA</div><div class="pc">${sg(pc(uF[1],f1d[1]))}</div><div class="rg">vs ${dmy(f1d[0])}</div></div>`+
    `<div style="--c:${col(pc(uF[1],fA&&fA[1]))}"><div class="nm">VAR. EN EL AÑO</div><div class="pc">${sg(pc(uF[1],fA&&fA[1]))}</div><div class="rg">30 días: ${sg(pc(uF[1],f30&&f30[1]))}</div></div>`;
  c22?.destroy();
  c22=new Chart(document.getElementById("c22"),{type:"line",data:{labels:L,datasets:[
    {label:"Reservas (USD mil millones)",data:L.map(f=>R[f]??null),borderColor:"#3a8ee6",borderWidth:2,pointRadius:0,spanGaps:true,yAxisID:"y",tension:0},
    {label:"Tipo de cambio R$/USD (der.)",data:L.map(f=>F[f]??null),borderColor:"#5fd3e6",borderWidth:1.6,pointRadius:0,spanGaps:true,yAxisID:"y2",tension:0}]},
    options:{responsive:true,maintainAspectRatio:false,animation:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},tooltip:{callbacks:{title:it=>dmy(L[it[0].dataIndex]),
        label:it=>it.raw==null?null:it.datasetIndex===0?`Reservas: USD ${fmt(it.raw,1)} mil M`:`Dólar: R$ ${fmt(it.raw,4)}`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxRotation:0,autoSkip:false,callback:v=>{const f=L[v],p=L[v-1];return p&&f.slice(0,7)!==p.slice(0,7)&&["01","07"].includes(f.slice(5,7))?f.slice(5,7)==="01"?f.slice(0,4):"jul":null;}}},
        y:{grid:{color:g},ticks:{color:m,font},title:{display:true,text:"USD mil millones",color:m,font}},
        y2:{position:"right",grid:{display:false},ticks:{color:"#5fd3e6",font,callback:v=>"R$ "+fmt(v,2)}}}}});
  document.getElementById("nbr").textContent=`Reservas internacionales totales de Brasil (diarias) y dólar oficial PTAX de venta. Un real más débil (dólar más alto) abarata a Brasil frente a la Argentina: se refleja en los gráficos de real a precios de hoy y MEP real de esta pestaña. Fuente: Banco Central do Brasil (series SGS 13621 y 1).`;
}
document.querySelectorAll("[data-br]").forEach(b=>b.onclick=()=>{brPer=b.dataset.br;document.querySelectorAll("[data-br]").forEach(x=>x.setAttribute("aria-pressed",x===b));brasilRes();});
setTimeout(brasilRes,0);

// Real brasileño a precios de hoy
let c21, rbAnios=0;
function realBrasil(){
  const R=(D.historicos||{}).real_brasil, panel=document.getElementById("preal");
  if(!R||!R.serie.length){panel.style.display="none";return;}
  let S=R.serie; const u=S[S.length-1];
  if(rbAnios){const d=new Date(u[0]);d.setFullYear(d.getFullYear()-rbAnios);const f=d.toISOString().slice(0,10);S=S.filter(x=>x[0]>=f);}
  const L=S.map(x=>x[0]), V=S.map(x=>x[1]), m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  // estadísticas del período elegido
  const ord=[...V].sort((a,b)=>a-b), q=p=>ord[Math.min(ord.length-1,Math.floor(p*(ord.length-1)))];
  const prom=V.reduce((a,b)=>a+b,0)/V.length, med=q(.5), p25=q(.25), p75=q(.75);
  const pctil=ord.filter(x=>x<=u[1]).length/ord.length*100;
  const mn=S.reduce((a,b)=>b[1]<a[1]?b:a), mx=S.reduce((a,b)=>b[1]>a[1]?b:a);
  const est=pctil<25?["BARATO","#00d26a"]:pctil>75?["CARO","#ff3b3b"]:["EN LA MEDIA","#ffb000"];
  const per=rbAnios?`ÚLTIMOS ${rbAnios} AÑOS`:"DESDE 1997";
  const vs=(a,b)=>{const d=(a/b-1)*100;return `${d>0?"+":""}${fmt(d,0)} %`;};
  document.getElementById("realcards").innerHTML=
    `<div style="--c:${est[1]}"><div class="nm">HOY · ${dmy(u[0])}</div><div class="pc">$ ${fmt(u[1],0)}</div><div class="ab" style="color:${est[1]}">${est[0]}</div></div>`+
    `<div style="--c:#ffb000"><div class="nm">VS PROMEDIO</div><div class="pc">${vs(u[1],prom)}</div><div class="rg">promedio $ ${fmt(prom,0)}</div></div>`+
    `<div style="--c:#ffffff"><div class="nm">VS MEDIANA</div><div class="pc">${vs(u[1],med)}</div><div class="rg">mediana $ ${fmt(med,0)}</div></div>`+
    `<div style="--c:#3a8ee6"><div class="nm">PERCENTIL</div><div class="pc">${fmt(pctil,0)}</div><div class="rg">el ${fmt(pctil,0)} % de los días fue igual o más barato</div></div>`+
    `<div style="--c:#777"><div class="nm">RANGO ${per}</div><div class="pc" style="font-size:18px">$ ${fmt(mn[1],0)} – ${fmt(mx[1],0)}</div><div class="rg">mín ${dmy(mn[0])} · máx ${dmy(mx[0])}</div></div>`;
  const cte=v=>L.map(()=>v);
  c21?.destroy();
  c21=new Chart(document.getElementById("c21"),{type:"line",data:{labels:L,datasets:[
    {label:"Real a precios de hoy",data:V,borderColor:"#3a8ee6",borderWidth:1.4,pointRadius:0,tension:0,order:1},
    {label:`Rango normal (percentil 25 a 75)`,data:cte(p75),borderColor:"transparent",backgroundColor:"rgba(255,176,0,.10)",fill:"+1",pointRadius:0,order:5},
    {label:"_p25",data:cte(p25),borderColor:"transparent",pointRadius:0,order:5},
    {label:`Promedio ($ ${fmt(prom,0)})`,data:cte(prom),borderColor:"#ffb000",borderDash:[6,4],borderWidth:1.5,pointRadius:0,order:2},
    {label:`Mediana ($ ${fmt(med,0)})`,data:cte(med),borderColor:"#ffffff",borderDash:[2,3],borderWidth:1.3,pointRadius:0,order:2},
    {label:`Hoy ($ ${fmt(u[1],0)})`,data:cte(u[1]),borderColor:est[1],borderDash:[5,4],borderWidth:1.2,pointRadius:0,order:2}]},
    options:{responsive:true,maintainAspectRatio:false,animation:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font,filter:it=>!it.text.startsWith("_")}},
        tooltip:{filter:it=>it.datasetIndex===0,callbacks:{title:it=>dmy(L[it[0].dataIndex]),label:it=>`Real: $ ${fmt(it.raw,0)}`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxRotation:0,autoSkip:false,callback:v=>{const f=L[v],p=L[v-1];return p&&f.slice(0,4)!==p.slice(0,4)&&(rbAnios||+f.slice(0,4)%2===0)?f.slice(0,4):null;}}},
        y:{grid:{color:g},ticks:{color:m,font,callback:v=>"$ "+fmt(v)}}}}});
  document.getElementById("nreal").textContent=`Cuánto costaría hoy, en pesos, un real brasileño de cada fecha si se mantuviera el mismo tipo de cambio real bilateral con Brasil. Las estadísticas se calculan sobre el período elegido: debajo del percentil 25 el real está barato contra su historia, arriba del 75, caro. La mediana es menos sensible que el promedio a los picos de las crisis (2002, 2013, 2023). Durante los cepos (2011-2015 y 2019 en adelante) se usa el dólar MEP o el CCL en lugar del oficial; entre nov-2011 y dic-2012 no hay datos de mercado y se usa el oficial. El ITCRB del BCRA llega al ${dmy(R.ult_itcrb)}; los días posteriores usan el precio del real en pesos. Fuentes: BCRA, ArgentinaDatos, Banco Central Europeo (Frankfurter).`;
}
document.querySelectorAll("[data-rb]").forEach(b=>b.onclick=()=>{rbAnios=+b.dataset.rb;document.querySelectorAll("[data-rb]").forEach(x=>x.setAttribute("aria-pressed",x===b));realBrasil();});
setTimeout(realBrasil,0);

// Patentamientos
let c20, patVista="autos";
let c56=null;
function escrituras(){
  const S=(D.historicos||{}).escrituras, panel=document.getElementById("pesc");
  if(!S||!Object.keys(S).length){panel.style.display="none";return;}
  const ks=Object.keys(S).sort(), u=ks[ks.length-1], y=+u.slice(0,4), mo=+u.slice(5), k=(yy,mm)=>`${yy}-${String(mm).padStart(2,"0")}`;
  const MES=["enero","febrero","marzo","abril","mayo","junio","julio","agosto","septiembre","octubre","noviembre","diciembre"];
  const acum=yy=>{let t=0;for(let i=1;i<=mo;i++) t+=S[k(yy,i)]||0;return t;}, pc=(a,b)=>b?(a/b-1)*100:null;
  const cell=(t,v)=>`<div style="--c:${v>=0?"#00d26a":"#ff3b3b"}"><div class="nm">${t}</div><div class="pc">${v==null?"s/d":(v>0?"▲ +":"▼ ")+fmt(v,1)+" %"}</div></div>`;
  // ranking del mes: puesto del último dato entre el mismo mes de todos los años
  const mismos=Object.keys(S).filter(x=>+x.slice(5)===mo).map(x=>S[x]).sort((a,b)=>b-a), puesto=mismos.indexOf(S[u])+1;
  const y0=+ks[0].slice(0,4);
  document.getElementById("esccards").innerHTML=
    `<div style="--c:#ffb000"><div class="nm">${MES[mo-1].toUpperCase()} ${y}</div><div class="pc">${fmt(S[u],0)}</div><div class="rg">escrituras · ${puesto}° de ${mismos.length} ${MES[mo-1]}s desde ${y0}</div></div>`+
    cell("VAR. M/M",pc(S[u],S[mo===1?k(y-1,12):k(y,mo-1)]))+cell("VAR. A/A",pc(S[u],S[k(y-1,mo)]))+cell(`VAR. ACUM. (ENE-${MES[mo-1].slice(0,3).toUpperCase()})`,pc(acum(y),acum(y-1)));
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11}, L=MES.map(x=>x.slice(0,3));
  const anios=[]; for(let a=y0;a<=y;a++) anios.push(a);
  const gris=a=>{const t=(a-y0)/Math.max(1,y-2-y0); return `rgba(${Math.round(90+70*t)},${Math.round(100+70*t)},${Math.round(115+70*t)},.75)`;};
  const ds=anios.map(a=>({label:String(a),data:L.map((_,i)=>S[k(a,i+1)]??null),
    borderColor:a===y?"#ff5a36":a===y-1?"#ffb000":gris(a),borderWidth:a===y?4:a===y-1?2.4:1.2,
    pointRadius:a===y?3.5:a===y-1?2:0,tension:.15,order:a===y?0:a===y-1?1:2}));
  ds.forEach(d=>{d.backgroundColor=d.borderColor; d.pointBackgroundColor=d.borderColor;});
  c56?.destroy();
  c56=new Chart(document.getElementById("c56"),{type:"line",data:{labels:L,datasets:ds},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{position:"bottom",labels:{color:m,boxWidth:10,boxHeight:3,font:{...font,size:10},sort:(a,b)=>+a.text-+b.text}},
        tooltip:{itemSort:(a,b)=>(b.raw??-1)-(a.raw??-1),callbacks:{label:it=>it.raw==null?null:`${it.dataset.label}: ${fmt(it.raw,0)}`}}},
      scales:{x:{grid:{color:g},ticks:{color:m,font}},y:{beginAtZero:true,grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v)}},}}});
  document.getElementById("esct").textContent=`Escrituras de compraventa en CABA · ${y0} a ${y}`;
  const tot=a=>{let t=0;for(let i=1;i<=12;i++) t+=S[k(a,i)]||0;return t;};
  const mejores=anios.filter(a=>a<y).map(a=>[a,tot(a)]).sort((p,q)=>q[1]-p[1]).slice(0,3).map(([a,t])=>`${a} (${fmt(t,0)})`).join(", ");
  document.getElementById("escn").textContent=`Escrituras de compraventa de inmuebles ubicados en la Ciudad de Buenos Aires, una línea por año (${y} en rojo, ${y-1} en ámbar; tocá un año en la leyenda para ocultarlo o mostrarlo). En ${y} van ${fmt(acum(y),0)} escrituras hasta ${MES[mo-1]}, contra ${fmt(acum(y-1),0)} en el mismo período de ${y-1}. Mejores años completos desde ${y0}: ${mejores}. El Colegio publica cada mes alrededor del día 22 del mes siguiente y revisa levemente los meses anteriores; abril de 2020 casi no tuvo escrituras por la cuarentena. Fuente: Colegio de Escribanos de la Ciudad de Buenos Aires.`;
}
let c57=null, hacMon="ars", hacPer=6, hacCat="novillito";
const HAC_CAT={novillito:["Novillito hasta 390 kg","NOVILLITOS EyB M. 300/390","novillitos mestizos y británicos de 300 a 390 kg"],
  novillo:["Novillo 431 a 460 kg","NOVILLOS Mest.EyB 431/460","novillos mestizos y británicos de 431 a 460 kg"],
  vaquillona:["Vaquillona hasta 390 kg","VAQUILLONAS EyB M.270/390","vaquillonas mestizas y británicas de 270 a 390 kg"]};
function hacienda(){
  const H=(D.historicos||{}).hacienda, panel=document.getElementById("phac");
  const SER=H&&H.series&&H.series[hacCat];
  if(!SER||SER.length<5){panel.style.display="none";return;}
  const MAY=H.mayorista||{}, ipc=((D.historicos||{}).salarios||{}).ipc||{}, mk=Object.keys(MAY).sort(), ik=Object.keys(ipc).sort();
  const tc=f=>{let lo=0,hi=mk.length-1,r=null;while(lo<=hi){const mi=(lo+hi)>>1;if(mk[mi]<=f){r=mk[mi];lo=mi+1}else hi=mi-1}return r?MAY[r]:null;};
  const ipcU=ik.length?ipc[ik[ik.length-1]]:null, ipcM=m=>ipc[m]??(m>ik[ik.length-1]?ipcU:null);
  const conv=(f,v)=>hacMon==="usd"?(tc(f)?v/tc(f):null):hacMon==="real"?(ipcU&&ipcM(f.slice(0,7))?v*ipcU/ipcM(f.slice(0,7)):null):v;
  const todos=SER.map(([f,v,c])=>({f,v:conv(f,v),c})).filter(x=>x.v!=null);
  const u=todos[todos.length-1], desde=(()=>{if(!hacPer) return "";const d=new Date(u.f+"T12:00:00");d.setMonth(d.getMonth()-hacPer);return d.toISOString().slice(0,10);})();
  const S=todos.filter(x=>x.f>=desde);
  // media móvil de 10 remates ponderada por cabezas (suaviza los días con poca oferta)
  const mm=todos.map((x,i)=>{const w=todos.slice(Math.max(0,i-9),i+1);const c=w.reduce((a,b)=>a+b.c,0);return c?w.reduce((a,b)=>a+b.v*b.c,0)/c:x.v;});
  const mmS=mm.slice(todos.length-S.length);
  const unid=hacMon==="usd"?"US$/kg":"$/kg", dec=hacMon==="usd"?2:0, pre=hacMon==="usd"?"US$ ":"$ ";
  const atras=dias=>{const d=new Date(u.f+"T12:00:00");d.setDate(d.getDate()-dias);const t=d.toISOString().slice(0,10);let r=null;for(let i=0;i<todos.length;i++){if(todos[i].f<=t)r=i;else break;}return r;};
  const mmU=mm[mm.length-1], var_=dias=>{const i=atras(dias);return i==null?null:(mmU/mm[i]-1)*100;};
  const cell=(t,v)=>`<div style="--c:${v==null?"#777":v>=0?"#00d26a":"#ff3b3b"}"><div class="nm">${t}</div><div class="pc">${v==null?"s/d":(v>0?"▲ +":"▼ ")+fmt(v,1)+" %"}</div></div>`;
  document.getElementById("haccards").innerHTML=
    `<div style="--c:#ffb000"><div class="nm">${dmy(u.f)}${H.provisorio&&u.f===new Date().toISOString().slice(0,10)?" · PARCIAL":""}</div><div class="pc">${pre}${fmt(u.v,dec)}</div><div class="rg">por kg vivo + IVA · ${fmt(u.c,0)} cabezas</div></div>`+
    cell("VS. 1 MES",var_(30))+cell("VS. 6 MESES",var_(182))+cell("VS. 1 AÑO",var_(365));
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  c57?.destroy();
  c57=new Chart(document.getElementById("c57"),{type:"line",data:{labels:S.map(x=>`${x.f.slice(8,10)}/${x.f.slice(5,7)}/${x.f.slice(2,4)}`),datasets:[
      {label:"Precio del remate",data:S.map(x=>x.v),borderColor:"rgba(95,179,255,.55)",borderWidth:1.2,pointRadius:0,tension:.25},
      {label:"Promedio de 10 remates",data:mmS,borderColor:"#ffb000",borderWidth:2.6,pointRadius:0,tension:.3}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},tooltip:{callbacks:{label:it=>`${it.dataset.label}: ${pre}${fmt(it.raw,dec)}`,
        afterBody:its=>{const x=S[its[0].dataIndex];return x?`Cabezas: ${fmt(x.c,0)}`:"";}}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:innerWidth<700?5:10,maxRotation:0}},
        y:{grid:{color:g},ticks:{color:m,font,callback:v=>pre+fmt(v,dec)}}}}});
  const nom={ars:"en pesos",usd:"en dólares (mayorista A3500)",real:"en pesos de hoy (ajustado por IPC)"}[hacMon];
  document.getElementById("hact").textContent=`${HAC_CAT[hacCat][0]} · Mercado Agroganadero ${nom}`;
  document.getElementById("hacn").textContent=`Precio promedio de cada remate de la categoría "${HAC_CAT[hacCat][1]}" (${HAC_CAT[hacCat][2]}) en el Mercado Agroganadero de Cañuelas, en ${unid} vivo más IVA. La línea ámbar promedia los últimos 10 remates pesando por cabezas, porque los días con poca hacienda mueven mucho el precio; las variaciones de las tarjetas usan ese promedio. ${H.provisorio?"El remate del día es parcial hasta el cierre. ":""}${hacMon==="usd"?"Se divide por el dólar mayorista del día. ":hacMon==="real"?"Se ajusta por el IPC del mes de cada remate. ":""}Serie desde mayo de 2022 (apertura en Cañuelas). Fuente: Mercado Agroganadero S.A.`;
}
document.querySelectorAll("[data-hacc]").forEach(b=>b.onclick=()=>{hacCat=b.dataset.hacc;document.querySelectorAll("[data-hacc]").forEach(x=>x.setAttribute("aria-pressed",x===b));hacienda();});
document.querySelectorAll("[data-hacm]").forEach(b=>b.onclick=()=>{hacMon=b.dataset.hacm;document.querySelectorAll("[data-hacm]").forEach(x=>x.setAttribute("aria-pressed",x===b));hacienda();});
document.querySelectorAll("[data-hacp]").forEach(b=>b.onclick=()=>{hacPer=+b.dataset.hacp;document.querySelectorAll("[data-hacp]").forEach(x=>x.setAttribute("aria-pressed",x===b));hacienda();});
function patentes(){
  const P=D.patentamientos||{}, panel=document.getElementById("ppat");
  if(!P.autos&&!P.motos){panel.style.display="none";return;}
  const S=Object.fromEntries(P[patVista]||[]), ks=Object.keys(S).sort(), u=ks[ks.length-1];
  const y=+u.slice(0,4), mo=+u.slice(5), k=(yy,mm)=>`${yy}-${String(mm).padStart(2,"0")}`;
  const prev=mo===1?k(y-1,12):k(y,mo-1), ia=k(y-1,mo);
  const acum=(yy)=>{let t=0;for(let i=1;i<=mo;i++) t+=S[k(yy,i)]||0;return t;};
  const pc=(a,b)=>b?(a/b-1)*100:null, cell=(t,v)=>`<div style="--c:${v>=0?"#00d26a":"#ff3b3b"}"><div class="nm">${t}</div><div class="pc">${v==null?"s/d":(v>0?"▲ +":"▼ ")+fmt(v,1)+" %"}</div></div>`;
  const nom=patVista==="autos"?"AUTOS":"MOTOS", MES=["enero","febrero","marzo","abril","mayo","junio","julio","agosto","septiembre","octubre","noviembre","diciembre"];
  document.getElementById("patcards").innerHTML=
    `<div style="--c:#ffb000"><div class="nm">${nom} · ${MES[mo-1].toUpperCase()} ${y}</div><div class="pc">${fmt(S[u],0)}</div><div class="rg">unidades</div></div>`+
    cell("VAR. M/M",pc(S[u],S[prev]))+cell("VAR. A/A",pc(S[u],S[ia]))+cell(`VAR. ACUM. (ENE-${MES[mo-1].slice(0,3).toUpperCase()})`,pc(acum(y),acum(y-1)));
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const L=MES.map(x=>x.slice(0,3)), cur=L.map((_,i)=>S[k(y,i+1)]??null), ant=L.map((_,i)=>S[k(y-1,i+1)]??null), ant2=L.map((_,i)=>S[k(y-2,i+1)]??null);
  c20?.destroy();
  c20=new Chart(document.getElementById("c20"),{type:"bar",data:{labels:L,datasets:[
      {label:String(y-2),data:ant2,backgroundColor:"#444"},{label:String(y-1),data:ant,backgroundColor:"#3a8ee6"},{label:String(y),data:cur,backgroundColor:"#ffb000"}]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{labels:{color:m,boxWidth:12,font}},tooltip:{callbacks:{label:it=>it.raw==null?null:`${it.dataset.label}: ${fmt(it.raw,0)} unidades`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font}},y:{beginAtZero:true,grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v)}}}}});
  document.getElementById("patt").textContent=`Patentamientos de ${patVista} · ${y} contra años anteriores`;
  document.getElementById("npat").textContent=`Inscripciones iniciales registradas en la DNRPA en todo el país${patVista==="autos"?" (incluye autos y vehículos comerciales livianos y pesados)":""}. En ${y} van ${fmt(acum(y),0)} unidades contra ${fmt(acum(y-1),0)} en el mismo período de ${y-1}. El dato de cada mes se publica en los primeros días del mes siguiente. Fuente: DNRPA, datos abiertos del Ministerio de Justicia.`;
}
document.querySelectorAll("[data-pat]").forEach(b=>b.onclick=()=>{patVista=b.dataset.pat;document.querySelectorAll("[data-pat]").forEach(x=>x.setAttribute("aria-pressed",x===b));patentes();});
setTimeout(patentes,0);

// Servicios y turismo
let c19, svVista="t";
function servicios(){
  const S=(D.historicos||{}).servicios||[], panel=document.getElementById("pserv");
  if(!S.length){panel.style.display="none";return;}
  const desde=svVista==="t"?"2017-01":"2004-01", P=S.filter(x=>x[0]>=desde), i=svVista==="t"?2:1, col=svVista==="t"?"#ffb000":"#ff9a3c";
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  c19?.destroy();
  c19=new Chart(document.getElementById("c19"),{type:"line",data:{labels:P.map(x=>mesCorto(x[0])),datasets:[{label:svVista==="t"?"Turismo y viajes":"Total servicios",data:P.map(x=>x[i]),borderColor:col,backgroundColor:col+"22",fill:true,borderWidth:2.5,pointRadius:0,tension:.2}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},tooltip:{callbacks:{label:it=>`USD ${fmt(it.raw,0)} M en 12 meses`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxTicksLimit:12,maxRotation:0}},y:{beginAtZero:true,grid:{color:g},ticks:{color:m,font,callback:v=>"USD "+fmt(v)+" M"}}}}});
  const u=P[P.length-1], a=P.find(x=>x[0]===`${+u[0].slice(0,4)-1}${u[0].slice(4)}`);
  document.getElementById("nserv").textContent=`Último: USD ${fmt(u[i],0)} M en los 12 meses a ${mesCorto(u[0])}${a?`, ${fmt((u[i]/a[i]-1)*100,0)} % más que un año antes`:""}. Son los dólares que ingresan por el mercado de cambios por cada servicio (balance cambiario del BCRA), por eso pueden diferir de las estadísticas del INDEC. Fuente: BCRA vía datos.gob.ar.`;
}
document.querySelectorAll("[data-sv]").forEach(b=>b.onclick=()=>{svVista=b.dataset.sv;document.querySelectorAll("[data-sv]").forEach(x=>x.setAttribute("aria-pressed",x===b));servicios();});
setTimeout(()=>{mepBrasil();salarios();servicios();patentes();escrituras();hacienda();remuneracion();realBrasil();brasilRes();reeleccion();emae();comercio();oro();bigmac();mora();itcrm();rendimientos();bmaReal();jubilacion();panelesExtra();ventasComercio();monitorSectorial();ahorroDestino();salarioMandatos();energia();relativos();},0);

// Semáforo de actividad
function semaforoTabla(){
  const S=D.semaforo||[], t=document.getElementById("tsem");
  if(!S.length){document.getElementById("psem").style.display="none";return;}
  const MES=["ene","feb","mar","abr","may","jun","jul","ago","sep","oct","nov","dic"];
  const m=k=>MES[+k.slice(5)-1]+"-"+k.slice(2,4);
  const pc=v=>{if(v==null) return '<td class="pc">–</td>'; v=Math.round(v*10)/10||0; return `<td class="pc ${v>0?"up":v<0?"down":""}">${v>0?"+":""}${fmt(v,1)} %</td>`;};
  const col=v=>v==null?"#555":v>1?"#00d26a":v<-1?"#ff3b3b":"#ffb000";
  let g="", h=`<thead><tr><th>Indicador</th><th>Dato</th><th>m/m</th><th>t/t</th><th>UD vs trim. prev.</th><th>i.a.</th><th>i.a. 3 meses</th><th></th></tr></thead><tbody>`;
  S.forEach(r=>{ if(r.grupo!==g){g=r.grupo; h+=`<tr class="grp"><td colspan="8">${g}</td></tr>`;}
    h+=`<tr><td class="t">${r.nombre}${r.sa?"":" *"}</td><td>${m(r.mes)}</td>${pc(r.mm)}${pc(r.tt)}${pc(r.ud)}${pc(r.ia)}${pc(r.ia3)}<td class="sv"><span class="dot" style="background:${col(r.sem)}" title="${r.sem==null?"":fmt(r.sem,1)+" %"}"></span></td></tr>`;});
  t.innerHTML=h+"</tbody>";
  const v=S.filter(r=>r.sem!=null), ver=v.filter(r=>r.sem>1).length, roj=v.filter(r=>r.sem<-1).length;
  document.getElementById("nsem").innerHTML=`<b style="color:#00d26a">${ver} en verde</b> · <b style="color:#ffb000">${v.length-ver-roj} en amarillo</b> · <b style="color:#ff3b3b">${roj} en rojo</b>. Series desestacionalizadas: m/m mensual, t/t último trimestre contra el anterior, UD vs trim. prev. último dato contra el promedio de los tres meses anteriores; el color sigue esta última. * Series sin desestacionalizar: solo se comparan contra el año anterior y el color sigue la variación interanual de los últimos tres meses. Verde: más de +1 %; rojo: menos de −1 %. Préstamos y recaudación deflactados por IPC. Fuentes: INDEC, UTDT, AFIP, DNRPA y BCRA vía datos.gob.ar, datos.jus.gob.ar y la API del BCRA.`;
}
semaforoTabla();

// Reservas por gobierno
const GOBIERNOS=[["CRISTINA KIRCHNER","2007-12-10","2015-12-09","#3a8ee6"],["MAURICIO MACRI","2015-12-10","2019-12-09","#ffb000"],
  ["ALBERTO FERNÁNDEZ","2019-12-10","2023-12-09","#00d26a"],["JAVIER MILEI","2023-12-10","2099-12-31","#b388ff"]];
const fondosGob={id:"fondosGob",beforeDatasetsDraw(ch,_,o){const {ctx,chartArea:a,scales:{x}}=ch; const R=o.rangos||[];
  ctx.save(); R.forEach(([i0,i1,col,nom])=>{const x0=Math.max(x.getPixelForValue(i0),a.left),x1=Math.min(x.getPixelForValue(i1),a.right);
    if(x1<=x0) return; ctx.fillStyle=col+"14"; ctx.fillRect(x0,a.top,x1-x0,a.bottom-a.top); ctx.fillStyle=col; ctx.font='bold 11px "IBM Plex Mono",monospace'; ctx.textAlign="center";
    ctx.fillText(nom,(x0+x1)/2,a.top+14);}); ctx.restore();},
  afterDatasetsDraw(ch,_,o){const {ctx,scales:{x,y},chartArea:a}=ch; ctx.save(); ctx.font='10.5px "IBM Plex Mono",monospace';
    (o.notas||[]).forEach(([i,v,txt,col,arriba])=>{const px=x.getPixelForValue(i),py=y.getPixelForValue(v), ty=Math.max(a.top+30,arriba?py-18:py+24); if(px<a.left-1||px>a.right+1||py<a.top||py>a.bottom) return;
      ctx.strokeStyle="#888"; ctx.beginPath(); ctx.moveTo(px,py); ctx.lineTo(px,ty+(arriba?4:-12)); ctx.stroke();
      ctx.fillStyle=col; ctx.beginPath(); ctx.arc(px,py,3,0,7); ctx.fill();
      ctx.fillStyle="#ddd"; const w=ctx.measureText(txt).width; let tx=Math.min(Math.max(px-w/2,a.left+2),a.right-w-2); ctx.textAlign="left"; ctx.fillText(txt,tx,ty);}); ctx.restore();}};
let c14;
function reservasGob(){
  const R=(D.historicos||{}).reservas; const panel=document.getElementById("pgob");
  if(!R||!R.f.length){panel.style.display="none";return;}
  const F=R.f, V=R.v, m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  const MES=["ene","feb","mar","abr","may","jun","jul","ago","sep","oct","nov","dic"], mf=f=>MES[+f.slice(5,7)-1]+" "+f.slice(0,4);
  const tarj=[], rangos=[], notas=[], ds=[];
  GOBIERNOS.forEach(([nom,ini,fin,col],k)=>{
    const idx=F.map((f,i)=>f>=ini&&f<=fin?i:-1).filter(i=>i>=0); if(!idx.length) return;
    const i0=idx[0], i1=idx[idx.length-1], v0=V[i0], v1=V[i1], d=v1-v0, pc=(v1/v0-1)*100;
    const enCurso=fin>"2090";
    tarj.push(`<div style="--c:${col}"><div class="nm">${nom}</div><div class="fe">${dmy(F[i0])} – ${enCurso?"en curso (al "+dmy(F[i1])+")":dmy(F[i1])}</div>
      <div class="pc">${pc>0?"+":"−"}${fmt(Math.abs(pc),0)} %</div><div class="ab">${d>0?"+":"−"}USD ${fmt(Math.abs(d),1)} mil M</div><div class="rg">${fmt(v0,1)} → ${fmt(v1,1)} mil M</div></div>`);
    rangos.push([i0,i1,col,nom.split(" ").slice(-1)[0]==="KIRCHNER"?"CFK":nom.split(" ").slice(-1)[0]]);
    let im=i0; idx.forEach(i=>{if(V[i]>V[im]) im=i;});
    notas.push([im,V[im],`Máx. ${nom.split(" ").slice(-1)[0]==="KIRCHNER"?"CFK":nom.split(" ").slice(-1)[0][0]+nom.split(" ").slice(-1)[0].slice(1).toLowerCase()}: ${fmt(V[im],1)} (${mf(F[im])})`,col,true]);
    ds.push({label:nom,data:V.map((v,i)=>i>=i0&&i<=i1?v:null),borderColor:col,borderWidth:1.5,pointRadius:0,spanGaps:false,tension:0});
  });
  let imin=0; V.forEach((v,i)=>{if(v<V[imin]) imin=i;});
  notas.push([imin,V[imin],`Mín.: ${fmt(V[imin],1)} (${mf(F[imin])})`,"#ff3b3b",false]);
  document.getElementById("gobs").innerHTML=tarj.join("");
  c14?.destroy();
  c14=new Chart(document.getElementById("c14"),{type:"line",data:{labels:F,datasets:ds},
    options:{responsive:true,maintainAspectRatio:false,animation:false,interaction:{mode:"index",intersect:false},
      plugins:{legend:{display:false},fondosGob:{rangos,notas},tooltip:{callbacks:{title:it=>dmy(F[it[0].dataIndex]),label:it=>it.raw==null?null:`${it.dataset.label}: USD ${fmt(it.raw,1)} mil M`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxRotation:0,autoSkip:false,callback:v=>{const f=F[v],p=F[v-1]; return (p&&f.slice(0,4)!==p.slice(0,4))?f.slice(0,4):null;}}},
        y:{beginAtZero:true,suggestedMax:Math.ceil(Math.max(...V)*1.15/10)*10,grid:{color:g},ticks:{color:m,font},title:{display:true,text:"Miles de millones de USD",color:m,font}}}},plugins:[fondosGob]});
  document.getElementById("ngob").textContent=`Reservas brutas diarias (${fmt(F.length,0)} observaciones desde ${dmy(F[0])}). La variación de cada gobierno compara el primer y el último dato de su mandato; el de Javier Milei llega al último dato disponible (${dmy(F[F.length-1])}). Fuente: BCRA, variable 1 de la API de estadísticas, más los provisorios cargados.`;
}
reservasGob();

// Pobreza
let c16;
function pobreza(){
  const P=(D.historicos||{}).pobreza||[], panel=document.getElementById("ppob");
  if(!P.length){panel.style.display="none";return;}
  const m=css("--muted"), g=css("--line"), font={family:"IBM Plex Mono",size:11};
  // se colorea según quién gobernó la mayor parte del semestre (mitad del período)
  const medio=f=>{const y=+f.slice(0,4),mm=+f.slice(5,7);return mm===7?`${y}-04`:`${y-1}-10`;};
  const colGob=f=>{const x=medio(f);return x<"2007-12"?"#7f8ea3":x<"2015-12"?"#3a8ee6":x<"2019-12"?"#ffb000":x<"2023-12"?"#00d26a":"#b388ff";};
  const L=P.map(x=>x[0]), V=P.map(x=>x[1]);
  const corte=P.findIndex(x=>x[3]==="INDEC");
  c16?.destroy();
  const IND=Object.fromEntries(((D.historicos||{}).indigencia||[]).map(x=>[x[0],x[1]]));
  const hayInd=Object.keys(IND).length>0;
  c16=new Chart(document.getElementById("c16"),{type:"bar",data:{labels:L,datasets:[
    ...(hayInd?[{type:"line",label:"Indigencia",data:L.map(x=>IND[x]??null),borderColor:"#ffffff",backgroundColor:"#ffffff",borderWidth:2.5,pointRadius:3,spanGaps:false,order:0,tension:.2}]:[]),
    {label:"Pobreza",order:1,data:V,backgroundColor:P.map(x=>colGob(x[2])+(x[3]==="CEDLAS"?"99":"")),borderColor:P.map(x=>colGob(x[2])),borderWidth:P.map(x=>x[3]==="CEDLAS"?1.5:0),borderRadius:0}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:hayInd,labels:{color:m,boxWidth:12,font,filter:it=>it.text==="Indigencia"}},
      lineasVert:{marcas:corte>0?[[corte-0.5,"SERIE OFICIAL INDEC →"]]:[]},
      tooltip:{callbacks:{label:it=>it.raw==null?(it.dataset.label==="Indigencia"?null:"sin dato"):it.dataset.label==="Indigencia"?`Indigencia: ${fmt(it.raw,1)} % de las personas`:`Pobreza: ${fmt(it.raw,1)} % de las personas (${P[it.dataIndex][3]==="CEDLAS"?"CEDLAS, serie comparable":"INDEC"})`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxRotation:90,autoSkip:false}},y:{beginAtZero:true,grid:{color:g},ticks:{color:m,font,callback:v=>v+" %"}}}},plugins:[lineasVert]});
  const u=P[P.length-1], a=P[P.length-2], ia=P.find(x=>x[0]===u[0].replace(/\d\d$/,d=>String(+d-1).padStart(2,"0")));
  const OK=P.filter(x=>x[1]!=null), max=OK.reduce((p,x)=>x[1]>p[1]?x:p), min=OK.reduce((p,x)=>x[1]<p[1]?x:p);
  const pp=(x,y)=>{const d=x-y;return `${d>0?"+":""}${fmt(d,1)} pp`;};
  document.getElementById("pobcards").innerHTML=
    `<div style="--c:#ffb000"><div class="nm">ÚLTIMO DATO (${u[0]})</div><div class="pc">${fmt(u[1],1)} %</div><div class="ab">${pp(u[1],a[1])} vs ${a[0]}</div><div class="rg">${ia?pp(u[1],ia[1])+" vs "+ia[0]:""}</div></div>`+
    (hayInd?(()=>{const ks=Object.keys(IND), lab=L.filter(x=>IND[x]!=null), uI=lab[lab.length-1], aI=lab[lab.length-2], mxI=lab.reduce((a,b)=>IND[b]>IND[a]?b:a);
      return `<div style="--c:#ffffff"><div class="nm">INDIGENCIA (${uI})</div><div class="pc">${fmt(IND[uI],1)} %</div><div class="ab">${pp(IND[uI],IND[aI])} vs ${aI}</div><div class="rg">máximo ${fmt(IND[mxI],1)} % (${mxI})</div></div>`;})():"")+
    `<div style="--c:#ff3b3b"><div class="nm">MÁXIMO 20 AÑOS</div><div class="pc">${fmt(max[1],1)} %</div><div class="rg">${max[0]}</div></div>`+
    `<div style="--c:#00d26a"><div class="nm">MÍNIMO 20 AÑOS</div><div class="pc">${fmt(min[1],1)} %</div><div class="rg">${min[0]}</div></div>`+
    `<div style="--c:#7f8ea3"><div class="nm">GOBIERNOS</div><div class="rg" style="margin-top:6px;line-height:1.7"><span style="color:#7f8ea3">■</span> N. Kirchner · <span style="color:#3a8ee6">■</span> C. Fernández<br><span style="color:#ffb000">■</span> Macri · <span style="color:#00d26a">■</span> A. Fernández · <span style="color:#b388ff">■</span> Milei</div></div>`;
  document.getElementById("npob").textContent=`Porcentaje de personas en hogares con ingresos por debajo de la canasta básica total, por semestre (1S: enero a junio; 2S: julio a diciembre), en los 31 aglomerados urbanos de la EPH. Barras translúcidas (2006-2015): serie comparable de CEDLAS-UNLP, que aplica la metodología actual del INDEC a la EPH con índices de precios alternativos para 2007-2015, cuando el INDEC estuvo intervenido; el 2.º semestre de 2015 no tiene dato. Desde el 2.º trimestre de 2016: serie oficial del INDEC, que se publica en marzo y septiembre. La línea blanca es la indigencia (ingresos por debajo de la canasta básica alimentaria), disponible desde el 2.º semestre de 2016. Fuentes: CEDLAS-UNLP, INDEC (informe de pobreza y datos.gob.ar).`;
}
pobreza();

// Compras de personas humanas
let c13;
function personas(){
  const P=(D.historicos||{}).personas||[];
  if(!P.length){document.getElementById("pph").style.display="none";return;}
  const m=css("--muted"),g=css("--line"),font={family:"IBM Plex Mono",size:11};
  const L=P.map(x=>x[0]), v=P.map(x=>x[1]);
  const idxCepo=L.indexOf("2025-04")>=0?L.indexOf("2025-04"):L.findIndex(k=>k>"2025-04");
  c13?.destroy();
  c13=new Chart(document.getElementById("c13"),{type:"bar",data:{labels:L.map(mesCorto),datasets:[{label:"USD millones",data:v,borderRadius:0,
      backgroundColor:L.map(k=>k===L[L.length-1]?"#3a8ee6":"#ffb000")}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false},lineasVert:{marcas:[[idxCepo,"SALIDA DEL CEPO (14/4/25) · ABR-25 SIN DATO"]]},
      tooltip:{callbacks:{label:it=>`USD ${fmt(it.raw,0)} M`}}},
      scales:{x:{grid:{display:false},ticks:{color:m,font,maxRotation:0,autoSkip:true}},y:{beginAtZero:true,grid:{color:g},ticks:{color:m,font,callback:x=>fmt(x)+" M"}}}},plugins:[lineasVert]});
  const ok=P.filter(x=>x[0]>="2025-05"&&x[1]!=null), tot=ok.reduce((a,x)=>a+x[1],0), u=P[P.length-1], prom=tot/ok.length;
  const anio=u[0].slice(0,4), ytd=P.filter(x=>x[0].startsWith(anio)&&x[1]!=null).reduce((a,x)=>a+x[1],0);
  document.getElementById("nph").textContent=`Último dato: ${mesCorto(u[0])} USD ${fmt(u[1],0)} M. En ${anio}: USD ${fmt(ytd,0)} M. Desde la salida del cepo (may-25): USD ${fmt(tot,0)} M, promedio USD ${fmt(prom,0)} M por mes. Incluye billetes, giros sin fines específicos y pagos con tarjeta en el exterior; antes de abril 2025, con cepo, eran casi solo consumos con tarjeta. Abril 2025 no tiene un dato comparable. Sale una vez por mes, a fin del mes siguiente. Fuente: BCRA, Informe de Evolución del Mercado de Cambios y Balance Cambiario.`;
}
personas();

// Tablas de mercado
function celda(v){
  if(v==null) return '<td class="pc">–</td>';
  const a=Math.min(Math.abs(v)/15,1), base=v>=0?"--good":"--bad";
  return `<td class="pc" style="color:var(${base});background:color-mix(in srgb,var(${base}) ${Math.round(6+a*28)}%,transparent)">${v>0?"+":""}${fmt(v,2)} %</td>`;
}
(function mercadosGlobales(){
  const G=D.mercados||[], t=document.getElementById("tmerc");
  if(!G.some(g=>g.filas.length)){document.getElementById("pmerc").style.display="none";return;}
  const dec=r=>r.precio>=1000?0:r.precio>=100?1:2;
  t.innerHTML=`<thead><tr><th>Activo</th><th style="text-align:left">Unidad</th><th>Último</th><th>Día</th><th>5 días</th><th>1 mes</th><th>En el año</th></tr></thead><tbody>`+
    G.map(g=>`<tr class="grp"><td colspan="7">${g.grupo}</td></tr>`+g.filas.map(r=>`<tr><td class="t">${r.nombre}</td><td class="nm">${r.unidad}</td><td class="val">${fmt(r.precio,dec(r))}</td>${celda(r.d1)}${celda(r.d5)}${celda(r.m1)}${celda(r.ytd)}</tr>`).join("")).join("")+"</tbody>";
  document.getElementById("mercts").textContent="Actualizado: "+D.generado;
})();
(function mercados(){
  const B=D.bonos||[], A=D.adrs||[], cols="<th>Precio</th><th>1 día</th><th>5 días</th><th>1 mes</th><th>En el año</th>";
  if(B.some(g=>g.filas.length)){
    const f2=(v,d=2)=>v==null?"–":fmt(+v,d), vol=v=>v==null?"–":(v>=1e6?fmt(v/1e6,1)+"M":v>=1e3?fmt(v/1e3,0)+"K":fmt(v,0));
    const fv=iso=>{if(!iso) return "–"; const[y,m,d]=iso.split("-"); return `${d}-${["ene","feb","mar","abr","may","jun","jul","ago","sep","oct","nov","dic"][+m-1]}-${y.slice(2)}`;};
    const bp=v=>v==null?'<td class="pc">–</td>':`<td class="pc ${v>0?"up":v<0?"down":""}">${v>0?"+":""}${fmt(v,0)}</td>`;
    const hdr="<th>Ticker</th><th>Ley</th><th>Cupón</th><th>Vencimiento</th><th>Compra</th><th>Venta</th><th>Último</th><th>Día</th><th>TIR</th><th>TNA 180/360</th><th>Dur. mod.</th><th>Convexidad</th><th>Paridad</th><th>Valor técnico</th><th>Vs curva (pb)</th><th>Spread (pb)</th><th>MEP implícito</th><th>Volumen</th>";
    document.getElementById("tbon").innerHTML=`<thead><tr>${hdr}</tr></thead><tbody>`+
      B.map(g=>`<tr class="grp"><td colspan="18">${g.grupo}</td></tr>`+g.filas.map(r=>`<tr data-bono="${r.t}"><td class="t">${r.t}</td><td><span class="ley ${r.ley==="NY"?"ny":""}">${r.ley}</span></td><td>${r.cupon!=null?fmt(r.cupon,3)+" %":"–"}</td><td>${fv(r.vto)}</td>`+
        `<td>${f2(r.bid)}</td><td>${f2(r.ask)}</td><td class="val">${f2(r.precio)}</td><td class="pc ${r.d1>0?"up":r.d1<0?"down":""}">${r.d1!=null?(r.d1>0?"+":"")+fmt(r.d1,2)+" %":"–"}</td>`+
        `<td class="tir">${r.tir!=null?fmt(r.tir,2)+" %":"–"}</td><td>${r.tna!=null?fmt(r.tna,2)+" %":"–"}</td><td>${f2(r.md)}</td><td>${f2(r.conv,1)}</td><td>${r.paridad!=null?fmt(r.paridad,1)+" %":"–"}</td><td>${f2(r.vt)}</td>`+
        `${bp(r.vs_curva)}<td>${r.spread!=null?fmt(r.spread,0):"–"}</td><td>${r.mep?"$ "+fmt(r.mep,2):"–"}</td><td>${vol(r.vol)}</td></tr>`).join("")).join("")+"</tbody>";
    // Flujos pendientes al hacer clic en un bono
    document.querySelectorAll("#tbon tr[data-bono]").forEach(tr=>tr.onclick=()=>{
      const r=B.flatMap(g=>g.filas).find(x=>x.t===tr.dataset.bono); const el=document.getElementById("flujos");
      if(!r||!r.flujos){el.innerHTML="";return;}
      let tc=0,ta=0;
      el.innerHTML=`<div class="phead"><h2>Flujos pendientes de ${r.t} por cada 100 nominales</h2></div><div class="tablewrap"><table class="mkt"><thead><tr><th>Fecha</th><th>Interés</th><th>Amortización</th><th>Total</th></tr></thead><tbody>`+
        r.flujos.map(f=>{tc+=f[1];ta+=f[2];return `<tr><td>${fv(f[0])}</td><td>${fmt(f[1],3)}</td><td>${fmt(f[2],3)}</td><td class="val">${fmt(f[1]+f[2],3)}</td></tr>`;}).join("")+
        `<tr class="grp"><td>Total</td><td>${fmt(tc,2)}</td><td>${fmt(ta,2)}</td><td>${fmt(tc+ta,2)}</td></tr></tbody></table></div>`;
      document.querySelectorAll("#tbon tr[data-bono]").forEach(x=>x.classList.toggle("sel",x===tr));
    });
  } else document.getElementById("pbon").style.display="none";
  if(A.length){
    document.getElementById("tadr").innerHTML=`<thead><tr><th>ADR</th><th style="text-align:left">Empresa</th>${cols}</tr></thead><tbody>`+
      A.map(r=>`<tr><td class="t">${r.t}</td><td class="nm">${r.nombre}</td><td>${fmt(r.precio,2)}</td>${celda(r.d1)}${celda(r.d5)}${celda(r.m1)}${celda(r.ytd)}</tr>`).join("")+"</tbody>";
  } else document.getElementById("padr").style.display="none";
})();

// Escenarios Prob K
(function escenarios(){
  const E=D.escenarios, t=document.getElementById("tesc");
  if(!E||!E.activos||!E.activos.length){document.getElementById("pk").style.display="none";return;}
  const A=E.activos, pct=v=>`${v>0?"+":""}${fmt(v,2)} %`;
  let h=`<thead><tr><th>Prob K</th>${A.map(a=>`<th>${a.nombre}</th><th>Up/Down</th>`).join("")}</tr></thead><tbody>`;
  for(const p of E.filas){
    h+=`<tr><td>${p} %</td>`+A.map(a=>{const sc=a.p0-(a.p0-a.p100)*p/100, dc=a.p0>500?0:2;
      if(a.precio==null) return `<td>${fmt(sc,dc)}</td><td>–</td>`;
      const u=(sc/a.precio-1)*100; return `<td>${fmt(sc,dc)}</td><td class="ud ${u>=0?"pos":"neg"}">${pct(u)}</td>`;}).join("")+`</tr>`;
  }
  h+=`<tr class="hoy"><td>Precio hoy</td>${A.map(a=>`<td>${a.precio!=null?fmt(a.precio,a.p0>500?0:2):(a.fuente==="pendiente"?"configurar":"s/d")}</td><td></td>`).join("")}</tr>`;
  h+=`<tr class="prob"><td>Prob implícita</td>${A.map(a=>{if(a.precio==null) return `<td>–</td><td></td>`;
    const pr=(a.p0-a.precio)/(a.p0-a.p100)*100; return `<td class="pv">${fmt(pr,1)} %</td><td></td>`;}).join("")}</tr></tbody>`;
  t.innerHTML=h;
  document.getElementById("nesc").textContent="Precio de cada escenario interpolado entre tus precios objetivo con 0 % y 100 % de probabilidad (config.json). Up/Down: ganancia o pérdida desde el precio de hoy. Bonos: precio limpio (sin intereses corridos) en dólar cable/CCL (data912). Merval: MSCI Merval (el índice que reemplazó al S&P Merval el 16/10/2026) dividido por el CCL.";
})();

// Reservas netas
(function rnetas(){
  const R=D.reservasNetas, t=document.getElementById("trn");
  if(!R||!R.brutas){document.getElementById("rn").style.display="none";return;}
  const B=R.base, hoy={brutas:R.brutas.valor, encajes:R.encajes?.valor, swap:R.swap?.valor, bis:R.bis, oro:R.oro?.valor, bm:R.base_monetaria?.valor};
  const netas=o=>[o.brutas,o.encajes,o.swap,o.bis].some(v=>v==null)?null:o.brutas-o.encajes-o.swap-o.bis;
  const nH=netas(hoy), nB=netas({brutas:B.brutas,encajes:B.encajes,swap:B.swap,bis:B.bis});
  const tcH=hoy.bm!=null?hoy.bm/hoy.brutas:null, tcB=B.base_monetaria/B.brutas;
  const f=v=>v==null?"s/d":fmt(v,0), neg=v=>v==null?"s/d":"− "+fmt(v,0);
  const d=(a,b)=>a==null||b==null?"":`${a-b>0?"+":""}${fmt(a-b,0)}`;
  const fh=dmy(R.brutas.fecha);
  t.innerHTML=`<thead><tr><th></th><th>${dmy(B.fecha)}</th><th>${fh}</th><th>Diferencia</th></tr></thead><tbody>
   <tr class="tot"><td>Reservas brutas</td><td>${f(B.brutas)}</td><td>${f(hoy.brutas)}</td><td>${d(hoy.brutas,B.brutas)}</td></tr>
   <tr><td class="lbl">Encajes<small>${R.encajes?"al "+dmy(R.encajes.fecha).slice(0,5):""}</small></td><td>${neg(B.encajes)}</td><td>${neg(hoy.encajes)}</td><td></td></tr>
   <tr><td class="lbl">Swap China<small>${R.swap?"CNY "+fmt(R.swap.tc,4):""}</small></td><td>${neg(B.swap)}</td><td>${neg(hoy.swap)}</td><td></td></tr>
   <tr><td class="lbl">BIS, multilaterales y SEDESA<small>bce. ${dmy(R.bis_fecha).slice(0,5)}</small></td><td>${neg(B.bis)}</td><td>${neg(hoy.bis)}</td><td></td></tr>
   <tr class="tot"><td>Reservas netas</td><td class="${nB<0?"neg":"pos"}">${f(nB)}</td><td class="${nH<0?"neg":"pos"}">${f(nH)}</td><td>${d(nH,nB)}</td></tr>
   <tr><td class="lbl">Oro<small>${R.oro?"USD "+fmt(R.oro.precio,0)+"/oz":""}</small></td><td>${f(B.oro)}</td><td>${f(hoy.oro)}</td><td></td></tr>
   <tr><td class="lbl">Base monetaria<small>millones de $</small></td><td>${f(B.base_monetaria)}</td><td>${f(hoy.bm)}</td><td></td></tr>
   <tr class="tot"><td>TC de convertibilidad</td><td>${f(tcB)}</td><td>${f(tcH)}</td><td></td></tr></tbody>`;
  document.getElementById("nrn").textContent="En millones de USD. Encajes: cuenta corriente en moneda extranjera de los bancos en el BCRA, pasada a dólares al mayorista (estimación). Swap: 130.000 M de yuanes al tipo de cambio del día. BIS, multilaterales y SEDESA: dato del balance semanal, cargado en config.json. TC de convertibilidad: base monetaria dividida por reservas brutas.";
})();

function render(){
  const kC=sel,kP=shift(sel,-1);
  const of=k=>D.compras.filter(x=>ym(x.fecha)===k);
  const C=of(kC),P=of(kP);
  const tot=a=>a.reduce((s,x)=>s+x.valor,0), tC=tot(C),tP=tot(P);
  const pct=(a,b)=>b>0?(a/b-1)*100:null, sg=v=>v>0?"+":"";
  const vs=(a,b)=>{const p=pct(a,b);return p===null?`${sg(a-b)}USD ${fmt(a-b,1)} M`:`${sg(p)}${fmt(p,1)} % (${sg(a-b)}${fmt(a-b,1)} M)`;};
  const cls=v=>v>=0?"up":"down";
  const resC=D.reservas.filter(x=>ym(x.fecha)===kC), rU=resC[resC.length-1], rP=D.reservas.filter(x=>ym(x.fecha)===kP).pop();
  const box=(color,k,a)=>`<div class="stat" style="border-top-color:var(${color})"><div class="k"><i style="background:var(${color})"></i>${lab(k)}</div><div class="v ${tot(a)<0?"down":""}">USD ${fmt(tot(a),1)} M</div><div class="n">${a.length} ruedas, promedio ${fmt(a.length?tot(a)/a.length:0,1)} M</div></div>`;
  document.getElementById("stats").innerHTML=
    box("--cur",kC,C)+box("--prev",kP,P)+
    `<div class="stat" style="border-top-color:var(--res)"><div class="k">Variación</div><div class="n" style="margin-top:6px">Contra ${MESES[+kP.slice(5)-1]}: <b class="${cls(tC-tP)}">${vs(tC,tP)}</b></div><div class="n">Reservas: <b>USD ${rU?fmt(rU.valor):"s/d"} M</b>${rU&&rP?` (${sg(rU.valor-rP.valor)}${fmt(rU.valor-rP.valor)} M en el mes)`:""}</div></div>`;

  // Comparativo a la misma rueda
  const r=C.length, aC=tot(C), aP=tot(P.slice(0,r)), nP=P.slice(0,r).length;
  const dif=(a,b)=>{const d=a-b;return `<b class="${cls(d)}">${d>=0?"arriba":"abajo"} por USD ${fmt(Math.abs(d),1)} M${b>0?` (${sg(pct(a,b))}${fmt(pct(a,b),1)} %)`:""}</b>`;};
  const hoyC=C[r-1], hoyP=P[r-1];
  const cmp=document.getElementById("cmp");
  cmp.classList.toggle("neg",aC-aP<0);
  cmp.innerHTML=r?`<h2>Rueda ${r} de ${MESES[+kC.slice(5)-1]} (${dmy(hoyC.fecha)}${hoyC.prov?", provisorio":""})</h2>
    <p class="big">A esta rueda de ${lab(kP).toLowerCase()} el BCRA llevaba USD ${fmt(aP,1)} M; hoy lleva USD ${fmt(aC,1)} M: ${dif(aC,aP)}.</p>
    <div class="rows">
      <div>Solo la rueda ${r}: USD ${fmt(hoyC.valor,1)} M hoy contra ${hoyP?`USD ${fmt(hoyP.valor,1)} M el ${dmy(hoyP.fecha)}`:"sin rueda equivalente el mes anterior"}</div>
      <div>Promedio por rueda: USD ${fmt(aC/r,1)} M hoy contra USD ${fmt(nP?aP/nP:0,1)} M en ${lab(kP).toLowerCase()}</div>
    </div>`:`<p class="big">Todavía no hay ruedas en ${lab(kC)}.</p>`;

  const n=Math.max(C.length,P.length);
  const acc=a=>{let t=0;return a.map(x=>t+=x.valor);};
  const val=a=>mode==="cum"?acc(a):a.map(x=>x.valor);
  const series=[[kP,P,"--prev"],[kC,C,"--cur"]];
  const g=css("--line"),m=css("--muted"),font={family:"IBM Plex Mono",size:11};
  const base={responsive:true,maintainAspectRatio:false,interaction:{mode:"index",intersect:false},
    plugins:{legend:{labels:{color:m,boxWidth:12,font}}},
    scales:{x:{grid:{display:false},ticks:{color:m,font}},y:{grid:{color:g},ticks:{color:m,font,callback:v=>fmt(v)+" M"}}}};
  c1?.destroy();
  c1=new Chart(document.getElementById("c1"),{type:mode==="cum"?"line":"bar",
    data:{labels:Array.from({length:n},(_,i)=>`R${i+1}`),datasets:series.map(([k,a,c])=>({label:lab(k),data:val(a),
      backgroundColor:css(c),borderColor:css(c),borderRadius:3,tension:.25,pointRadius:mode==="cum"?2:0,
      categoryPercentage:.8,barPercentage:.9}))},
    options:{...base,plugins:{...base.plugins,tooltip:{callbacks:{title:it=>`Rueda ${it[0].dataIndex+1}`,
      label:it=>{const r=series[it.datasetIndex][1][it.dataIndex];return r?`${it.dataset.label}: USD ${fmt(it.raw,1)} M (${dmy(r.fecha)}${r.prov?", provisorio":""})`:null;}}}}}});
  document.getElementById("t1").textContent=mode==="cum"?"Compras acumuladas por rueda":"Compras por rueda";

  const R=D.reservas.filter(x=>[kP,kC].includes(ym(x.fecha)));
  c2?.destroy();
  c2=new Chart(document.getElementById("c2"),{type:"line",
    data:{labels:R.map(x=>x.fecha.slice(8)+"/"+x.fecha.slice(5,7)),datasets:[{data:R.map(x=>x.valor),borderColor:css("--res"),backgroundColor:css("--res")+"33",fill:true,borderWidth:2.5,pointRadius:0,tension:.25}]},
    options:{...base,plugins:{legend:{display:false},tooltip:{callbacks:{label:it=>`USD ${fmt(it.raw)} M`}}}}});

}
document.querySelectorAll("[data-mode]").forEach(b=>b.onclick=()=>{mode=b.dataset.mode;document.querySelectorAll("[data-mode]").forEach(x=>x.setAttribute("aria-pressed",x===b));render();});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change",()=>{render();bandas();alimentos();cclmep();meses12();historicos();personas();reservasGob();canasta();pobreza();mepBrasil();salarios();servicios();patentes();escrituras();hacienda();remuneracion();realBrasil();brasilRes();reeleccion();emae();comercio();oro();bigmac();mora();itcrm();rendimientos();bmaReal();jubilacion();panelesExtra();ventasComercio();monitorSectorial();ahorroDestino();salarioMandatos();energia();relativos();inflacion();polymarket();probDefault();sfs();});
render();
function avisos(){const A=D.avisos||[], el=document.getElementById("avisos"); el.innerHTML=A.length?`<section class="panel" style="border-color:var(--bad)"><div class="k" style="color:var(--bad)">Avisos de la última actualización</div><ul class="n" style="margin:6px 0 0;padding-left:18px">${A.map(a=>`<li>${a.replace(/</g,"&lt;")}</li>`).join("")}</ul></section>`:"";}
avisos();

// Pestañas de funciones (estilo terminal)
function verTab(t){
  document.querySelectorAll("[data-sec]").forEach(el=>el.classList.toggle("oculto", t!=="todo" && !el.dataset.sec.split(" ").includes(t)));
  document.querySelectorAll("#fk button").forEach(b=>b.setAttribute("aria-pressed", b.dataset.tab===t));
  window.scrollTo(0,0);
}
document.querySelectorAll("#fk button").forEach(b=>b.onclick=()=>{verTab(b.dataset.tab); history.replaceState(null,"",b.dataset.tab==="todo"?location.pathname:"#"+b.dataset.tab);});

// Tarjetas de resumen: un clic lleva al gráfico principal de ese tema
const DESTINOS=[
  [/compra bcra del d/i,"Compras por rueda"], [/^compras de /i,"Compras del BCRA por mes"],
  [/reservas/i,"Reservas internacionales brutas"], [/riesgo pa/i,["#preel","Probabilidad de default implícita"]],
  [/d[oó]lar minorista|mayorista|bandas?/i,"Bandas cambiarias"],
  [/ipc/i,"#pinf"], [/brecha/i,"Brecha CCL / MEP"]];
function panelDestino(titulo){
  let ds=(DESTINOS.find(([re])=>re.test(titulo))||[])[1]; if(!ds) return null;
  if(!Array.isArray(ds)) ds=[ds];
  const usable=p=>p&&p.style.display!=="none";   // un panel sin datos queda oculto: se pasa al siguiente destino
  for(const d of ds){
    const p=d.startsWith("#")?document.querySelector(d):
      [...document.querySelectorAll(".wrap>section.panel")].find(p=>{const h=p.querySelector(".phead h2"); return h&&h.textContent.trim().startsWith(d);});
    if(usable(p)) return p;
  }
  return null;
}
function irAPanel(p){
  const tab=p.dataset.sec.split(" ")[0], activa=document.querySelector('#fk button[aria-pressed="true"]');
  const actual=activa?activa.dataset.tab:"todo";
  if(p.classList.contains("oculto")||(actual!=="todo"&&!p.dataset.sec.split(" ").includes(actual))){
    verTab(tab); history.replaceState(null,"","#"+tab); if(window.acomodarPaneles) acomodarPaneles();
  }
  setTimeout(()=>{p.scrollIntoView({behavior:"smooth",block:"start"}); p.classList.remove("destacado"); void p.offsetWidth; p.classList.add("destacado");},60);
}
function marcarTarjetas(){
  document.querySelectorAll("#ind>div, #dol>div").forEach(c=>{
    const k=c.querySelector(".k"); if(!k) return;
    const p=panelDestino(k.textContent.trim());
    c.classList.toggle("enlace",!!p);
    if(p){c.setAttribute("role","link"); c.tabIndex=0; c.title="Ver el gráfico de "+(p.querySelector(".phead h2")||{}).textContent;}
  });
}
["ind","dol"].forEach(id=>{const el=document.getElementById(id); if(!el) return;
  const ir=e=>{ if(e.target.closest("select,input,button,a")) return; const c=e.target.closest("#"+id+">div.enlace"); if(!c) return;
    const p=panelDestino(c.querySelector(".k").textContent.trim()); if(p) irAPanel(p); };
  el.addEventListener("click",ir);
  el.addEventListener("keydown",e=>{ if(e.key==="Enter") ir(e); });
  new MutationObserver(marcarTarjetas).observe(el,{childList:true});
});
setTimeout(marcarTarjetas,0);
document.addEventListener("keydown",e=>{ if(e.target.tagName==="SELECT"||e.target.tagName==="INPUT") return; const bs=[...document.querySelectorAll("#fk button")]; const n=e.key==="0"?10:+e.key; if(n>=1&&n<=bs.length) bs[n-1].click(); });
{const h=location.hash.slice(1); if(h&&document.querySelector(`#fk button[data-tab="${h}"]`)) verTab(h);}
// Cinta de cotizaciones
(function cinta(){
  const I=D.indicadores||{}, X=D.dolar||{}, it=[];
  const ult=a=>a&&a.length?a[a.length-1]:null, pre=a=>a&&a.length>1?a[a.length-2]:null;
  const chg=(u,p,dec,suf="")=>{if(!u||!p) return ""; const d=u.valor-p.valor; return `<span class="${d>0?"up":d<0?"down":""}">${d>0?"+":""}${fmt(d,dec)}${suf}</span>`;};
  const add=(n,a,dec)=>{const u=ult(a); if(u) it.push(`<span class="t"><b>${n}</b>${fmt(u.valor,dec)} ${chg(u,pre(a),dec)}</span>`);};
  {const C=D.compras||[]; const u=C[C.length-1]; if(u) it.push(`<span class="t"><b>BCRA COMPRA</b><span class="${u.valor>0?"up":u.valor<0?"down":""}">${u.valor>0?"+":""}${fmt(u.valor,1)} M</span> ${dmy(u.fecha).slice(0,5)}${u.prov?"P":""}</span>`);}
  add("RES",I.reservas,0); add("EMBI",I.riesgo,0); add("A3500",X.mayorista,2); add("MINOR",I.minorista,2); add("TAMAR",I.tamar,2); add("BADLAR",I.badlar,2);
  const B=X.brechas||{}; const cc=ult(B.ccl), mp=ult(B.mep), bl=ult(B.blue);
  if(mp) it.push(`<span class="t"><b>MEP</b>${fmt(mp.precio,2)}</span>`); if(cc) it.push(`<span class="t"><b>CCL</b>${fmt(cc.precio,2)}</span>`); if(bl) it.push(`<span class="t"><b>BLUE</b>${fmt(bl.precio,2)}</span>`);
  (D.bonos||[]).forEach(g=>g.filas.filter(r=>["AL30","GD30","GD35","GD38"].includes(r.t)).forEach(r=>it.push(`<span class="t"><b>${r.t}</b>${fmt(r.precio,2)} <span class="${r.d1>0?"up":r.d1<0?"down":""}">${r.d1!=null?(r.d1>0?"+":"")+fmt(r.d1,2)+"%":""}</span></span>`)));
  (D.adrs||[]).filter(r=>["GGAL","YPF","PAM","BMA"].includes(r.t)).forEach(r=>it.push(`<span class="t"><b>${r.t}</b>${fmt(r.precio,2)} <span class="${r.d1>0?"up":r.d1<0?"down":""}">${r.d1!=null?(r.d1>0?"+":"")+fmt(r.d1,2)+"%":""}</span></span>`));
  // cinta animada: el contenido va dos veces para que el desplazamiento sea continuo
  const el=document.getElementById("tick"), bloque=`<div>${it.join("")}</div>`;
  el.innerHTML=`<div class="tick-track">${bloque}${bloque.replace("<div>",'<div aria-hidden="true">')}</div>`;
  requestAnimationFrame(()=>{const w=el.querySelector(".tick-track>div").offsetWidth; el.style.setProperty("--dur",Math.max(20,w/60)+"s");});  // ~60 px por segundo
})();
(function reloj(){const el=document.getElementById("clk"); const f=()=>{el.textContent=new Date().toLocaleString("es-AR",{day:"2-digit",month:"2-digit",year:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false})+" ART";}; f(); setInterval(f,30000);})();
// Redibuja cuando termina de cargar la tipografía, para que las etiquetas midan bien
if(document.fonts&&document.fonts.ready) document.fonts.ready.then(()=>{render();bandas();alimentos();cclmep();meses12();historicos();personas();reservasGob();canasta();pobreza();mepBrasil();salarios();servicios();patentes();escrituras();hacienda();remuneracion();realBrasil();brasilRes();reeleccion();emae();comercio();oro();bigmac();mora();itcrm();rendimientos();bmaReal();jubilacion();panelesExtra();ventasComercio();monitorSectorial();ahorroDestino();salarioMandatos();energia();relativos();inflacion();polymarket();probDefault();sfs();});
// Recarga la página cada 10 minutos para tomar la última versión generada
// Recarga salteando la caché del navegador (agrega ?t=… al link)
const recargar=()=>location.replace(location.pathname+"?t="+Date.now()+location.hash);
setInterval(()=>{ if(!document.hidden) recargar(); }, 10*60*1000);
// Si hay una versión más nueva publicada, recarga sola al abrir o volver a la pestaña
async function hayNueva(){
  if(location.protocol==="file:") return;
  try{ const r=await fetch(location.pathname+"?chk="+Date.now(),{cache:"no-store"}); const t=await r.text();
    const m=t.match(/"generado":\s*"([^"]+)"/); if(m&&m[1]!==D.generado) recargar(); }catch(e){}
}
hayNueva(); document.addEventListener("visibilitychange",()=>{ if(!document.hidden) hayNueva(); });
</script>
</body>
</html>"""

if __name__ == "__main__":
    main()

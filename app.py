import datetime as dt
import math
import requests
import streamlit as st

# nombre: (ruta en ESPN, días de historial, tipo)
LIGAS = {
    "NBA": ("basketball/nba", 60, "puntos"),
    "MLB (béisbol)": ("baseball/mlb", 60, "beisbol"),
    "NFL": ("football/nfl", 120, "puntos"),
    "NHL": ("hockey/nhl", 60, "hockey"),
    "Premier League": ("soccer/eng.1", 180, "futbol"),
    "LaLiga": ("soccer/esp.1", 180, "futbol"),
    "Serie A": ("soccer/ita.1", 180, "futbol"),
    "Bundesliga": ("soccer/ger.1", 180, "futbol"),
    "Ligue 1": ("soccer/fra.1", 180, "futbol"),
    "Champions League": ("soccer/uefa.champions", 365, "futbol"),
    "Europa League": ("soccer/uefa.europa", 365, "futbol"),
    "Liga MX": ("soccer/mex.1", 180, "futbol"),
}
MINIMO = 3  # partidos mínimos como local / visitante


@st.cache_data(ttl=900)
def partidos(ruta, desde, hasta):
    url = f"https://site.api.espn.com/apis/site/v2/sports/{ruta}/scoreboard"
    rango = f"{desde:%Y%m%d}-{hasta:%Y%m%d}"
    r = requests.get(url, params={"dates": rango, "limit": 1000}, timeout=30)
    r.raise_for_status()
    return r.json().get("events", [])


def equipos(e):
    lista = e["competitions"][0]["competitors"]
    local = next(c for c in lista if c["homeAway"] == "home")
    visita = next(c for c in lista if c["homeAway"] == "away")
    return local, visita


def marcadores(historial, equipo_id, lugar):
    """Lista de (anotados, recibidos) como local o como visitante."""
    salida = []
    for e in historial:
        if not e["status"]["type"].get("completed"):
            continue
        local, visita = equipos(e)
        yo, rival = (local, visita) if lugar == "home" else (visita, local)
        if yo["team"]["id"] == equipo_id:
            salida.append((int(yo["score"]), int(rival["score"])))
    return salida


def media(lista, i):
    return sum(x[i] for x in lista) / len(lista)


def poisson(k, m):
    return math.exp(-m) * m**k / math.factorial(k)


def calcular(tipo, gl, gv):
    """Devuelve prob. de local, empate, visitante y extras."""
    extras = {}
    if tipo == "puntos":
        z = (gl - gv) / 13.5  # variación típica del margen
        pl = 0.5 * (1 + math.erf(z / math.sqrt(2)))
        return pl, 0, 1 - pl, extras
    tabla = {(a, b): poisson(a, gl) * poisson(b, gv) for a in range(30) for b in range(30)}
    total = sum(tabla.values())
    suma = lambda cond: sum(p for (a, b), p in tabla.items() if cond(a, b)) / total
    pl = suma(lambda a, b: a > b)
    pe = suma(lambda a, b: a == b)
    pv = suma(lambda a, b: a < b)
    if tipo in ("hockey", "beisbol"):
        extras["Local -1.5 (run/puck line)"] = suma(lambda a, b: a - b > 1.5)
        extras["Visitante -1.5 (run/puck line)"] = suma(lambda a, b: b - a > 1.5)
    if tipo == "beisbol":  # no hay empates: se reparte
        return pl + pe / 2, 0, pv + pe / 2, extras
    if tipo == "hockey":  # el empate se decide en tiempo extra
        return pl + pe / 2, 0, pv + pe / 2, extras
    extras["Ambos marcan"] = suma(lambda a, b: a > 0 and b > 0)
    extras["Más de 2.5 goles"] = suma(lambda a, b: a + b > 2.5)
    return pl, pe, pv, extras


def prob_alta(tipo, liga, total, linea):
    """Probabilidad de que el total supere la línea."""
    if tipo == "puntos":
        desviacion = 18 if liga == "NBA" else 13.5
        return 0.5 * (1 - math.erf((linea - total) / (desviacion * math.sqrt(2))))
    return 1 - sum(poisson(k, total) for k in range(int(linea) + 1))


def goleadores(historial, equipo_id, esperados):
    """Fútbol: probabilidad estimada de que un jugador anote."""
    goles, total = {}, 0
    for e in historial:
        for d in e["competitions"][0].get("details", []):
            if not d.get("scoringPlay") or d.get("ownGoal") or d.get("shootout"):
                continue
            if d.get("team", {}).get("id") != equipo_id:
                continue
            total += 1
            for a in d.get("athletesInvolved", [])[:1]:
                goles[a["displayName"]] = goles.get(a["displayName"], 0) + 1
    top = sorted(goles.items(), key=lambda x: -x[1])[:3]
    return [(n, g, 1 - math.exp(-esperados * g / total)) for n, g in top]


def analizar(liga, fecha):
    ruta, dias, tipo = LIGAS[liga]
    hoy = dt.date.today()
    historial = partidos(ruta, hoy - dt.timedelta(days=dias), hoy - dt.timedelta(days=1))
    filas = []
    for e in partidos(ruta, fecha, fecha):
        if e["status"]["type"]["state"] != "pre":
            continue
        local, visita = equipos(e)
        l = marcadores(historial, local["team"]["id"], "home")
        v = marcadores(historial, visita["team"]["id"], "away")
        if len(l) < MINIMO or len(v) < MINIMO:
            continue
        gl = (media(l, 0) + media(v, 1)) / 2  # marcador esperado del local
        gv = (media(v, 0) + media(l, 1)) / 2  # marcador esperado del visitante
        pl, pe, pv, extras = calcular(tipo, gl, gv)
        nl, nv = local["team"]["displayName"], visita["team"]["displayName"]
        prob, pick = max((pl, f"Gana {nl}"), (pe, "Empate"), (pv, f"Gana {nv}"))
        filas.append({
            "liga": liga, "partido": f"{nv} en {nl}", "pick": pick, "prob": prob,
            "marcador": f"{nl} {gl:.1f} - {gv:.1f} {nv}",
            "total": gl + gv, "margen": gl - gv, "local": nl,
            "extras": extras, "muestra": min(len(l), len(v)),
            "tipo": tipo, "id": e.get("id", nl + nv),
            "anotadores": (goleadores(historial, local["team"]["id"], gl)
                           + goleadores(historial, visita["team"]["id"], gv))
                          if tipo == "futbol" else [],
        })
    return filas


st.title("📊 Mis datos deportivos")
ligas = st.multiselect("Ligas", list(LIGAS), default=["NBA", "NHL", "Premier League"])
fecha = st.date_input("Fecha de los partidos", dt.date.today())
minima = st.slider("Probabilidad mínima (%)", 0, 90, 55)

if st.button("Analizar"):
    filas = []
    for liga in ligas:
        try:
            filas += analizar(liga, fecha)
        except Exception as error:
            st.warning(f"{liga}: no se pudo revisar ({error})")
    st.session_state["filas"] = filas

if "filas" in st.session_state:
    filas = sorted([f for f in st.session_state["filas"] if f["prob"] * 100 >= minima],
                   key=lambda f: -f["prob"])
    if not filas:
        st.info("No hay partidos que cumplan el filtro. Prueba otra fecha o baja el mínimo.")
    for f in filas:
        with st.container(border=True):
            st.subheader(f["partido"])
            st.write(f"**{f['pick']}**: {f['prob']:.0%} · {f['liga']}")
            st.write(f"Marcador estimado: {f['marcador']}")
            st.write(f"Total estimado: {f['total']:.1f} · Línea estimada de {f['local']}: {-f['margen']:+.1f}")
            for nombre, p in f["extras"].items():
                st.write(f"{nombre}: {p:.0%}")
            for nombre, goles, p in f["anotadores"]:
                st.write(f"⚽ {nombre} anota: {p:.0%} ({goles} goles en el historial)")
            linea = st.number_input("Línea de alta/baja de tu casa", value=round(f["total"]) + 0.5,
                                    step=1.0, key=f"linea{f['id']}")
            alta = prob_alta(f["tipo"], f["liga"], f["total"], linea)
            st.write(f"Alta: {alta:.0%} · Baja: {1 - alta:.0%}")
            st.caption(f"Basado en al menos {f['muestra']} partidos por equipo.")

st.caption("Estimaciones simples. No consideran lesiones ni garantizan resultados.")

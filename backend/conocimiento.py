"""Conocimiento verificado de Rutas/Itinerarios y Transporte (documentos curados
por el equipo de Manabía, noviembre 2026). Se usa de dos maneras:
  1) Mana sin IA: devuelve el bloque de la guía que mejor responde (texto tal cual).
  2) Mana con Claude: Claude solo recibe estos bloques + la base de datos y elige
     cuáles mostrar; el contenido que ve el visitante sale SIEMPRE de aquí."""
import json, os, re, math
from data import normalizar

_RUTA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guias.json")

def _tabla_a_lineas(b):
    head, out = b["head"], []
    for r in b["rows"]:
        if len(head) >= 2 and normalizar(head[0]) in ("dia",):
            etiqueta = f"**Día {r[0]}**"
        else:
            etiqueta = f"**{r[0]}**"
        resto = [f"{head[i]}: {r[i]}" for i in range(1, len(r)) if r[i]]
        out.append("- " + etiqueta + (" — " + " · ".join(resto) if resto else ""))
    return out

def _cargar():
    with open(_RUTA, encoding="utf-8") as f:
        datos = json.load(f)
    chunks = []
    for fuente, guia in datos.items():
        seccion, actual = "", None
        n = 0
        for b in guia["bloques"]:
            if b["t"] == "h":
                seccion = b["x"]
                continue
            if b["t"] == "q":
                n += 1
                actual = {"id": f"{fuente[0]}{n}", "fuente": fuente, "seccion": seccion,
                          "pregunta": b["x"], "intro": "", "detalle": [], "plano": []}
                chunks.append(actual)
                continue
            if actual is None:
                continue
            if b["t"] == "a":
                actual["intro"] = b["x"]
                actual["plano"].append(b["x"])
            elif b["t"] == "p":
                actual["detalle"].append(b["x"])
                actual["plano"].append(b["x"])
            elif b["t"] == "li":
                actual["detalle"].append("- " + b["x"])
                actual["plano"].append(b["x"])
            elif b["t"] == "tab":
                lineas = _tabla_a_lineas(b)
                actual["detalle"].extend(lineas)
                actual["plano"].extend(l[2:] for l in lineas)
    for c in chunks:
        c["texto"] = c["intro"] + ("\n" + "\n".join(c["detalle"]) if c["detalle"] else "")
        c["plano_txt"] = f'{c["seccion"]}. {c["pregunta"]}. ' + " ".join(c["plano"])
    return chunks

CHUNKS = _cargar()
CHUNKS_POR_ID = {c["id"]: c for c in CHUNKS}

_STOP = set("a al algo ante con contra cual cuales cuando de del desde donde el ella ellos en entre es esa ese eso esta este esto la las le les lo los me mi mis muy no nos o para pero por que se si sin sobre su sus te tu tus un una unas uno unos y ya yo hay puedo puede quiero quisiera dime como cuanto cuantos cuanta cuantas voy vamos tengo tenemos ir ver hacer sera ser precio precios cuesta cuestan costo costos cuanto".split())

_SINONIMOS = {
    "autobus": "bus", "buses": "bus", "bus": "bus", "colectivo": "bus",
    "avion": "vuelo", "aereo": "vuelo", "aeropuerto": "vuelo", "volar": "vuelo", "vuelos": "vuelo",
    "auto": "carro", "coche": "carro", "vehiculo": "carro", "manejar": "carro", "conducir": "carro", "gasolina": "gasolina",
    "romantico": "pareja", "romantica": "pareja", "novia": "pareja", "novio": "pareja", "esposa": "pareja", "esposo": "pareja", "luna": "pareja",
    "ninos": "familia", "hijos": "familia", "ninas": "familia", "chicos": "familia", "familiar": "familia", "familias": "familia",
    "abuelos": "mayores", "adultos": "mayores", "adulto": "mayores", "abuelo": "mayores", "padres": "mayores", "tercera": "mayores", "mayor": "mayores", "ancianos": "mayores", "viejitos": "mayores", "mayores": "mayores",
    "itinerario": "ruta", "itinerarios": "ruta", "recorrido": "ruta", "rutas": "ruta", "plan": "ruta", "programa": "ruta",
    "pasajes": "pasaje", "boleto": "pasaje", "boletos": "pasaje", "tarifas": "tarifa", "precios": "precio", "costo": "precio", "costos": "precio", "cuesta": "precio", "cuestan": "precio",
    "horarios": "horario", "abre": "horario", "abierto": "horario", "cierra": "horario",
    "tricimoto": "tricimoto", "tricimotos": "tricimoto", "mototaxi": "tricimoto", "mototaxis": "tricimoto", "moto": "tricimoto",
    "bicitaxi": "bicitaxi", "bicitaxis": "bicitaxi", "triciclo": "bicitaxi",
    "taxis": "taxi", "camioneta": "camioneta", "camionetas": "camioneta",
    "epoca": "epoca", "temporada": "epoca", "invierno": "epoca", "verano": "epoca", "lluvia": "epoca", "lluvias": "epoca", "clima": "epoca",
    "ballenas": "ballenas", "feriado": "feriado", "feriados": "feriado", "finde": "feriado", "semana": "semana", "semanal": "semana",
    "extranjero": "extranjero", "turista": "extranjero",
    "seguridad": "precauciones", "peligro": "precauciones", "precaucion": "precauciones", "recomendaciones": "precauciones", "consejos": "precauciones", "cuidado": "precauciones",
    "hospedarme": "hospedar", "hospedaje": "hospedar", "dormir": "hospedar", "quedarme": "hospedar", "alojarme": "hospedar", "base": "hospedar",
    "moverme": "mover", "muevo": "mover", "muevo": "mover", "movemos": "mover", "viaje": "ruta", "viajar": "ruta", "vacaciones": "ruta", "paseo": "ruta", "turistico": "ruta", "movilizo": "mover", "moverse": "mover", "movilizarme": "mover", "desplazarme": "mover",
    "llegar": "llegar", "llego": "llegar", "llegamos": "llegar", "ir": "llegar",
    "tiempo": "tiempo", "demora": "tiempo", "demoro": "tiempo", "tarda": "tiempo", "distancia": "tiempo", "horas": "tiempo",
}
_NUM = {"1": "uno", "2": "dos", "3": "tres", "4": "cuatro", "7": "siete", "una": "uno", "un": "uno", "dos": "dos", "tres": "tres", "cuatro": "cuatro", "siete": "siete"}

def _tokens(texto):
    out = []
    for w in re.findall(r"[a-z0-9]+", normalizar(texto)):
        if w in _STOP:
            continue
        w = _SINONIMOS.get(w, w)
        if len(w) > 3 and w.endswith("s") and w not in _SINONIMOS.values():
            w = w[:-1]
        out.append(w)
    return out

def _expandir_dias(texto_norm):
    """'2 dias', 'dos dias', 'un dia', 'fin de semana', '1 semana' -> etiquetas estables."""
    extra = []
    m = re.search(r"\b(1|un|uno|una)\s+dia\b", texto_norm)
    if m or "en el dia" in texto_norm or "solo un dia" in texto_norm or "un dia" in texto_norm:
        extra.append("dia_1")
    if re.search(r"\b(2|dos)\s+dias\b", texto_norm) or "fin de semana" in texto_norm:
        extra.append("dia_2")
    if re.search(r"\b(3|tres)\s+dias\b", texto_norm):
        extra.append("dia_3")
    if re.search(r"\b(4|cuatro)\s+dias\b", texto_norm):
        extra.append("dia_4")
    if re.search(r"\b(7|siete)\s+dias\b|\buna semana\b|\b1 semana\b|\bsemana entera\b", texto_norm):
        extra.append("dia_7")
    return extra

# Etiquetas de día por sección (para que "2 días" encuentre la sección correcta)
_SECCION_DIAS = {"si tienes un dia": "dia_1", "si tienes dos dias": "dia_2", "si tienes tres dias": "dia_3", "si tienes una semana": "dia_7"}

_DOC_TOKENS = {}
_DF = {}
def _indexar():
    for c in CHUNKS:
        toks = _tokens(c["plano_txt"])
        sec = _SECCION_DIAS.get(normalizar(c["seccion"]))
        extra = [sec] * 3 if sec else []
        if "cuatro dias" in normalizar(c["pregunta"] + c["intro"]) or "feriado largo" in normalizar(c["pregunta"]):
            extra += ["dia_4"] * 3
        c_tokens = toks + extra
        # lo que dice la pregunta y la sección pesa más
        c_tokens += _tokens(c["pregunta"]) * 2 + _tokens(c["seccion"])
        _DOC_TOKENS[c["id"]] = c_tokens
        for t in set(c_tokens):
            _DF[t] = _DF.get(t, 0) + 1
_indexar()
_N = len(CHUNKS)

# Palabras que indican que la persona pregunta por rutas o por transporte
# (si no aparece ninguna, no se busca en la guía: así "hotel en Jama" sigue yendo a la base de datos).
_INTENCION = {"ruta", "bus", "vuelo", "carro", "gasolina", "tricimoto", "bicitaxi", "camioneta", "pasaje", "tarifa", "precio", "mover", "llegar",
              "semana", "feriado", "epoca", "precauciones", "horario", "dia_1", "dia_2", "dia_3", "dia_4", "dia_7", "tiempo", "ballenas", "peaje"}

def intencion_guia(texto):
    tn = normalizar(texto)
    toks = set(_tokens(texto)) | set(_expandir_dias(tn))
    if "dia_1" in toks or "dia_2" in toks or "dia_3" in toks or "dia_4" in toks or "dia_7" in toks:
        return True
    if re.search(r"\b(precio|precios|cuesta|cuestan|costo|entrada|tarifa|tarifas|horario|horarios|abre|cierra)\b", tn):
        return True
    # "pareja/familia/mayores" cuentan solo junto con viaje/ruta/plan (que se vuelven "ruta")
    if toks & {"pareja", "familia", "mayores"} and "ruta" in toks:
        return True
    return bool(toks & _INTENCION)

def buscar_guia(texto, k=3):
    """Devuelve [(puntaje, chunk)] ordenados. Puntaje = suma de idf de las palabras en común."""
    tn = normalizar(texto)
    q = set(_tokens(texto)) | set(_expandir_dias(tn))
    if not q:
        return []
    res = []
    for c in CHUNKS:
        dt = _DOC_TOKENS[c["id"]]
        score = 0.0
        for t in q:
            if t in dt:
                tf = 1 + math.log(dt.count(t))
                score += tf * math.log(1 + _N / _DF.get(t, 1))
        if score and c["id"] == "r22" and re.search(r"\b(precio|precios|cuesta|cuestan|costo|entrada|tarifa|tarifas|horario|horarios|abre|cierra|hora)\b", tn):
            score += 6   # preguntas de precio/horario de un lugar -> tabla de horarios y tarifas
        if score:
            res.append((score, c))
    res.sort(key=lambda x: -x[0])
    return res[:k]

def render_chunk(c, con_pregunta=False):
    return c["texto"]


_RELLENO_GENERAL = {"norte", "manabi", "recomendada", "recomendado", "recomendar", "recomienda", "sugerida", "sugerido", "mejor", "mejores", "informacion", "info", "quiero", "ver", "saber", "conocer", "turistica", "turistico"}

def es_pregunta_general_de_rutas(texto):
    """'Rutas recomendadas norte de Manabí', 'itinerarios', 'quiero una ruta' -> presentación general."""
    toks = [t for t in _tokens(texto) if t not in _RELLENO_GENERAL]
    return bool(toks) and set(toks) == {"ruta"}

def chunks_presentacion_rutas():
    return [CHUNKS_POR_ID[i] for i in ("r1", "r2") if i in CHUNKS_POR_ID]


def grupo_de_viaje(texto):
    """'viaje en familia / en pareja / con mis padres' SIN número de días -> 'familia' | 'pareja' | 'mayores'."""
    tn = normalizar(texto)
    if _expandir_dias(tn):
        return None
    toks = set(_tokens(texto))
    if "ruta" not in toks:
        return None
    resto = [t for t in toks if t not in {"ruta", "pareja", "familia", "mayores", "norte", "manabi"} and t not in _RELLENO_GENERAL]
    if resto:
        return None
    for g in ("pareja", "familia", "mayores"):
        if g in toks:
            return g
    return None


_GENERICAS = {"pasaje", "pasajes", "cuanto", "cuesta", "cuestan", "precio", "precios", "horario", "horarios", "bus", "buses", "ruta", "rutas", "llegar", "llego", "tiempo", "tarda", "demora",
              "gasolina", "viaje", "desde", "hasta", "como", "voy", "norte", "manabi", "tarifa", "tarifas", "carro", "gasto", "gastaria", "cuanta", "quiero", "saber", "dime", "para", "abre", "cierra"}

def texto_filtrado(c, consulta):
    """Para tablas largas (pasajes, horarios, gasolina): si la persona nombra ciudades o lugares,
    muestra solo las filas que los mencionan (texto tal cual está en la guía)."""
    filas = [l for l in c["detalle"] if l.startswith("- **")]
    if len(filas) < 4:
        return c["texto"]
    palabras = [w for w in re.findall(r"[a-z0-9]+", normalizar(consulta)) if len(w) >= 4 and w not in _GENERICAS and w not in _STOP]
    if not palabras:
        return c["texto"]
    puntos = [(sum(1 for w in palabras if w in normalizar(l)), l) for l in filas]
    mejor = max(p for p, _ in puntos)
    if mejor == 0:
        return c["texto"]
    ok = [l for p, l in puntos if p == mejor] if mejor >= 2 else [l for p, l in puntos if p >= 1]
    if len(ok) == len(filas):
        return c["texto"]
    otras = [l for l in c["detalle"] if not l.startswith("- **")]
    return c["intro"] + "\n" + "\n".join(ok) + ("\n" + "\n".join(otras) if otras else "")


def pide_transporte_o_precio(texto):
    """True si la pregunta es claramente de cómo llegar/moverse o de precios de transporte:
    en ese caso la guía curada gana a la lista de cooperativas de la base de datos."""
    tn = normalizar(texto)
    toks = set(_tokens(texto))
    if toks & {"bus", "vuelo", "carro", "gasolina", "pasaje", "tricimoto", "bicitaxi", "camioneta", "llegar"}:
        return True
    return bool(re.search(r"\b(taxi|taxis)\b", tn) and re.search(r"\b(precio|cuesta|cuestan|costo|tarifa|tarifas|cuanto)\b", tn))


# ═════════════════════════ Textos de la página (preguntas frecuentes, cultura, cantones, legal…) ═════════════════════════
# Se generan desde frontend/index.html (MODALES_FOOTER y FAQ_DATOS) y se guardan en sitio.json.
# Son contenido propio de Manabía: Mana los usa como conocimiento verificado.
_RUTA_SITIO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sitio.json")
_MAX_CHUNK = 1500

def _cargar_sitio():
    try:
        with open(_RUTA_SITIO, encoding="utf-8") as f:
            sitio = json.load(f)
    except Exception:
        return []
    out = []
    for i, it in enumerate(sitio.get("faq", {}).get("items", []), 1):
        out.append({"id": f"faq{i}", "doc": "faq", "tipo": "faq", "titulo": "Preguntas frecuentes",
                    "seccion": "", "pregunta": it["q"], "texto": it["a"]})
    for clave, d in sitio.items():
        if clave == "faq":
            continue
        grupo, n = [], 0
        def cerrar():
            nonlocal grupo, n
            if grupo:
                n += 1
                titulos = [t for t, _ in grupo if t]
                out.append({"id": f"{clave}_{n}", "doc": clave, "tipo": d["tipo"], "titulo": d["titulo"],
                            "seccion": titulos[0] if titulos else "", "pregunta": d["titulo"] + (": " + titulos[0] if titulos else ""),
                            "texto": "\n\n".join((f"**{t}**\n" if t else "") + x for t, x in grupo)})
                grupo = []
        for s in d["secciones"]:
            largo = sum(len(x) for _, x in grupo)
            if grupo and largo + len(s["x"]) > _MAX_CHUNK:
                cerrar()
            grupo.append((s["t"], s["x"]))
        cerrar()
    return out

SITIO = _cargar_sitio()
SITIO_POR_ID = {c["id"]: c for c in SITIO}

_SIN_SITIO = {"gratis": "gratuito", "cobran": "gratuito", "cobra": "gratuito", "pagar": "gratuito", "costo": "gratuito",
              "registro": "registrar", "registrarme": "registrar", "cuenta": "registrar", "inscribir": "registrar",
              "negocio": "negocio", "emprendimiento": "negocio", "empresa": "negocio", "local": "negocio", "publicitar": "negocio", "promocionar": "negocio",
              "montubio": "montubio", "montuvio": "montubio", "montuvia": "montubio", "montubia": "montubio", "montubios": "montubio", "montuvios": "montubio",
              "comida": "gastronomia", "platos": "gastronomia", "plato": "gastronomia", "tipico": "gastronomia", "tipica": "gastronomia", "tipicos": "gastronomia", "tipicas": "gastronomia", "comer": "gastronomia", "cocina": "gastronomia",
              "ancestral": "ancestral", "ancestrales": "ancestral", "arqueologia": "arqueologico", "arqueologica": "arqueologico", "arqueologicos": "arqueologico", "ceramica": "arqueologico",
              "correo": "contacto", "email": "contacto", "escribir": "contacto", "whatsapp": "contacto", "telefono": "contacto", "contactar": "contacto",
              "datos": "privacidad", "privacidad": "privacidad", "cookies": "cookies", "terminos": "terminos", "condiciones": "terminos", "legal": "terminos",
              "copla": "amorfino", "coplas": "amorfino", "versos": "amorfino", "poesia": "amorfino",
              "poner": "negocio", "agregar": "negocio", "incluir": "negocio", "aparecer": "negocio", "publicar": "negocio", "movil": "celular", "telefono_movil": "celular", "app": "celular", "aplicacion": "celular"}
_STOP_S = _STOP | {"sobre", "acerca", "cuentame", "cuenta", "dime", "puedes", "pueden", "decir", "saber", "conocer", "hablame", "explicame", "explica", "informacion", "info",
                   "pagina", "sitio", "plataforma", "web", "manabi", "norte", "region", "zona", "mana", "quien", "quienes", "es", "son", "fue", "era", "cual", "tiene", "tienen", "hace", "hacer", "esta", "estan"}

def _tok_s(texto):
    out = []
    for w in re.findall(r"[a-z0-9]+", normalizar(texto)):
        if w in _STOP_S or len(w) < 3:
            continue
        w = _SIN_SITIO.get(w, w)
        if len(w) > 4 and w.endswith("s"):
            w = w[:-1]
        out.append(w)
    return out

_S_TOK, _S_DF = {}, {}
for _c in SITIO:
    _t = _tok_s(_c["texto"]) + _tok_s(_c["pregunta"]) * 3 + _tok_s(_c["titulo"]) * 2 + _tok_s(_c["seccion"]) * 2
    _S_TOK[_c["id"]] = _t
    for _w in set(_t):
        _S_DF[_w] = _S_DF.get(_w, 0) + 1
_SN = max(len(SITIO), 1)

def buscar_sitio(texto, k=4):
    """[(puntaje, chunk)] de los textos de la página que mejor responden. Puntaje = suma de idf de las palabras en común."""
    q = set(_tok_s(texto))
    if not q:
        return []
    res = []
    for c in SITIO:
        dt = _S_TOK[c["id"]]
        s = 0.0
        for t in q:
            if t in dt:
                s += (1 + math.log(dt.count(t))) * math.log(1 + _SN / _S_DF.get(t, 1))
        if s:
            res.append((s, c))
    res.sort(key=lambda x: -x[0])
    return res[:k]

# Preguntas de conocimiento (qué es, historia, cultura…): no son búsquedas de un lugar.
_RE_INFO = re.compile(
    r"\b(que es|que son|que significa|significa|significado|quien fue|quienes son|quien es|quienes|historia|historico|origen|orige?nes|"
    r"cuentame|hablame|explicame|cuenta|curiosidad(es)?|sabias|dato(s)? curioso(s)?|por que|como se (hace|prepara|baila|dice|llama|celebra)|"
    r"tradicion(es)?|costumbre(s)?|cultura(l|s)?|leyenda(s)?|mito(s)?|montubi[oa]s?|montuvi[oa]s?|ancestral(es)?|arqueolog\w*|amorfino(s)?|"
    r"gente|idioma|dialecto|artesania(s)?|fiesta(s)? tradicional|plato(s)? tipico(s)?|comida tipica|de que trata|como funciona|"
    r"ropa|llevar|llevo|empacar|maleta|clima|temperatura|hace frio|hace calor|mejor epoca|cuando ir|cuando viajar|temporada|llueve|lluvia|seguro para|es seguro|seguridad|peligros[oa]|vale la pena|mosquitos?|repelente|bloqueador|vacunas?|propina|moneda|dolares|oleaje|marea|nadar|diferencia entre|que lleva|cuantos dias|presupuesto|manta|montecristi|portoviejo|esmeraldas|guayaquil|es gratis|gratis|gratuito|privacidad|cookies|terminos|condiciones|registrar(me)?|mi negocio|mi hotel|mi restaurante|anunciar|aliado(s)?|contactar|contacto|correo|quienes somos)\b")

def pide_conocimiento(texto):
    return bool(_RE_INFO.search(normalizar(texto)))


def cobertura_sitio(texto, c):
    """Fracción de las palabras de la pregunta que aparecen en el texto de la página (0 a 1)."""
    q = set(_tok_s(texto))
    if not q:
        return 0.0
    dt = set(_S_TOK[c["id"]])
    return sum(1 for t in q if t in dt) / len(q)

def mejor_candidato_sitio(texto, k=4):
    """Como buscar_sitio, pero ordena primero por cobertura de la pregunta y luego por puntaje."""
    c = buscar_sitio(texto, 8)
    c.sort(key=lambda x: -x[0] * (0.5 + cobertura_sitio(texto, x[1])))
    return c[:k]

def bloque_relevante(texto, c):
    """Si el texto tiene varios apartados (por ejemplo 'El viche', 'El corviche', 'La tonga'), devuelve solo
    el que más se parece a la pregunta; si no hay uno claro, el texto completo."""
    bloques = [b for b in c["texto"].split("\n\n") if b.strip()]
    if len(bloques) < 3:
        return c["texto"]
    q = set(_tok_s(texto))
    puntos = [(len(q & set(_tok_s(b))), b) for b in bloques]
    mejor = max(p for p, _ in puntos)
    if mejor == 0 or sum(1 for p, _ in puntos if p == mejor) != 1:
        return c["texto"]
    return next(b for p, b in puntos if p == mejor)

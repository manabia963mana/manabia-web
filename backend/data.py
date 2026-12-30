import pandas as pd
import requests
import time
from io import StringIO

SHEETS = {
    "lugares": "https://docs.google.com/spreadsheets/d/e/2PACX-1vSyU7JFnYAE1WvoH1HGbwOzIQyjkdFJrzuGQ0T0xHxh3iqtYpOHXmH1vj5Casg3oxWZEL8OBSFFPSUd/pub?gid=662364550&single=true&output=csv",
    "eventos": "https://docs.google.com/spreadsheets/d/e/2PACX-1vSyU7JFnYAE1WvoH1HGbwOzIQyjkdFJrzuGQ0T0xHxh3iqtYpOHXmH1vj5Casg3oxWZEL8OBSFFPSUd/pub?gid=702277477&single=true&output=csv",
    "cantones": "https://docs.google.com/spreadsheets/d/e/2PACX-1vSyU7JFnYAE1WvoH1HGbwOzIQyjkdFJrzuGQ0T0xHxh3iqtYpOHXmH1vj5Casg3oxWZEL8OBSFFPSUd/pub?gid=0&single=true&output=csv",
    "comunidad": "https://docs.google.com/spreadsheets/d/e/2PACX-1vTlaKpITkeXMq49lTCZ07fbnHL3WYAP7oacsSrWrxTCKsk4GgZPWVjL6dq_m_nK5JYW8nwDYZIf6qlc/pub?gid=32821269&single=true&output=csv"
}

# Caché en memoria: evita releer todo el Sheet en cada visita si ya se leyó hace
# poco. TTL corto (90s) para que los cambios en el Sheet sigan reflejándose casi
# en vivo, pero sin pedirle a Google los mismos datos una y otra vez en segundos.
_CACHE = {}
_CACHE_TTL_SEGUNDOS = 90

def cargar_hoja(nombre):
    ahora = time.time()
    if nombre in _CACHE:
        df_cacheado, guardado_en = _CACHE[nombre]
        if ahora - guardado_en < _CACHE_TTL_SEGUNDOS:
            return df_cacheado
    try:
        url = SHEETS[nombre]
        response = requests.get(url, timeout=15)
        response.raise_for_status()
        response.encoding = 'utf-8'
        df = pd.read_csv(StringIO(response.text), encoding='utf-8')
        df = df.dropna(how="all")
        # Limpiar nombres de columnas de BOM y espacios
        df.columns = [c.strip().replace('\ufeff', '').replace('\u00c3\u00b3', 'ó').replace('\u00c3\u00a9', 'é').replace('\u00c3\u00a1', 'á') for c in df.columns]
        print(f"Columnas en {nombre}: {list(df.columns[:8])}")
        _CACHE[nombre] = (df, ahora)
        return df
    except Exception as e:
        print(f"Error cargando {nombre}: {e}")
        # Si falla la lectura pero hay una versión en caché (aunque esté vencida),
        # mejor devolver esa que dejar la página sin datos por completo.
        if nombre in _CACHE:
            return _CACHE[nombre][0]
        return pd.DataFrame()

def normalizar(texto):
    if not texto:
        return ""
    texto = str(texto)
    reemplazos = {
        'á':'a','é':'e','í':'i','ó':'o','ú':'u',
        'Á':'A','É':'E','Í':'I','Ó':'O','Ú':'U',
        'ñ':'n','Ñ':'N',
        # Encodings rotos comunes
        'Ã¡':'a','Ã©':'e','Ã­':'i','Ã³':'o','Ãº':'u',
        'Ã±':'n','Ã':'',
    }
    for orig, repl in reemplazos.items():
        texto = texto.replace(orig, repl)
    return texto.lower().strip()

# Palabras clave frecuentes que Mana reconoce — se usan como diccionario de referencia
# para corregir errores de tipeo comunes (letras faltantes, cambiadas o de más).
PALABRAS_CONOCIDAS = {
    "como", "que", "donde", "cuando", "cual", "cuales", "quien", "porque",
    "hola", "gracias", "quiero", "necesito", "busco", "tener", "informacion",
    "llegar", "ballenas", "ballena", "clima", "temperatura", "rutas", "ruta",
    "seguridad", "hospedaje", "hotel", "restaurante", "restaurantes", "playa",
    "playas", "ceviche", "cultura", "deporte", "deportes", "naturaleza",
    "eventos", "evento", "pedernales", "jama", "canoa", "sanvicente",
    "bahia", "sucre", "chone", "caraquez", "familia", "pareja", "semana",
    "dias", "dia", "gastronomia", "turismo", "guia", "mapa",
    "canton", "cantones", "parroquia", "parroquias", "pertenece",
}

# Nombres propios o palabras reales que el corrector NO debe tocar ("Iche" se volvía "ceviche").
PALABRAS_PROTEGIDAS = {"hostal", "hostales", "hosteria", "hosterias", "francia", "iche", "mana", "manabia", "viche", "fuegos", "tonga", "corviche", "chame", "tasaste", "cojimies", "muchacho", "segua", "quito", "bus", "buses", "guayaquil", "manta", "cuenca", "portoviejo", "taxi", "taxis", "vuelo", "vuelos", "avion", "carro", "auto", "peaje", "gasolina", "tricimoto", "tricimotos", "pasaje", "pasajes", "ruta", "rutas", "dias", "dia", "semana", "feriado", "ninos", "hijos", "pareja", "familia", "padres", "mayores", "precio", "precios", "cuesta", "horario", "horarios", "entrada", "abre", "cierra", "santo", "domingo", "carmen", "concordia", "tosagua", "canoa", "jama"}

def corregir_typos(texto: str) -> str:
    """Corrige errores de tipeo leves (1-2 letras de diferencia) comparando cada
    palabra contra el diccionario de palabras clave conocidas de Mana. Se excluyen
    palabras muy cortas de uso común (el, la, un, de...) para evitar falsos positivos."""
    import difflib
    if not texto:
        return texto
    STOPWORDS_CORTAS = {
        "el","la","los","las","un","una","de","en","y","o","a","mi","tu","su",
        "si","no","es","me","te","se","lo","le","del","al","con","por","para",
    }
    palabras = texto.split()
    corregidas = []
    for palabra in palabras:
        base = palabra.strip(".,;:!?¡¿")
        base_norm = normalizar(base)
        if len(base) >= 3 and base_norm not in STOPWORDS_CORTAS and base_norm not in PALABRAS_PROTEGIDAS:
            coincidencia = difflib.get_close_matches(base_norm, PALABRAS_CONOCIDAS, n=1, cutoff=0.8)
            # Más estricto: misma letra inicial y largo parecido ("francia" ya no se vuelve "gracias",
            # "hostal" no se vuelve "hotel"); los errores típicos de tecleo siguen corrigiéndose.
            if coincidencia and coincidencia[0] != base_norm and coincidencia[0][0] == base_norm[0] and abs(len(coincidencia[0]) - len(base_norm)) <= 2:
                corregidas.append(coincidencia[0])
                continue
        corregidas.append(palabra)
    return " ".join(corregidas)

def encontrar_columna(df, opciones):
    """Encuentra columna por nombre, tolerante a tildes y encoding roto"""
    # Mapa normalizado de columnas reales
    cols_norm = {normalizar(c): c for c in df.columns}
    # También buscar por posición conocida si el nombre está roto
    for op in opciones:
        op_norm = normalizar(op)
        if op_norm in cols_norm:
            return cols_norm[op_norm]
    # Búsqueda parcial como último recurso
    for op in opciones:
        op_norm = normalizar(op)
        for col_norm, col_real in cols_norm.items():
            if op_norm in col_norm or col_norm in op_norm:
                return col_real
    return None

def limpiar(valor):
    if valor is None:
        return ""
    s = str(valor).strip()
    if s.lower() in ("nan", "none", "n/a", "-", ""):
        return ""
    # Errores de fórmula rota de Google Sheets/Excel que no se le deben mostrar al usuario
    if s.upper() in ("#ERROR!", "#REF!", "#N/A", "#DIV/0!", "#VALUE!", "#NULL!", "#NAME?", "#NUM!"):
        return ""
    # Excel/Sheets a veces guarda columnas de texto que "parecen número" (teléfonos,
    # WhatsApp con código de país) como float, y al convertir a texto queda un ".0"
    # final falso (ej. "593990192915.0"). Si el resto son solo dígitos, se descarta.
    if s.endswith(".0") and s[:-2].replace("+", "").isdigit():
        s = s[:-2]
    return s

def _limpiar_referencia(valor):
    """Descarta valores basura de captura (una sola letra o número suelto, ej.
    'a' o '0') que no aportan ninguna referencia real para llegar al lugar."""
    v = limpiar(valor)
    if len(v.strip()) <= 2:
        return ""
    return v

import re as _re_modulo


def _palabras_contenidas(a: str, b: str) -> bool:
    """True si las palabras de `a` aparecen completas y en orden dentro de `b` (no por pedazos de palabra)."""
    return bool(a) and bool(_re_modulo.search(r"(?<![a-z0-9])" + _re_modulo.escape(a) + r"(?![a-z0-9])", b))

def _mascara_ubicacion(df, col_canton, col_parroquia, termino, col_dir=None):
    """Filas que pertenecen a la ubicación nombrada, distinguiendo CANTÓN de PARROQUIA:
    - Si el nombre es un cantón (Sucre, Pedernales, Jama, Chone, San Vicente…): todo ese cantón.
    - Si es una parroquia o localidad (Bahía, Charapotó, San Isidro, Canoa…): SOLO esa parroquia,
      aunque pertenezca al mismo cantón que otras. 'Bahía' y 'Bahía de Caráquez' cuentan como la misma.
    - Si la parroquia de una fila está vacía, se mira la dirección.
    Compara por palabras completas, no por pedazos de texto."""
    t = normalizar(termino)
    vacio = pd.Series([False] * len(df), index=df.index)
    if not t:
        return ~vacio
    cant = df[col_canton].astype(str).apply(normalizar) if col_canton else pd.Series([""] * len(df), index=df.index)
    parr = df[col_parroquia].astype(str).apply(normalizar) if col_parroquia else pd.Series([""] * len(df), index=df.index)
    cant = cant.replace("nan", "")
    parr = parr.replace("nan", "")
    es_canton = bool(col_canton) and (cant == t).any()
    if es_canton:
        return cant == t
    def encaja(v):
        return bool(v) and (_palabras_contenidas(t, v) or (len(v) >= 4 and _palabras_contenidas(v, t)))
    m_parr = parr.apply(encaja) if col_parroquia else vacio
    if col_dir and col_parroquia:
        dirs = df[col_dir].astype(str).apply(normalizar)
        m_parr = m_parr | ((parr == "") & dirs.apply(lambda v: _palabras_contenidas(t, v)))
    if m_parr.any():
        return m_parr
    # Nombre que no es ni cantón ni parroquia conocida (p. ej. "Chirije" mal escrito): comportamiento amplio anterior
    m = cant.apply(lambda v: _palabras_contenidas(t, v)) | parr.apply(lambda v: _palabras_contenidas(t, v))
    return m

def es_codigo_plus(valor):
    """Detecta un Código Plus de Google Maps (ej. 'QPXP+42Q, Jama' o '9HVG+FR Bahia de Caraquez').
    Formato real: 4-8 caracteres del alfabeto de Open Location Code + '+' + 2-3 caracteres,
    seguido opcionalmente de una localidad. Se encontró que las coordenadas 'revisadas' de la
    base vienen en este formato dentro de la columna Latitud, no como decimales — sin esto,
    el sistema las descartaba en silencio y caían al respaldo de búsqueda por texto, que es
    donde salían ubicaciones erróneas (la Amazonía, el Pacífico)."""
    if not valor or not isinstance(valor, str):
        return False
    s = valor.strip()
    return bool(_re_modulo.match(r"^[23456789CFGHJMPQRVWX]{4,8}\+[23456789CFGHJMPQRVWX]{2,3}", s.upper()))


# ---- Decodificador de Códigos Plus (Open Location Code), sin dependencias ----
_OLC_ALFABETO = "23456789CFGHJMPQRVWX"
# Centros de referencia por cantón para recuperar códigos CORTOS ("QPXP+42Q, Jama").
_REF_CANTONES = {
    "pedernales": (0.07, -80.05), "jama": (-0.20, -80.27), "san vicente": (-0.60, -80.40),
    "bahia de caraquez": (-0.60, -80.42), "sucre": (-0.61, -80.43), "chone": (-0.68, -80.10),
}
_REF_NORTE_MANABI = (-0.30, -80.20)

def _olc_prefijo(lat, lng, n):
    """Primeros n caracteres (n par, <=8) del código completo de un punto."""
    la, ln, r, out = lat + 90, lng + 180, 20.0, ""
    for _ in range(n // 2):
        dl, dn = int(la // r), int(ln // r)
        out += _OLC_ALFABETO[dl] + _OLC_ALFABETO[dn]
        la -= dl * r
        ln -= dn * r
        r /= 20
    return out

def decodificar_codigo_plus(codigo, canton="", texto_extra=""):
    """(lat, lng) del centro de un Código Plus, o (None, None) si no hay
    precisión suficiente. Los cortos se completan con el centro del cantón."""
    if not es_codigo_plus(codigo):
        return None, None
    m = _re_modulo.match(r"^([23456789CFGHJMPQRVWX]{4,8})\+([23456789CFGHJMPQRVWX]{0,3})", codigo.strip().upper())
    if not m or len(m.group(2)) < 2:
        return None, None
    antes, despues = m.group(1), m.group(2)
    faltan = 8 - len(antes)
    ref = None
    if faltan:
        pista = normalizar(f"{canton} {codigo} {texto_extra}")
        for k, v in _REF_CANTONES.items():
            if k in pista:
                ref = v
                break
        ref = ref or _REF_NORTE_MANABI
        antes = _olc_prefijo(ref[0], ref[1], faltan) + antes
    # 4 parejas (8 dígitos): resoluciones 20, 1, 0.05, 0.0025 grados
    lat, lng, r = -90.0, -180.0, 20.0
    for i in range(0, 8, 2):
        lat += _OLC_ALFABETO.index(antes[i]) * r
        lng += _OLC_ALFABETO.index(antes[i + 1]) * r
        if i < 6:
            r /= 20
    # r = 0.0025 (celda de 8 dígitos)
    r8 = r
    if len(despues) >= 2:
        lat += _OLC_ALFABETO.index(despues[0]) * (r8 / 20)
        lng += _OLC_ALFABETO.index(despues[1]) * (r8 / 20)
        alto = ancho = r8 / 20
    if len(despues) == 3:
        alto, ancho = alto / 5, ancho / 4
        idx = _OLC_ALFABETO.index(despues[2])
        lat += (idx // 4) * alto
        lng += (idx % 4) * ancho
    c_lat, c_lng = lat + alto / 2, lng + ancho / 2
    if faltan:
        res = 20.0 ** (2 - faltan / 2)  # tamaño de la celda omitida (1° con 4 faltantes)
        medio = res / 2
        if ref[0] - c_lat > medio:
            c_lat += res
        elif ref[0] - c_lat < -medio:
            c_lat -= res
        if ref[1] - c_lng > medio:
            c_lng += res
        elif ref[1] - c_lng < -medio:
            c_lng -= res
    if not (-5.0 <= c_lat <= 2.0 and -82.0 <= c_lng <= -75.0):
        return None, None  # fuera de Ecuador: no se confía
    return round(c_lat, 6), round(c_lng, 6)


def validar_coordenada_canton(lat, lng, canton="", tolerancia=0.45):
    """Comprueba que un punto caiga cerca del cantón declarado. Si el signo de la
    latitud parece faltar (DMS sin S/N), lo corrige; si sigue lejos, devuelve
    (None, None) para que el mapa use la dirección en vez de poner un pin falso."""
    if lat is None or lng is None:
        return None, None
    pista = normalizar(canton)
    ref = None
    for k, v in _REF_CANTONES.items():
        if k in pista:
            ref = v
            break
    if ref is None:
        ref = _REF_NORTE_MANABI
        tolerancia = 1.2
    def cerca(a, b):
        return abs(a - ref[0]) <= tolerancia and abs(b - ref[1]) <= tolerancia
    if cerca(lat, lng):
        return lat, lng
    if cerca(-lat, lng):
        return -lat, lng
    return None, None

def _parsear_candidatos_magnitud(valor):
    """Convierte un valor de coordenada a una LISTA de posibles magnitudes
    (una por cada nivel de división entre 10), sin decidir todavía si es
    válido como latitud o como longitud -- eso lo decide limpiar_par_coordenadas
    comparando ambas columnas juntas. Para DMS no hay ambigüedad de escala, así
    que se devuelve un solo candidato. Devuelve [] si no se puede interpretar
    en absoluto (texto corrupto, S/D, Código Plus, etc.)."""
    import re as _re
    s = limpiar(valor)
    if not s:
        return []
    if s.strip() in ("S/D", "-", "Presencial", "Mixta"):
        return []
    if es_codigo_plus(s):
        return []
    dms = _re.match(
        r"^(-?\d+)\s*[°º]\s*(\d+)?\s*['´]?\s*(\d+(?:\.\d+)?)?\s*[\"´]{0,2}\s*$",
        s.strip()
    )
    if dms and ("°" in s or "º" in s):
        grados = float(dms.group(1))
        minutos = float(dms.group(2)) if dms.group(2) else 0.0
        segundos = float(dms.group(3)) if dms.group(3) else 0.0
        signo = -1 if grados < 0 or s.strip().startswith("-") else 1
        return [(abs(grados) + minutos / 60 + segundos / 3600) * signo]
    try:
        val = float(str(s).replace(",", "."))
    except (ValueError, TypeError):
        return []
    candidatos = [val]
    v = val
    for _ in range(6):
        v /= 10
        candidatos.append(v)
    return candidatos

def limpiar_par_coordenadas(valor_col_lat, valor_col_lng):
    """Interpreta el PAR de columnas Latitud/Longitud juntas, detectando y
    corrigiendo cuando están invertidas -- un error real y frecuente al
    cargar los datos: alguien puso la longitud (magnitud ~75-85) en la
    columna Latitud, y la latitud (magnitud ~0-3, casi el ecuador) en la
    columna Longitud. Antes esto se descartaba en silencio porque 80° no es
    una latitud válida, aunque sí fuera una longitud perfectamente real.
    También prueba cada nivel de "sin separador decimal" (dividir entre 10
    varias veces) por cada columna, y elige la combinación de candidatos que
    sí forma un par latitud/longitud real del Norte de Manabí.
    Devuelve (lat, lng) ya bien asignados, o None en el que no se pudo
    interpretar. Rango del Norte de Manabí: latitud -3 a 3, longitud -82 a -75."""
    candidatos_a = _parsear_candidatos_magnitud(valor_col_lat)
    candidatos_b = _parsear_candidatos_magnitud(valor_col_lng)

    def encaja_lat(v):
        return -3 <= v <= 3

    def encaja_lng_abs(v):
        return 70 <= abs(v) <= 85

    lat, lng = None, None
    # 1. Caso normal: columna Lat trae la latitud, columna Lng trae la longitud
    for a in candidatos_a:
        if lat is not None:
            break
        if encaja_lat(a):
            for b in candidatos_b:
                if encaja_lng_abs(b):
                    lat, lng = a, b
                    break
    # 2. Caso invertido: columna Lat trae la longitud y viceversa
    if lat is None:
        for a in candidatos_a:
            if lat is not None:
                break
            if encaja_lng_abs(a):
                for b in candidatos_b:
                    if encaja_lat(b):
                        lat, lng = b, a
                        break
    # 3. Solo una de las 2 columnas se pudo interpretar
    if lat is None and lng is None:
        for a in candidatos_a:
            if encaja_lat(a):
                lat = a
                break
        if lat is None:
            for a in candidatos_a:
                if encaja_lng_abs(a):
                    lng = a
                    break
        if lat is None and lng is None:
            for b in candidatos_b:
                if encaja_lat(b):
                    lat = b
                    break
            if lat is None:
                for b in candidatos_b:
                    if encaja_lng_abs(b):
                        lng = b
                        break

    if lng is not None and lng > 0:
        lng = -lng  # el Norte de Manabí siempre está al oeste (longitud negativa)
    return lat, lng

def limpiar_coordenada(valor, tipo="lat"):
    """Convierte UNA coordenada a float, asumiendo que ya está en la columna
    correcta. Se mantiene por compatibilidad; para leer el par completo de la
    base (que puede venir con las columnas invertidas) usar
    limpiar_par_coordenadas() en su lugar, que sí detecta y corrige eso.
    NOTA: los Códigos Plus (ej. 'QPXP+42Q, Jama') NO se procesan aquí — se
    manejan aparte en buscar_lugares()."""
    import re as _re
    s = limpiar(valor)
    if not s:
        return None
    if s.strip() in ("S/D", "-", "Presencial", "Mixta"):
        return None
    if es_codigo_plus(s):
        return None

    # Formato DMS: grados (° o º) + minutos (' o ´) + segundos opcionales (" o ´´)
    dms = _re.match(
        r"^(-?\d+)\s*[°º]\s*(\d+)?\s*['´]?\s*(\d+(?:\.\d+)?)?\s*[\"´]{0,2}\s*$",
        s.strip()
    )
    if dms and ("°" in s or "º" in s):
        grados = float(dms.group(1))
        minutos = float(dms.group(2)) if dms.group(2) else 0.0
        segundos = float(dms.group(3)) if dms.group(3) else 0.0
        signo = -1 if grados < 0 or s.strip().startswith("-") else 1
        val = abs(grados) + minutos / 60 + segundos / 3600
        val *= signo
        # Norte de Manabí está al oeste (longitud negativa) y muy cerca del ecuador
        # (latitud casi 0) — los grados de longitud casi siempre vienen en positivo
        # en este formato aunque representen "oeste", así que se fuerza el signo.
        if tipo == "lng" and val > 0:
            val = -val
        if tipo == "lng" and -82 <= val <= -75:
            return val
        if tipo == "lat" and -3 <= val <= 3:
            return val
        return None

    try:
        val = float(str(s).replace(",", "."))
    except (ValueError, TypeError):
        return None
    limite = 2 if tipo == "lat" else 90
    intentos = 0
    while abs(val) >= limite and intentos < 6:
        val /= 10
        intentos += 1
    # Si tras corregir sigue fuera de rango razonable, se descarta en vez de mandar un pin roto
    if tipo == "lng" and not (-82 <= val <= -75):
        return None
    if tipo == "lat" and not (-3 <= val <= 3):
        return None
    return val

def construir_whatsapp_link(numero: str):
    """Convierte un número de teléfono ecuatoriano en un link wa.me válido"""
    import re as _re
    if not numero:
        return None
    s = str(numero).strip()
    # Excel guarda números largos (ej. WhatsApp con código de país "593990192915")
    # como float, y al convertirlos a texto quedan como "593990192915.0" — ese ".0"
    # se debe descartar entero, no solo el punto, o se cuela un dígito falso al final.
    if s.endswith(".0"):
        s = s[:-2]
    digitos = _re.sub(r'\D', '', s)
    if not digitos or len(digitos) < 7:
        return None
    if digitos.startswith('0'):
        digitos = '593' + digitos[1:]
    elif not digitos.startswith('593'):
        digitos = '593' + digitos
    return f"https://wa.me/{digitos}"

def construir_maps_link(lat, lng, nombre="", parroquia="", canton="", direccion="", codigo_plus=""):
    """Link de Google Maps. Prioridad: 1) Código Plus verificado a mano (el más confiable,
    Google lo resuelve directo como búsqueda exacta) 2) coordenadas decimales 3) dirección real
    4) nombre + ubicación como último recurso."""
    import urllib.parse
    if codigo_plus:
        query = urllib.parse.quote(codigo_plus)
        return f"https://www.google.com/maps/search/?api=1&query={query}"
    if lat and lng:
        return f"https://www.google.com/maps/search/?api=1&query={lat},{lng}"
    if direccion:
        partes = [direccion, canton, "Ecuador"]
    else:
        partes = [nombre, parroquia, canton, "Ecuador"]
    partes = [p for p in partes if p]
    if not partes:
        return None
    query = urllib.parse.quote(" ".join(partes))
    return f"https://www.google.com/maps/search/?api=1&query={query}"

def buscar_lugares(consulta: str = "", canton: str = "", categoria: str = "", tags: str = ""):
    df = cargar_hoja("lugares")
    if df.empty:
        print("ERROR: DataFrame vacío")
        return []

    # Detectar columnas
    col_nombre = encontrar_columna(df, ["Nombre", "Nombre Lugar", "Nombre Comercial"])
    col_desc = encontrar_columna(df, ["Descripción", "Descripcion", "Descripción corta"])
    col_canton = encontrar_columna(df, ["Cantón", "Canton", "Canton "])
    col_categoria = encontrar_columna(df, ["Categoría", "Categoria"])
    col_subcategoria = encontrar_columna(df, ["Subcategoría", "Subcategoria"])
    col_parroquia = encontrar_columna(df, ["Parroquia"])
    col_tags = encontrar_columna(df, ["Tags", "Tags IA"])
    col_tel = encontrar_columna(df, ["Teléfono", "Telefono", "Teléfono Principal"])
    col_horario = encontrar_columna(df, ["Horario"])
    col_precio = encontrar_columna(df, ["Precio", "Rango de precios"])
    col_wa = encontrar_columna(df, ["WhatsApp"])
    col_lat = encontrar_columna(df, ["Latitud", "Lat"])
    col_lng = encontrar_columna(df, ["Longitud", "Lng", "Long"])
    col_direccion = encontrar_columna(df, ["Dirección", "Direccion"])
    col_ref_direccion = encontrar_columna(df, ["Referencia de Dirección", "Referencia de Direccion"])
    col_desc_larga = encontrar_columna(df, ["Descripción larga", "Descripcion larga"])
    col_email = encontrar_columna(df, ["Email", "Correo", "Correo Electrónico"])
    col_web = encontrar_columna(df, ["Sitio web", "Sitio Web", "Dirección Web", "Direccion Web"])
    col_fb = encontrar_columna(df, ["Facebook"])
    col_ig = encontrar_columna(df, ["Instagram"])
    col_tiktok = encontrar_columna(df, ["TikTok", "Tiktok"])
    col_pago = encontrar_columna(df, ["Métodos de pago", "Metodos de pago"])
    col_idiomas = encontrar_columna(df, ["Idiomas"])
    col_servicios = encontrar_columna(df, ["Servicios"])
    col_pet = encontrar_columna(df, ["Admite mascotas", "Pet Friendly", "Pet friendly", "Mascotas"])
    col_wifi = encontrar_columna(df, ["WiFi", "Wifi"])
    col_parking = encontrar_columna(df, ["Estacionamiento", "Parking", "Parqueadero"])
    col_accesibilidad = encontrar_columna(df, ["Accesibilidad"])
    col_nivel = encontrar_columna(df, ["Nivel turístico", "Nivel turistico"])
    col_publico = encontrar_columna(df, ["Público objetivo", "Publico objetivo"])
    col_actividad = encontrar_columna(df, ["Actividad/Modalidad", "Actividad / Modalidad"])
    col_clasificacion = encontrar_columna(df, ["Clasificación", "Clasificacion"])
    col_ninos = encontrar_columna(df, ["Es para niños", "Es para ninos"])
    col_aforo = encontrar_columna(df, ["Aforo aproximado"])
    col_inscripcion = encontrar_columna(df, ["Requiere inscripción previa", "Requiere inscripcion previa"])

    print(f"Columnas detectadas -> canton:{col_canton}, categoria:{col_categoria}, nombre:{col_nombre}, parroquia:{col_parroquia}, lat:{col_lat}, lng:{col_lng}")

    # Eliminar filas sin nombre
    if col_nombre:
        df = df[df[col_nombre].astype(str).str.strip().notna()]
        df = df[df[col_nombre].astype(str).str.strip() != '']
        df = df[df[col_nombre].astype(str).str.lower().str.strip() != 'nan']

    # FILTRO UBICACIÓN: distingue cantón de parroquia (ver _mascara_ubicacion)
    if canton and (col_canton or col_parroquia):
        col_dir = encontrar_columna(df, ["Dirección", "Direccion"])
        df = df[_mascara_ubicacion(df, col_canton, col_parroquia, canton, col_dir)]
        print(f"Después de filtro ubicación '{canton}': {len(df)} filas")

    # FILTRO CATEGORÍA: busca en categoría Y subcategoría de forma independiente
    if categoria and (col_categoria or col_subcategoria):
        cat_norm = normalizar(categoria)
        mask = pd.Series([False] * len(df), index=df.index)
        if col_categoria:
            mask = mask | df[col_categoria].astype(str).apply(normalizar).str.contains(cat_norm, na=False)
        if col_subcategoria:
            mask = mask | df[col_subcategoria].astype(str).apply(normalizar).str.contains(cat_norm, na=False)
        df = df[mask]
        print(f"Después de filtro categoría '{categoria}': {len(df)} filas")

    # BÚSQUEDA LIBRE — exige que CADA palabra de la consulta aparezca en algún lugar
    # del registro (no la frase completa pegada), para tolerar frases naturales como
    # "quiero tener información de casa monteros"
    if consulta:
        palabras_consulta = [p for p in normalizar(consulta).split() if len(p) > 1]
        if palabras_consulta:
            columnas_busqueda = [c for c in [col_nombre, col_desc, col_subcategoria, col_parroquia, col_canton, col_tags, col_categoria] if c]
            if columnas_busqueda:
                def _texto_fila(fila):
                    # Cada valor se convierte a texto explícitamente; los vacíos (NaN) se
                    # tratan como cadena vacía en vez de dejar que astype(str) los mezcle
                    # con floats, que es lo que causaba que la búsqueda fallara en filas
                    # con campos incompletos.
                    valores = [str(v) if pd.notna(v) else "" for v in fila]
                    return normalizar(" ".join(valores))
                texto_fila = df[columnas_busqueda].apply(_texto_fila, axis=1)
                mask = texto_fila.apply(lambda t: all(p in t for p in palabras_consulta))
                df = df[mask]
        print(f"Después de búsqueda libre '{consulta}': {len(df)} filas")

    result = []
    for _, row in df.iterrows():
        nombre = limpiar(row.get(col_nombre, "")) if col_nombre else ""
        if not nombre or nombre.lower() == 'nan':
            continue
        item = {
            "Nombre": nombre,
            "Categoría": limpiar(row.get(col_categoria, "")) if col_categoria else "",
            "Subcategoría": limpiar(row.get(col_subcategoria, "")) if col_subcategoria else "",
            "Cantón": limpiar(row.get(col_canton, "")) if col_canton else "",
            "Parroquia": limpiar(row.get(col_parroquia, "")) if col_parroquia else "",
            "Descripción": limpiar(row.get(col_desc, "")) if col_desc else "",
            "Teléfono": limpiar(row.get(col_tel, "")) if col_tel else "",
            "WhatsApp": limpiar(row.get(col_wa, "")) if col_wa else "",
            "Horario": limpiar(row.get(col_horario, "")) if col_horario else "",
            "Precio": limpiar(row.get(col_precio, "")) if col_precio else "",
            "Tags": limpiar(row.get(col_tags, "")) if col_tags else "",
            "Lat": None,  # se completa abajo con limpiar_par_coordenadas, junto con Lng
            "Lng": None,
            "CodigoPlus": limpiar(row.get(col_lat, "")) if col_lat and es_codigo_plus(limpiar(row.get(col_lat, ""))) else "",
            "Dirección": limpiar(row.get(col_direccion, "")) if col_direccion else "",
            "Referencia de Dirección": _limpiar_referencia(row.get(col_ref_direccion, "")) if col_ref_direccion else "",
            "Descripción larga": limpiar(row.get(col_desc_larga, "")) if col_desc_larga else "",
            "Email": limpiar(row.get(col_email, "")) if col_email else "",
            "Sitio web": limpiar(row.get(col_web, "")) if col_web else "",
            "Facebook": limpiar(row.get(col_fb, "")) if col_fb else "",
            "Instagram": limpiar(row.get(col_ig, "")) if col_ig else "",
            "TikTok": limpiar(row.get(col_tiktok, "")) if col_tiktok else "",
            "Métodos de pago": limpiar(row.get(col_pago, "")) if col_pago else "",
            "Idiomas": limpiar(row.get(col_idiomas, "")) if col_idiomas else "",
            "Servicios": limpiar(row.get(col_servicios, "")) if col_servicios else "",
            "Pet Friendly": limpiar(row.get(col_pet, "")) if col_pet else "",
            "WiFi": limpiar(row.get(col_wifi, "")) if col_wifi else "",
            "Parking": limpiar(row.get(col_parking, "")) if col_parking else "",
            "Accesibilidad": limpiar(row.get(col_accesibilidad, "")) if col_accesibilidad else "",
            "Nivel turístico": limpiar(row.get(col_nivel, "")) if col_nivel else "",
            "Público objetivo": limpiar(row.get(col_publico, "")) if col_publico else "",
            "Actividad/Modalidad": limpiar(row.get(col_actividad, "")) if col_actividad else "",
            "Clasificación": limpiar(row.get(col_clasificacion, "")) if col_clasificacion else "",
            "Es para niños": limpiar(row.get(col_ninos, "")) if col_ninos else "",
            "Aforo aproximado": limpiar(row.get(col_aforo, "")) if col_aforo else "",
            "Requiere inscripción previa": limpiar(row.get(col_inscripcion, "")) if col_inscripcion else "",
            # NOTA: a propósito NO se exponen aquí columnas de uso interno de la base
            # (Fecha actualización, Responsable datos, Fuente información, Slug,
            # Embeddings_Status, Prioridad_IA, Relacionado_Con, Score_Calidad_Datos,
            # Persona de contacto) — son metadata de gestión, no información para el público.
        }
        if item["CodigoPlus"]:
            item["Lat"], item["Lng"] = decodificar_codigo_plus(
                item["CodigoPlus"], item["Cantón"], f'{item["Parroquia"]} {item["Dirección"]}')
        elif col_lat:
            item["Lat"], item["Lng"] = limpiar_par_coordenadas(
                row.get(col_lat, ""), row.get(col_lng, "") if col_lng else ""
            )
        item["Lat"], item["Lng"] = validar_coordenada_canton(item["Lat"], item["Lng"], item["Cantón"])
        result.append(item)

    print(f"Resultado final: {len(result)} lugares")
    return result

MESES_ES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}

def construir_fecha_evento(fecha_raw, mes_raw="", frecuencia_raw=""):
    """Maneja los 3 formatos de fecha que aparecen en la base:
    1) Número de día suelto (ej. "7") + columna Mes -> se arma la fecha completa
       de la próxima ocurrencia.
    2) Fecha completa ya puesta (ej. "2026-10-19") -> si el evento es Anual (según
       la columna Frecuencia) y esa fecha ya pasó este año, se avanza al año
       siguiente manteniendo el mismo día y mes.
    3) "Variable" (sin fecha exacta, ej. depende de feriados) -> se conserva el
       texto "Variable" junto con el mes como referencia aproximada, en vez de
       intentar convertirlo en una fecha real que no existe.
    """
    import datetime as _dt
    hoy = _dt.date.today()
    es_anual = normalizar(limpiar(frecuencia_raw)) == "anual"
    mes_limpio = limpiar(mes_raw)

    if isinstance(fecha_raw, (_dt.datetime, _dt.date)):
        fecha_parseada = fecha_raw.date() if isinstance(fecha_raw, _dt.datetime) else fecha_raw
        return _avanzar_si_ya_paso(fecha_parseada, hoy, es_anual)

    fecha_str = limpiar(fecha_raw)
    if not fecha_str:
        return fecha_str

    # Caso "Variable": no hay fecha exacta -> se deja claro junto con el mes aproximado
    if normalizar(fecha_str) == "variable":
        return f"Variable ({mes_limpio})" if mes_limpio else "Variable"

    # Caso: número de día suelto + columna Mes -> reconstruir fecha completa
    if fecha_str.replace(".0", "").isdigit():
        dia = int(float(fecha_str))
        mes_num = MESES_ES.get(normalizar(mes_limpio))
        if mes_num and 1 <= dia <= 31:
            for anio in (hoy.year, hoy.year + 1):
                try:
                    fecha_evento = _dt.date(anio, mes_num, dia)
                except ValueError:
                    continue
                if fecha_evento >= hoy:
                    return fecha_evento.strftime("%Y-%m-%d")
            try:
                return _dt.date(hoy.year + 1, mes_num, dia).strftime("%Y-%m-%d")
            except ValueError:
                return fecha_str
        return fecha_str

    # Caso: fecha completa ya puesta (ej. "2026-10-19 0:00:00" o "2026-10-19")
    try:
        fecha_parseada = pd.to_datetime(fecha_str, dayfirst=True).date()
    except Exception:
        return fecha_str  # no se pudo interpretar, se deja tal cual

    return _avanzar_si_ya_paso(fecha_parseada, hoy, es_anual)


def _avanzar_si_ya_paso(fecha_parseada, hoy, es_anual):
    """Si el evento es Anual y su fecha ya pasó este año, avanza al año siguiente
    manteniendo el mismo día y mes (para fiestas patronales, aniversarios, etc.)."""
    import datetime as _dt
    if es_anual and fecha_parseada < hoy:
        for anio in (hoy.year, hoy.year + 1):
            try:
                candidato = _dt.date(anio, fecha_parseada.month, fecha_parseada.day)
            except ValueError:
                continue
            if candidato >= hoy:
                return candidato.strftime("%Y-%m-%d")
        try:
            return _dt.date(hoy.year + 1, fecha_parseada.month, fecha_parseada.day).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return fecha_parseada.strftime("%Y-%m-%d")

def buscar_eventos(canton: str = "", categoria: str = ""):
    df = cargar_hoja("eventos")
    if df.empty:
        return []

    col_canton = encontrar_columna(df, ["Cantón", "Canton"])
    col_categoria = encontrar_columna(df, ["Categoría", "Categoria"])
    col_nombre = encontrar_columna(df, ["Nombre", "Nombre Evento o Actividad"])
    col_desc = encontrar_columna(df, ["Descripción", "Descripcion", "Descripción corta"])
    col_fecha = encontrar_columna(df, ["Fecha Inicio", "Fecha_Inicio"])
    col_mes = encontrar_columna(df, ["Mes"])
    col_org = encontrar_columna(df, ["Organizador", "Entidad o Persona organizadora"])
    col_horario = encontrar_columna(df, ["Horario"])
    col_tel = encontrar_columna(df, ["Teléfono", "Telefono"])
    col_wa = encontrar_columna(df, ["WhatsApp"])
    col_web = encontrar_columna(df, ["Sitio web", "Sitio Web", "Dirección Web", "Direccion Web"])
    col_precios = encontrar_columna(df, ["Precios", "Precio"])
    col_direccion = encontrar_columna(df, ["Dirección", "Direccion"])
    col_parroquia = encontrar_columna(df, ["Parroquia"])
    col_tiktok = encontrar_columna(df, ["TikTok", "Tiktok"])
    col_fb = encontrar_columna(df, ["Facebook"])
    col_ig = encontrar_columna(df, ["Instagram"])
    col_duracion = encontrar_columna(df, ["Duración aproximada", "Duracion aproximada"])
    col_publico = encontrar_columna(df, ["Público objetivo", "Publico objetivo", "Público Objetivo"])
    col_ninos = encontrar_columna(df, ["Es para niños", "Es para ninos"])
    col_aforo = encontrar_columna(df, ["Aforo aproximado"])
    col_descuento = encontrar_columna(df, ["Descuento mayores y niños", "Descuento para mayores y niños"])
    col_pago = encontrar_columna(df, ["Métodos de pago", "Metodos de pago"])
    col_frecuencia = encontrar_columna(df, ["Frecuencia"])
    col_subcategoria = encontrar_columna(df, ["Subcategoría", "Subcategoria"])
    col_fecha_fin = encontrar_columna(df, ["Fecha Fin", "Fecha Finalización", "Fecha Finalizacion"])
    col_desc_larga = encontrar_columna(df, ["Descripción larga", "Descripcion larga"])
    col_idiomas = encontrar_columna(df, ["Idiomas"])
    col_servicios = encontrar_columna(df, ["Servicios"])
    col_tags = encontrar_columna(df, ["Tags", "Tags IA"])
    col_pet = encontrar_columna(df, ["Admite mascotas", "Pet Friendly", "Pet friendly", "Mascotas"])
    col_wifi = encontrar_columna(df, ["WiFi", "Wifi"])
    col_parking = encontrar_columna(df, ["Estacionamiento", "Parking", "Parqueadero"])
    col_accesibilidad = encontrar_columna(df, ["Accesibilidad"])
    col_palabras_clave = encontrar_columna(df, ["Palabras Clave"])
    col_pub_priv = encontrar_columna(df, ["Público / Privado", "Publico / Privado"])
    col_inpc = encontrar_columna(df, ["Calific. INPC", "Calificación INPC"])

    if canton and (col_canton or col_parroquia):
        df = df[_mascara_ubicacion(df, col_canton, col_parroquia, canton)]
    if categoria and col_categoria:
        df = df[df[col_categoria].astype(str).apply(normalizar).str.contains(normalizar(categoria), na=False)]

    result = []
    for _, row in df.iterrows():
        nombre = limpiar(row.get(col_nombre, "")) if col_nombre else ""
        if not nombre:
            continue
        item = {
            "Nombre": nombre,
            "Categoría": limpiar(row.get(col_categoria, "")) if col_categoria else "",
            "Cantón": limpiar(row.get(col_canton, "")) if col_canton else "",
            "Fecha Inicio": construir_fecha_evento(row.get(col_fecha, ""), row.get(col_mes, "") if col_mes else "", row.get(col_frecuencia, "") if col_frecuencia else "") if col_fecha else "",
            "Descripción": limpiar(row.get(col_desc, "")) if col_desc else "",
            "Organizador": limpiar(row.get(col_org, "")) if col_org else "",
            "Horario": limpiar(row.get(col_horario, "")) if col_horario else "",
            "Teléfono": limpiar(row.get(col_tel, "")) if col_tel else "",
            "WhatsApp": limpiar(row.get(col_wa, "")) if col_wa else "",
            "Sitio web": limpiar(row.get(col_web, "")) if col_web else "",
            "Precios": limpiar(row.get(col_precios, "")) if col_precios else "",
            "Dirección": limpiar(row.get(col_direccion, "")) if col_direccion else "",
            "Parroquia": limpiar(row.get(col_parroquia, "")) if col_parroquia else "",
            "TikTok": limpiar(row.get(col_tiktok, "")) if col_tiktok else "",
            "Facebook": limpiar(row.get(col_fb, "")) if col_fb else "",
            "Instagram": limpiar(row.get(col_ig, "")) if col_ig else "",
            "Duración aproximada": limpiar(row.get(col_duracion, "")) if col_duracion else "",
            "Público objetivo": limpiar(row.get(col_publico, "")) if col_publico else "",
            "Es para niños": limpiar(row.get(col_ninos, "")) if col_ninos else "",
            "Aforo aproximado": limpiar(row.get(col_aforo, "")) if col_aforo else "",
            "Descuento mayores y niños": limpiar(row.get(col_descuento, "")) if col_descuento else "",
            "Métodos de pago": limpiar(row.get(col_pago, "")) if col_pago else "",
            "Frecuencia": limpiar(row.get(col_frecuencia, "")) if col_frecuencia else "",
            "Subcategoría": limpiar(row.get(col_subcategoria, "")) if col_subcategoria else "",
            "Fecha Fin": construir_fecha_evento(row.get(col_fecha_fin, ""), row.get(col_mes, "") if col_mes else "", row.get(col_frecuencia, "") if col_frecuencia else "") if col_fecha_fin else "",
            "Descripción larga": limpiar(row.get(col_desc_larga, "")) if col_desc_larga else "",
            "Idiomas": limpiar(row.get(col_idiomas, "")) if col_idiomas else "",
            "Servicios": limpiar(row.get(col_servicios, "")) if col_servicios else "",
            "Tags": limpiar(row.get(col_tags, "")) if col_tags else "",
            "Pet Friendly": limpiar(row.get(col_pet, "")) if col_pet else "",
            "WiFi": limpiar(row.get(col_wifi, "")) if col_wifi else "",
            "Parking": limpiar(row.get(col_parking, "")) if col_parking else "",
            "Accesibilidad": limpiar(row.get(col_accesibilidad, "")) if col_accesibilidad else "",
            "Palabras Clave": limpiar(row.get(col_palabras_clave, "")) if col_palabras_clave else "",
            "Público / Privado": limpiar(row.get(col_pub_priv, "")) if col_pub_priv else "",
            "Calific. INPC": limpiar(row.get(col_inpc, "")) if col_inpc else "",
            # NOTA: a propósito NO se exponen aquí columnas internas de gestión
            # (ID, Zona, Año, Persona de contacto, Estado, Fecha actualización,
            # Responsable datos, Fuente información, Slug, Embeddings_Status,
            # Prioridad_IA, Relacionado_Con, Score_Calidad_Datos, Observaciones).
        }
        result.append(item)
    return result

def obtener_cantones():
    df = cargar_hoja("cantones")
    if df.empty:
        return []
    return df.fillna("").to_dict(orient="records")

def obtener_comunidad():
    """Lee las respuestas del Google Form de Comunidad y devuelve solo las que
    el equipo de Manabía marcó manualmente como 'Aprobado' en la columna Estado."""
    df = cargar_hoja("comunidad")
    if df.empty:
        return []

    col_nombre = encontrar_columna(df, ["Tu nombre", "Nombre"])
    col_tipo = encontrar_columna(df, ["Tipo de publicación", "Tipo de publicacion", "Tipo"])
    col_mensaje = encontrar_columna(df, ["Tu mensaje", "Mensaje"])
    col_estado = encontrar_columna(df, ["Estado"])
    col_fecha = encontrar_columna(df, ["Marca temporal", "Fecha"])

    if not col_estado:
        return []

    df = df[df[col_estado].astype(str).apply(normalizar) == "aprobado"]

    result = []
    for _, row in df.tail(30).iloc[::-1].iterrows():
        nombre = limpiar(row.get(col_nombre, "")) if col_nombre else ""
        mensaje = limpiar(row.get(col_mensaje, "")) if col_mensaje else ""
        if not mensaje:
            continue
        result.append({
            "Nombre": nombre or "Anónimo",
            "Tipo": limpiar(row.get(col_tipo, "")) if col_tipo else "",
            "Mensaje": mensaje,
            "Fecha": limpiar(row.get(col_fecha, "")) if col_fecha else "",
        })
    return result

SUBCATEGORIAS_ESPECIFICAS = {
    # Alimentos y Bebidas
    "bar": "Bar",
    "cafeteria": "Cafetería",
    "restaurante": "Restaurante",
    # Alojamiento
    # "hotel" pide solo Hoteles; Mana avisa al final que también hay hosterías, casas de huéspedes, etc.
    "hotel": "Hotel",
    "hosteria": "Hostería",
    "casa de huespedes": "Casa de Huéspedes",
    "hacienda turistica": "Hacienda Turística",
    "campamento turistico": "Campamento Turístico",
    "lodge": "Lodge",
    "resort": "Resort",
    "refugio": "Refugio",
    # Deportes
    "gimnasio": "Gimnasio",
    "piscina": "Piscina",
    "tenis": "Tenis",
    "estadio": "Estadio y cancha",
    "cancha": "Estadio y cancha",
    "patinaje": "Patinaje",
    "voley": "Vóley",
    # Manifestaciones culturales
    "museo": "Museo",
    "iglesia": "Iglesia",
    "biblioteca": "Biblioteca",
    "centro cultural": "Centro Cultural",
    "artesania": "Artesanías",
    "zoologico": "Zoológico y acuario",
    "teatro": "Teatro",
    # Servicios financieros / públicos / salud
    "cajero": "Cajero ATM",
    "banco": "Banco",
    "cooperativa": "Cooperativa",
    "hospital": "Hospital",
    "dentista": "Dentista",
    "centro de salud": "Centro de Salud",
    "policia": "Policía",
    "bomberos": "Bomberos",
    "municipio": "Municipio",
    "universidad": "Universidad",
    # Wellness
    "spa": "Spa",
    "masaje": "Masajes",
    "yoga": "Yoga",
    # Sitios Naturales
    "cascada": "Cascada",
    "mirador": "Mirador",
    "humedal": "Humedal",
    "cavernas": "Cavernas",
    "cueva": "Cavernas",
    "playa": "Playa",
}

PALABRAS_CLAVE = {
    "Alojamiento": ["hotel", "hostal", "cabaña", "glamping", "hosteria", "alojamiento", "camping",
                    "hospedaje", "lodge", "resort", "refugio", "casa de huespedes", "hacienda",
                    "dormir", "quedarme", "hospedarme", "habitacion", "cuarto"],
    "Alimentos y Bebidas": ["restaurante", "mariscos", "comida", "gastronomia",
                    "cafeteria", "tipica", "ceviche", "bar", "comer", "almorzar", "cenar",
                    "desayunar", "beber", "discoteca", "entretenimiento", "soda"],
    "Servicios Financieros": ["cajero", "atm", "banco", "cooperativa", "dinero", "efectivo",
                    "sacar dinero", "plata", "financiero", "credito", "debito"],
    "Servicios de Salud": ["hospital", "clinica", "medico", "salud", "farmacia",
                    "dispensario", "dentista", "emergencia", "doctor", "enfermo"],
    "Transporte": ["taxi", "mototaxi", "movilizarme",
                    "interprovincial", "terminal", "movilidad", "como llegar"],
    "Manifestaciones culturales": ["museo", "patrimonio", "artesania", "arte", "cultura",
                    "iglesia", "arqueologico", "historia", "teatro", "biblioteca"],
    # Categorías con palabras clave específicas van ANTES de "Ecología Y Naturaleza" a
    # propósito: esa categoría incluye palabras genéricas como "playa" o "rio" que
    # aparecen junto a intenciones más precisas (ej. "playa para hacer surf" debe
    # detectar Deportes, no Naturaleza, porque "surf" es la palabra que de verdad
    # importa ahí). El orden del diccionario decide cuál gana cuando hay empate.
    "Deportes": ["surf", "deporte", "cancha", "estadio", "gimnasio",
                    "piscina", "tenis", "voley", "patinaje", "yoga", "fitness"],
    "Agenciamiento Turístico": ["agencia", "tour", "operadora", "viajes", "paquete", "excursion"],
    "Servicios Públicos": ["municipio", "gobierno", "policia", "tramite"],
    "Wellness": ["spa", "masaje", "relajacion", "wellness", "belleza"],
    "Educación": ["universidad", "instituto", "idiomas", "curso", "educacion"],
    "Guianza Turística": ["guia turistico", "guia turistica", "guianza", "tour guiado", "acompañante turistico"],
    "Organizadores de Eventos y Convenciones": ["organizador de eventos", "planificador de bodas", "organizacion de congresos", "convenciones", "organizador de bodas"],
    "Parques Temáticos Y Atracciones Estables": ["parque tematico", "parque de diversiones", "juegos mecanicos", "atracciones"],
    "Sitios Naturales": ["reserva", "ecologico", "cascada", "senderismo", "bosque",
                    "manglar", "naturaleza", "ecoturismo", "playa", "humedal",
                    "isla", "mirador", "rio", "area natural"],
}

def interpretar_consulta(texto: str):
    texto_norm = normalizar(texto)
    categoria_detectada = ""
    canton_detectado = ""

    # Palabras generales que activan búsqueda libre en la BD
    PALABRAS_GENERAL = ["hacer", "visitar", "ver", "conocer", "recomendar",
                        "lugares", "sitios", "atracciones", "que hay"]

    # Subcategorías específicas: se revisan ANTES que las categorías amplias.
    # Ej. "bar" debe encontrar solo Subcategoría=Bar, no toda la categoría
    # "Alimentos y Bebidas" (que también incluye Cafetería y Restaurante).
    # El filtro de búsqueda ya revisa Categoría Y Subcategoría por igual, así
    # que devolver aquí el valor exacto de subcategoría filtra correctamente.
    for palabra, subcategoria in SUBCATEGORIAS_ESPECIFICAS.items():
        if normalizar(palabra) in texto_norm:
            categoria_detectada = subcategoria
            break

    if not categoria_detectada:
        for categoria, palabras in PALABRAS_CLAVE.items():
            for palabra in palabras:
                if normalizar(palabra) in texto_norm:
                    categoria_detectada = categoria
                    break
            if categoria_detectada:
                break

    if not categoria_detectada:
        for p in PALABRAS_GENERAL:
            if normalizar(p) in texto_norm:
                categoria_detectada = "GENERAL"
                break

    # Aliases con variantes ortográficas comunes
    ALIAS_CANTONES = {
        "bahia de caraquez": "bahia de caraquez",
        "baia de caraquez": "bahia de caraquez",
        "san vicente": "san vicente",
        "sanvicente": "san vicente",
        "canoa": "canoa",
        "kanoa": "canoa",
        "pedernales": "pedernales",
        "pedernals": "pedernales",
        "pedernalez": "pedernales",
        "cojimies": "cojimies",
        "charapoto": "charapoto",
        "san isidro": "san isidro",
        "leonidas": "leonidas",
        "jama": "jama",
        "chone": "chone",
        "sucre": "sucre",
        "bahia": "bahia",
        "baia": "bahia",
        "santa rita": "santa rita",
        "canuto": "canuto",
        "el matal": "el matal",
        "don juan": "don juan",
        "tabuga": "tabuga",
        "briceno": "briceno",
        "san jacinto": "san jacinto",
        "san clemente": "san clemente",
        "chirije": "chirije",
        "la cabuya": "la cabuya",
        "atahualpa": "atahualpa",
        "cabo pasado": "cabo pasado",
    }

    for alias in sorted(ALIAS_CANTONES.keys(), key=len, reverse=True):
        if normalizar(alias) in texto_norm:
            canton_detectado = ALIAS_CANTONES[alias]
            break

    return categoria_detectada, canton_detectado

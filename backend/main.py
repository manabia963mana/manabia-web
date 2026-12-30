import re
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from data import buscar_lugares, buscar_eventos, obtener_cantones, obtener_comunidad, interpretar_consulta, normalizar, corregir_typos, construir_whatsapp_link, construir_maps_link, MESES_ES, SUBCATEGORIAS_ESPECIFICAS
import conocimiento
import claude_mana

app = FastAPI(title="Mana API", description="Backend del portal turistico Manabia")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Los <select> del frontend usan palabras simples que no siempre son subcadena exacta
# del nombre real de la categoría en el Sheet (ej. "deporte" no está contenido en
# "Instalaciones Deportivas"). Esta tabla traduce el filtro al nombre real antes de buscar.
CATEGORIA_ALIAS = {
    "alojamiento": "Alojamiento",
    "restaurante": "Alimentos y Bebidas",
    "deporte": "Deportes",
}
# Algunas categorías de la tarjeta del sitio están repartidas en MÁS DE UNA
# Categoría real (o su nombre cambió con la actualización de la base) — se
# combinan para no perderse lugares. Se mantienen los nombres viejos junto a
# los nuevos como respaldo, por si alguna hoja todavía no está migrada del
# todo (buscar una categoría que no existe no hace daño, solo no aporta nada).
CATEGORIAS_COMBINADAS = {
    "naturaleza": ["Sitios Naturales", "Ecología y Naturaleza"],
    "cultura": ["Manifestaciones culturales", "Cultura y Patrimonio"],
}

def buscar_por_categoria_o_alias(valor: str, canton: str = ""):
    """Punto único de búsqueda por categoría, usado tanto por el buscador de la
    página como por el chat de Mana, para que ambos tengan siempre la misma
    calidad de resultados. Resuelve alias cortos (ej. 'deporte') y también
    categorías que en la base real están repartidas en más de un valor."""
    valor_norm = normalizar(valor)
    if valor_norm in CATEGORIAS_COMBINADAS:
        return buscar_por_grupo_categorias(CATEGORIAS_COMBINADAS[valor_norm], canton)
    categoria_resuelta = resolver_categoria(valor)
    return buscar_lugares(categoria=categoria_resuelta, canton=canton)

def buscar_por_grupo_categorias(lista_categorias: list, canton: str = ""):
    """Busca en varias Categorías reales a la vez y combina sin duplicar,
    conservando el orden en que aparece cada lugar por primera vez."""
    vistos = set()
    combinados = []
    for cat_real in lista_categorias:
        for lugar in buscar_lugares(categoria=cat_real, canton=canton):
            if lugar["Nombre"] not in vistos:
                vistos.add(lugar["Nombre"])
                combinados.append(lugar)
    return combinados

def expandir_grupo_de_categoria(categoria_real: str) -> list:
    """Si una categoría detectada automáticamente (ej. por palabra clave en el
    chat) pertenece a uno de los grupos combinados, se expande a TODO el grupo
    en vez de quedarse solo con la mitad de los lugares."""
    cat_norm = normalizar(categoria_real)
    for lista in CATEGORIAS_COMBINADAS.values():
        if any(normalizar(c) == cat_norm for c in lista):
            return lista
    return [categoria_real]

def resolver_categoria(categoria: str) -> str:
    return CATEGORIA_ALIAS.get(normalizar(categoria), categoria) if categoria else categoria

class PreguntaRequest(BaseModel):
    texto: str
    contexto: dict = {}

@app.get("/")
@app.head("/")
def inicio():
    return JSONResponse(
        content={"mensaje": "Hola, soy Mana. El portal turistico del Norte de Manabi esta activo."},
        media_type="application/json; charset=utf-8"
    )

@app.get("/health")
@app.head("/health")
def health():
    return {"status": "ok"}

@app.get("/lugares")
def lugares(canton: str = "", categoria: str = "", consulta: str = "", todos: bool = False):
    consulta = corregir_typos(consulta) if consulta else consulta

    # Si la persona escribió 1 o 2 palabras (sin elegir categoría manual en el
    # dropdown) y esas palabras son justo las que activan una categoría/
    # subcategoría (ej. "comida", "hotel") y opcionalmente un cantón (ej.
    # "hotel jama"), se salta la búsqueda libre y se va directo a la categoría
    # completa — igual que en el chat de Mana. Sin esto, "hotel en jama" solo
    # encontraba los hoteles que tuvieran la palabra "hotel" Y "jama" juntas en
    # el texto, dejando fuera lodges, hosterías, etc. que no dicen "hotel".
    categoria_detectada, canton_detectado = ("", "")
    es_solo_palabra_de_categoria = False
    if consulta and not categoria:
        palabras = [p for p in consulta.split() if normalizar(p) not in PALABRAS_IGNORAR]
        if len(palabras) <= 2:
            categoria_detectada, canton_detectado = interpretar_consulta(consulta)
            if categoria_detectada and categoria_detectada != "GENERAL" and (len(palabras) == 1 or canton_detectado):
                es_solo_palabra_de_categoria = True

    # 1. Si se eligió una categoría manual (tarjeta o dropdown), se resuelve con
    # el sistema combinado (cubre categorías repartidas como Naturaleza/Cultura).
    # Si no, búsqueda libre tal cual la escribió la persona.
    if categoria:
        resultados = buscar_por_categoria_o_alias(categoria, canton)
        if consulta:
            palabras_consulta = set(normalizar(consulta).split())
            resultados = [r for r in resultados if palabras_consulta & set(normalizar(str(r.get("Nombre",""))+" "+str(r.get("Descripción",""))).split())]
    elif es_solo_palabra_de_categoria:
        resultados = []
    else:
        resultados = buscar_lugares(consulta=consulta, canton=canton) if (consulta or canton) else []
        # El mapa pide TODOS los lugares cuando no hay filtros (todos=1). Antes devolvía una lista
        # vacía y el mapa decía "No hay lugares para ese filtro".
        if not resultados and todos and not consulta:
            resultados = buscar_lugares(canton=canton) if canton else buscar_lugares()

    # 2. Si no encontró nada (o se saltó a propósito) y NO se eligió una
    # categoría manual en el dropdown, se intenta detectar la categoría real a
    # partir de lo que escribió (igual que hace Mana en el chat) — ej. "hotel"
    # -> Alojamiento, "surf" -> combinar playas + surf, etc. Esto evita que el
    # buscador de la página quede "más tonto" que el chat para el mismo tipo
    # de búsqueda.
    if not resultados and consulta and not categoria:
        texto_norm = normalizar(consulta)
        if "surf" in texto_norm:
            resultados_surf = buscar_lugares(consulta="surf", canton=canton)
            resultados_playas = buscar_lugares(consulta="playas", canton=canton)
            vistos = {r["Nombre"] for r in resultados_surf}
            resultados = resultados_surf + [r for r in resultados_playas if r["Nombre"] not in vistos]
        else:
            if not es_solo_palabra_de_categoria:
                categoria_detectada, canton_detectado = interpretar_consulta(consulta)
            canton_final = canton or canton_detectado
            if categoria_detectada and categoria_detectada != "GENERAL":
                resultados = buscar_por_grupo_categorias(expandir_grupo_de_categoria(categoria_detectada), canton_final)
            elif canton_final:
                resultados = buscar_lugares(canton=canton_final)

    return {"total": len(resultados), "lugares": resultados}

@app.get("/eventos")
def eventos(canton: str = "", categoria: str = ""):
    resultados = buscar_eventos(canton=canton, categoria=categoria)
    return {"total": len(resultados), "eventos": resultados}

@app.get("/cantones")
@app.head("/cantones")
def cantones():
    return {"cantones": obtener_cantones()}

@app.get("/comunidad")
def comunidad():
    return {"publicaciones": obtener_comunidad()}

# ── RESPUESTAS FIJAS ──
# Varias respuestas fijas terminan con una pregunta de seguimiento implícita.
# Este mapa dice, para cada una, a qué categoría real de la base de datos apunta
# esa pregunta (y opcionalmente un cantón sugerido), para poder resolverla de
# verdad si el usuario confirma con un "sí" o similar.
CATEGORIA_SEGUIMIENTO_POR_CLAVE = {
    "como_llegar": {"categoria": "Transporte", "canton": ""},
    "ballenas": {"categoria": "Agenciamiento Turístico", "canton": "sucre"},
    "rutas": {"categoria": "Alojamiento", "canton": ""},
    "ruta_pareja": {"categoria": "Alojamiento", "canton": ""},
    "ruta_familia": {"categoria": "Alojamiento", "canton": ""},
    "ruta_un_dia": {"categoria": "Alojamiento", "canton": ""},
}

RESPUESTAS_FIJAS = {
    "saludo": {
        "respuesta": "¡Hola! Soy **Mana** 🌊, tu guía digital del Norte de Manabí.\n\nPuedo ayudarte a encontrar:\n📍 Lugares turísticos, playas y naturaleza\n🏨 Hospedaje en los cinco cantones\n🍽️ Restaurantes y gastronomía típica\n🏄 Actividades y deportes\n📅 Eventos y festivales\n💰 Cajeros, bancos y servicios\n\n¿Qué estás buscando hoy?"
    },
    "gracias": {
        "respuesta": "¡Con mucho gusto! 😊 Estoy aquí para ayudarte a descubrir el norte de Manabí. ¿Hay algo más en lo que pueda ayudarte?"
    },
    "quien_eres": {
        "respuesta": "Soy **Mana** 🌊, la guía digital del Norte de Manabí.\n\nFui creada para ayudarte a descubrir los cinco cantones: **Pedernales, Jama, San Vicente, Sucre y Chone**.\n\nPuedes preguntarme sobre hospedaje, restaurantes, playas, eventos, cajeros, transporte y mucho más. ¿En qué puedo ayudarte?"
    },
    "clima": {
        "respuesta": "🌤️ **Clima del Norte de Manabí:**\n\n**Temporada seca** (junio - noviembre): Días soleados, pocas lluvias, ideal para playa y surf. Temperatura promedio 24-28°C.\n\n**Temporada de lluvias** (diciembre - mayo): Más calurosa y húmeda, mayor vegetación. Temperatura promedio 26-32°C.\n\n🐋 **Ballenas:** Junio a septiembre, especialmente en Bahía de Caráquez.\n\n🏄 **Surf:** Todo el año en Canoa, mejores olas en temporada seca.\n\n¿Quieres saber sobre algún cantón específico?"
    },
    "como_llegar": {
        "respuesta": "🚌 **Cómo llegar al Norte de Manabí:**\n\n**Desde Quito:**\n- Bus directo a Pedernales (~5 hrs), Bahía (~6 hrs) o Chone (~5 hrs)\n- Cooperativas: Flota Bolívar, Reina del Camino, CITM\n\n**Desde Guayaquil:**\n- Bus a Bahía (~4 hrs) o Pedernales (~5 hrs)\n\n**Desde Manta:**\n- Bus a Bahía (~2 hrs) o Canoa (~2.5 hrs)\n\n**Movilidad interna:**\n- Taxis y mototaxis en todos los cantones\n- Ferry entre Bahía y San Vicente (5 minutos)\n\n¿Necesitas info sobre transporte en algún cantón?"
    },
    "rutas": {
        "respuesta": "🗺️ **Rutas recomendadas:**\n\n**Fin de semana (2 días):**\n📍 Día 1: Bahía de Caráquez → San Vicente → Canoa\n📍 Día 2: Jama → Pedernales\n\n**3 días:** Todo lo anterior + una noche extra en Canoa para surfear con calma\n\n**4 días:** Todo lo anterior + Chone\n\n**7 días:** Recorrido completo por los 5 cantones\n\n**2 semanas:** El recorrido completo, sin prisa, con 2-3 noches por cantón para conocer también las parroquias rurales\n\n💡 Hospédate al menos una noche en Canoa y una en Bahía. ¿Busco opciones de hospedaje en alguna zona?"
    },
    "ruta_pareja": {
        "respuesta": "💑 **Ruta romántica para pareja:**\n\n📍 **Bahía de Caráquez** — atardecer en el malecón, cena con vista al mar\n📍 **Canoa** — caminata por la playa al amanecer, surf en pareja\n📍 **San Vicente** — hospedaje boutique con vista al océano\n\n💡 Los ecolodges de la zona suelen tener las vistas más románticas. ¿Busco opciones de hospedaje para dos?"
    },
    "ruta_familia": {
        "respuesta": "👨‍👩‍👧‍👦 **Ruta en familia:**\n\n📍 **Pedernales** — playas extensas y tranquilas, ideal para niños\n📍 **Jama** — naturaleza y espacios abiertos\n📍 **Bahía de Caráquez** — Museo Bahía de Caráquez, actividades culturales\n\n💡 Busca hospedajes con piscina y zonas de juego. ¿Te ayudo a encontrar opciones familiares en algún cantón?"
    },
    "ruta_un_dia": {
        "respuesta": "☀️ **Conoce un cantón en un día:**\n\nCada cantón se puede explorar bien en una jornada:\n📍 **Canoa/San Vicente** — playa, surf y malecón\n📍 **Bahía de Caráquez** — cultura, gastronomía y el muelle\n📍 **Pedernales** — playas tranquilas\n📍 **Jama** — naturaleza y sitios arqueológicos\n📍 **Chone** — gastronomía y vida de río\n\n¿Cuál cantón te interesa? Te doy un itinerario más detallado."
    },
    "ballenas": {
        "respuesta": "🐋 **Avistamiento de ballenas jorobadas:**\n\nMejor época: **junio a septiembre**.\n\n📍 Principal punto de salida: **Bahía de Caráquez** — tours desde el muelle turístico entre 7h00 y 9h00.\n\n¿Busco agencias de turismo en Bahía que ofrezcan este tour?"
    },
    "que_hacer": {
        "respuesta": "🌊 **Lo mejor del Norte de Manabí:**\n\n🏄 **Aventura:** Surf en Canoa, kayak, parapente\n🐋 **Naturaleza:** Ballenas (jun-sep), Isla Corazón, Humedal La Segua, Mache-Chindul\n🍽️ **Gastronomía:** Ceviche, seco de pato, viche de pescado, bolón con queso\n🏛️ **Cultura:** Museo de Bahía, sitios Jama-Coaque en Chirije y San Isidro\n🌅 **Relax:** Playas en Pedernales, atardeceres en el mirador de Bahía\n\n¿Te busco lugares específicos en algún cantón?"
    },
    "seguridad": {
        "respuesta": "🔒 **Seguridad en el Norte de Manabí:**\n\nEn general es una zona turística tranquila.\n\n✅ Bahía, Canoa y Pedernales son seguros para visitantes\n✅ Mantén tus pertenencias cerca en mercados\n✅ Viaja durante el día entre cantones\n\n📞 **Emergencias:**\n- Policía: 101\n- Bomberos: 102\n- ECU911: 911\n\n¿Necesitas info sobre hospitales o policía en algún cantón?"
    },
    "que_es_manabia": {
        "respuesta": "Manabía es la plataforma inteligente del Norte de Manabí. Reúne en un solo lugar información sobre playas, naturaleza, gastronomía, cultura, eventos, rutas y experiencias para ayudarte a descubrir la región de forma sencilla y personalizada. 🌊"
    },
    "es_gratis": {
        "respuesta": "Sí, es completamente gratuito. El acceso a la plataforma y todas las consultas conmigo son gratis, y no necesitas registrarte para usar la mayor parte del sitio. 🌊"
    },
    "registrar_negocio": {
        "respuesta": "¡Con gusto! Puedes solicitar la incorporación de tu negocio (hotel, restaurante, cafetería, operador turístico, artesanía, museo, etc.) escribiendo a **manabia963@gmail.com** o a través del formulario de Contáctanos en el sitio."
    },
    "publicar_evento": {
        "respuesta": "Sí, instituciones públicas, organizaciones, empresas y gestores culturales pueden solicitar la publicación de un evento en el calendario oficial. Escríbenos a **manabia963@gmail.com** con los detalles."
    },
    "reportar_error": {
        "respuesta": "Gracias por avisar — usa el formulario de Contáctanos (elige 'Reportar información incorrecta') o escríbenos directo a **manabia963@gmail.com** contándonos qué dato está mal, y lo corregimos lo antes posible."
    },
    "privacidad_datos": {
        "respuesta": "Respetamos tu privacidad. Tus datos personales se usan únicamente para mejorar tu experiencia y se manejan según nuestra Política de Privacidad, que puedes revisar en el footer del sitio."
    },
    "contactar_equipo": {
        "respuesta": "Puedes contactarnos por el formulario de Contáctanos en el sitio, o directo a **manabia963@gmail.com**. ¡Con gusto te ayudamos!"
    },
    "cantones_cubiertos": {
        "respuesta": "Actualmente cubrimos los cinco cantones del Norte de Manabí: **Pedernales, Jama, San Vicente, Sucre (Bahía de Caráquez) y Chone**. 🌊"
    },
    "como_usar_sitio": {
        "respuesta": "Puedes encontrar lugares de tres maneras: conversando conmigo (como ahora), explorando el mapa interactivo, o navegando por categorías como playas, gastronomía, naturaleza, cultura y eventos."
    },
    "que_info_hay": {
        "respuesta": "Tenemos información sobre playas, restaurantes, hoteles, cafeterías, museos, iglesias, miradores, senderos, reservas naturales, deportes, eventos, ferias y fiestas tradicionales del Norte de Manabí."
    },
    "que_es_mapa": {
        "respuesta": "El Mapa Interactivo te permite localizar fácilmente playas, restaurantes, hoteles, atractivos turísticos, eventos y otros lugares de interés — lo encuentras en el botón de mapa dentro del sitio."
    },
    "que_es_calendario": {
        "respuesta": "El Calendario de Eventos es la agenda actualizada del Norte de Manabí — ahí encuentras festivales, actividades culturales, eventos deportivos, ferias gastronómicas y celebraciones."
    },
    "recomendaciones_personalizadas": {
        "respuesta": "Sí, adapto mis sugerencias según lo que me cuentes: viajes en pareja, familias, aventura, naturaleza, gastronomía, presupuesto o el tiempo que tengas disponible. Cuéntame más y te ayudo. 🌊"
    },
    "perfiles_destacados": {
        "respuesta": "Sí, Manabía cuenta con perfiles Premium para negocios que quieran mejorar su presencia, mostrar más fotos, incluir promociones y acceder a herramientas adicionales. Escribe a **manabia963@gmail.com** para más info."
    },
    "financiamiento": {
        "respuesta": "Manabía se sostiene mediante servicios Premium para empresas, campañas promocionales y alianzas institucionales, siempre manteniendo una experiencia clara y transparente para quien la usa."
    },
    "contenido_patrocinado": {
        "respuesta": "Sí, cuando un contenido sea patrocinado va a aparecer claramente identificado. Siempre priorizo lo que de verdad te sirve, no lo que paguen más."
    },
    "fuente_informacion": {
        "respuesta": "Trabajamos con fuentes oficiales, instituciones locales, organizaciones, empresas y colaboradores del territorio. Toda la información se revisa y actualiza periódicamente."
    },
    "frecuencia_actualizacion": {
        "respuesta": "La plataforma está en actualización permanente — eventos, horarios y servicios se revisan continuamente para que la información sea lo más precisa posible."
    },
    "funciona_movil": {
        "respuesta": "Sí, Manabía funciona en computadoras, tabletas y celulares sin necesidad de descargar nada — simplemente entra desde el navegador de tu teléfono. 📱"
    },
    "los_5_cantones": {
        "respuesta": "El Norte de Manabí está formado por **5 cantones**:\n\n📍 **Pedernales** — cabecera cantonal, con Cojimíes (puerto pesquero) y 10 de Agosto\n📍 **Jama** — su única parroquia formal es Jama; incluye comunas como El Matal, Tabuga y Don Juan\n📍 **San Vicente** — el cantón más joven de Manabí (1999), incluye Canoa, famosa por sus playas de surf\n📍 **Sucre** — cabecera en Bahía de Caráquez, con Leónidas Plaza, Charapotó y San Isidro\n📍 **Chone** — el cantón más extenso de Manabí, con 7 parroquias rurales\n\n¿Quieres que te cuente las parroquias de alguno en particular?"
    },
}

# Parroquias reales por cantón (de la hoja Cantones), para responder preguntas
# como "parroquias de Chone" con datos exactos en vez de perderse.
PARROQUIAS_POR_CANTON = {
    "pedernales": "Pedernales tiene 3 parroquias: **Pedernales** (cabecera cantonal), **Cojimíes** (puerto pesquero, con playa a 35 km al norte) y **10 de Agosto** (zona montañosa).",
    "jama": "Jama tiene una sola parroquia formal, que es **Jama** (la cabecera cantonal). El resto del cantón se organiza en 42 comunas sin parroquias rurales formales, entre las que destacan La Cabuya, El Matal, Puerto Cabuyal, La Mocora, Venado, Colorado, Tabuga y Don Juan.",
    "san vicente": "San Vicente tiene 2 parroquias: **San Vicente** (cabecera cantonal, el cantón más joven de Manabí, creado en 1999) y **Canoa** (su principal destino turístico, con ~40 km de playas para surf y deportes acuáticos).",
    "sucre": "Sucre tiene 4 parroquias: **Bahía de Caráquez** (cabecera cantonal), **Leónidas Plaza** (parroquia urbana), **Charapotó** (una de las poblaciones más antiguas de Manabí, con las playas de San Jacinto y San Clemente) y **San Isidro** (separada geográficamente del resto del cantón, con el importante sitio arqueológico Jama Coaque).",
    "chone": "Chone es el cantón más extenso de Manabí, con 9 parroquias: **Chone** y **Santa Rita** (urbanas), y **Canuto, Convento, Chibunga, San Antonio, Eloy Alfaro, Ricaurte y Boyacá** (rurales).",
}
# La gente suele decir "Bahía" en vez de "Sucre" (el nombre real del cantón) --
# se apunta al mismo texto para que responda igual sin importar cuál use.
PARROQUIAS_POR_CANTON["bahia de caraquez"] = PARROQUIAS_POR_CANTON["sucre"]
PARROQUIAS_POR_CANTON["bahia"] = PARROQUIAS_POR_CANTON["sucre"]

# Búsqueda inversa: dado el nombre de una parroquia, a qué cantón pertenece.
# Cubre las mismas variantes que ya reconoce interpretar_consulta (canoa,
# charapoto, cojimies, etc.) para responder preguntas del tipo "¿de qué
# cantón es Charapotó?" con el nombre real del cantón.
PARROQUIA_A_CANTON = {
    "cojimies": "Pedernales",
    "canoa": "San Vicente",
    "charapoto": "Sucre",
    "san isidro": "Sucre",
    "leonidas": "Sucre",
    "bahia de caraquez": "Sucre",
    "bahia": "Sucre",
    "santa rita": "Chone",
    "canuto": "Chone",
    "el matal": "Jama",
    "don juan": "Jama",
    "tabuga": "Jama",
    "cabo pasado": "Jama",
    "briceno": "San Vicente",
    "san jacinto": "Sucre",
    "san clemente": "Sucre",
    "chirije": "Sucre",
    "la cabuya": "Pedernales",
    "atahualpa": "Pedernales",
}

# Cultura e historia del Norte de Manabí — mismo contenido que ya usamos en la
# sección "Historia y Cultura" del sitio, resumido para que Mana lo sepa
# también en el chat. Se suman al mismo diccionario de respuestas fijas.
RESPUESTAS_FIJAS["jama_coaque"] = {"respuesta": "La cultura Jama-Coaque floreció entre el 350 a.C. y 1530 d.C. en la costa norte de Manabí, desde el cabo de San Francisco hasta Bahía de Caráquez, en los valles de los ríos Jama y Coaque. Fue una sociedad jerarquizada de carácter teocrático, célebre por sus figurinas de arcilla con pastillaje (chamanes, guerreros, músicos) y su orfebrería en oro y platino. Puedes conocer más en el Museo Arqueológico de Jama o en la sección 'Sobre Manabí' del sitio. 🏺"}
RESPUESTAS_FIJAS["amorfino"] = {"respuesta": "El amorfino es la voz poética tradicional del Norte de Manabí — versos breves, muchas veces improvisados, que combinan la herencia de las coplas españolas con el ingenio del campo manabita. Se cantan en contrapunto entre hombres y mujeres durante rodeos montuvios, fiestas patronales y ferias. En 2011 fue declarado Patrimonio Cultural Inmaterial del Ecuador. 🎶"}
RESPUESTAS_FIJAS["mision_geodesica"] = {"respuesta": "En 1736 llegó a Manabí la Misión Geodésica Francesa, liderada por Charles Marie de La Condamine, para medir la verdadera forma de la Tierra. El norte de la provincia formaba parte de la Gobernación de Esmeraldas bajo el sabio riobambeño Pedro Vicente Maldonado, clave en la expedición y autor del primer mapa detallado de la región. 🗺️"}
RESPUESTAS_FIJAS["iche_cultura"] = {"respuesta": "Iche es un ecosistema gastronómico en San Vicente, impulsado por la Fundación Fuegos tras el terremoto de 2016. Combina una escuela de cocina, un restaurante laboratorio y un incubador de emprendimientos, rescatando ingredientes ancestrales como el maní, el plátano y la salprieta. 🔥"}
RESPUESTAS_FIJAS["museo_montubio"] = {"respuesta": "El Museo de la Cultura Montubia, en San Isidro (cantón Sucre), es el primero dedicado a la cultura montubia en todo Ecuador. Abierto desde marzo de 2024 por la Fundación Raíces y Sueños, reúne amorfinos, música tradicional y piezas arqueológicas de las culturas Valdivia, Manteña y Jama-Coaque que habitaron la zona antes que el pueblo montubio. 🌾"}
RESPUESTAS_FIJAS["temporada_ballenas_info"] = {"respuesta": "La temporada de avistamiento de ballenas jorobadas en el Norte de Manabí va de **junio a septiembre**, con Bahía de Caráquez como principal punto de salida de los tours. 🐋"}
RESPUESTAS_FIJAS["moneda"] = {"respuesta": "En Ecuador (y por lo tanto en todo Manabí) se usa el **dólar estadounidense (USD)** como moneda oficial desde el año 2000. 💵"}
RESPUESTAS_FIJAS["clima_manabi"] = {"respuesta": "El Norte de Manabí tiene clima tropical de costa, con dos temporadas marcadas: la **época seca** (junio a noviembre, ideal para playa, con cielos más despejados) y la **época lluviosa** (diciembre a mayo, más calor y aguaceros ocasionales, pero también el mar más cálido). 🌤️"}
RESPUESTAS_FIJAS["como_llegar_general"] = {"respuesta": "Puedes llegar en bus interprovincial desde Quito o Guayaquil (varias cooperativas como Reina del Camino o COACTUR tienen rutas directas a Pedernales, Chone, Bahía de Caráquez y San Vicente), o en carro/taxi por la Ruta del Spondylus si vienes desde Esmeraldas o Manta. El aeropuerto más cercano con vuelos comerciales es el de Manta. ¿A qué cantón quieres llegar? Te ayudo a ubicar la cooperativa de transporte más cercana."}
RESPUESTAS_FIJAS["idioma"] = {"respuesta": "El idioma que se habla en todo el Norte de Manabí es el **español**. Algunos hoteles y operadores turísticos también atienden en inglés. 🗣️"}

# Preguntas frecuentes que Mana puede responder directamente (además de todo lo
# de arriba). El texto completo de estas y otras preguntas también está
# disponible para el usuario en la sección "Preguntas frecuentes" del sitio.
FRASES_FAQ = {
    "que es manabia": "que_es_manabia",
    "que es esta pagina": "que_es_manabia",
    "que es este sitio": "que_es_manabia",
    "manabia es gratis": "es_gratis",
    "app es gratis": "es_gratis",
    "sitio es gratis": "es_gratis",
    "pagina es gratis": "es_gratis",
    "tiene costo usar": "es_gratis",
    "cuesta usar manabia": "es_gratis",
    "cuesta usar la app": "es_gratis",
    "necesito registrarme": "es_gratis",
    "necesito crear cuenta": "es_gratis",
    "necesito una cuenta": "es_gratis",
    "aparecer mi negocio": "registrar_negocio",
    "registrar mi negocio": "registrar_negocio",
    "registro mi negocio": "registrar_negocio",
    "como registro": "registrar_negocio",
    "publicar mi negocio": "registrar_negocio",
    "incluir mi negocio": "registrar_negocio",
    "agregar mi negocio": "registrar_negocio",
    "sumar mi negocio": "registrar_negocio",
    "tengo un negocio": "registrar_negocio",
    "tengo un hotel": "registrar_negocio",
    "tengo un restaurante": "registrar_negocio",
    "publicar un evento": "publicar_evento",
    "publicar mi evento": "publicar_evento",
    "agregar un evento": "publicar_evento",
    "dato incorrecto": "reportar_error",
    "informacion incorrecta": "reportar_error",
    "informacion esta mal": "reportar_error",
    "reportar un error": "reportar_error",
    "reportar informacion": "reportar_error",
    "protegen mi informacion": "privacidad_datos",
    "politica de privacidad": "privacidad_datos",
    "que hacen con mis datos": "privacidad_datos",
    "contactar al equipo": "contactar_equipo",
    "hablar con el equipo": "contactar_equipo",
    "contactar manabia": "contactar_equipo",
    "hablar con una persona": "contactar_equipo",
    "que cantones cubre": "cantones_cubiertos",
    "que cantones tiene manabia": "cantones_cubiertos",
    "cuantos cantones": "cantones_cubiertos",
    "que cantones abarca": "cantones_cubiertos",
    "como funciona el sitio": "como_usar_sitio",
    "como funciona la pagina": "como_usar_sitio",
    "como funciona esta pagina": "como_usar_sitio",
    "como uso esta pagina": "como_usar_sitio",
    "como uso este sitio": "como_usar_sitio",
    "como uso manabia": "como_usar_sitio",
    "que informacion tiene manabia": "que_info_hay",
    "que puedo encontrar en manabia": "que_info_hay",
    "que hay en esta pagina": "que_info_hay",
    "que hay en este sitio": "que_info_hay",
    "que es el mapa interactivo": "que_es_mapa",
    "para que sirve el mapa": "que_es_mapa",
    "que es el calendario de eventos": "que_es_calendario",
    "para que sirve el calendario": "que_es_calendario",
    "recomendaciones son personalizadas": "recomendaciones_personalizadas",
    "recomendaciones de mana son personalizadas": "recomendaciones_personalizadas",
    "perfiles destacados": "perfiles_destacados",
    "perfil premium": "perfiles_destacados",
    "cuenta premium": "perfiles_destacados",
    "planes premium": "perfiles_destacados",
    "como se financia manabia": "financiamiento",
    "de que vive manabia": "financiamiento",
    "como ganan dinero": "financiamiento",
    "recomendaciones patrocinadas": "contenido_patrocinado",
    "contenido patrocinado": "contenido_patrocinado",
    "de donde sacan la informacion": "fuente_informacion",
    "de donde viene la informacion de manabia": "fuente_informacion",
    "fuentes de informacion de manabia": "fuente_informacion",
    "con que frecuencia se actualiza": "frecuencia_actualizacion",
    "cada cuanto actualizan": "frecuencia_actualizacion",
    "que tan actualizada esta la informacion": "frecuencia_actualizacion",
    "funciona en el celular": "funciona_movil",
    "funciona en el telefono": "funciona_movil",
    "hay app movil": "funciona_movil",
    "tienen aplicacion movil": "funciona_movil",
    "puedo usar manabia desde el celular": "funciona_movil",
    "5 cantones": "los_5_cantones",
    "cinco cantones": "los_5_cantones",
    "cuantos cantones": "los_5_cantones",
    "cuales son los cantones": "los_5_cantones",
    "que cantones hay": "los_5_cantones",
    "cantones de manabi": "los_5_cantones",
    "cantones del norte de manabi": "los_5_cantones",
}
FRASES_FAQ["que es la cultura jama coaque"] = "jama_coaque"
FRASES_FAQ["que es la cultura jama-coaque"] = "jama_coaque"
FRASES_FAQ["quienes fueron los jama coaque"] = "jama_coaque"
FRASES_FAQ["quienes fueron los jama-coaque"] = "jama_coaque"
FRASES_FAQ["que es jama coaque"] = "jama_coaque"
FRASES_FAQ["que es jama-coaque"] = "jama_coaque"
FRASES_FAQ["que es el amorfino"] = "amorfino"
FRASES_FAQ["que es un amorfino"] = "amorfino"
FRASES_FAQ["que es la mision geodesica"] = "mision_geodesica"
FRASES_FAQ["que es la mision geodesica francesa"] = "mision_geodesica"
FRASES_FAQ["quien fue pedro vicente maldonado"] = "mision_geodesica"
FRASES_FAQ["que es el proyecto iche"] = "iche_cultura"
FRASES_FAQ["que es iche"] = "iche_cultura"
FRASES_FAQ["proyecto iche"] = "iche_cultura"
# NOTA: a propósito NO se agrega "iche" sola como disparador -- "viche" (el
# plato típico) la contiene como subcadena ("v-iche"), y hubiera interceptado
# por error cualquier pregunta sobre viche con la respuesta del proyecto Iche.
FRASES_FAQ["que es el museo de la cultura montubia"] = "museo_montubio"
FRASES_FAQ["que es la cultura montubia"] = "museo_montubio"
FRASES_FAQ["cuando es la temporada de ballenas"] = "temporada_ballenas_info"
FRASES_FAQ["cuando puedo ver ballenas"] = "temporada_ballenas_info"
FRASES_FAQ["que moneda se usa"] = "moneda"
FRASES_FAQ["que moneda usan"] = "moneda"
FRASES_FAQ["con que moneda se paga"] = "moneda"
FRASES_FAQ["como es el clima"] = "clima_manabi"
FRASES_FAQ["que clima hace"] = "clima_manabi"
FRASES_FAQ["cual es la mejor epoca para viajar"] = "clima_manabi"
FRASES_FAQ["cuando es mejor viajar"] = "clima_manabi"
FRASES_FAQ["como llego a manabi"] = "como_llegar_general"
FRASES_FAQ["como llego al norte de manabi"] = "como_llegar_general"
FRASES_FAQ["como puedo llegar"] = "como_llegar_general"
FRASES_FAQ["que idioma se habla"] = "idioma"
FRASES_FAQ["que idioma hablan"] = "idioma"
# Conectar frases exactas que la persona probó y no coincidían con nada
FRASES_FAQ["como funciona manabia"] = "como_usar_sitio"
FRASES_FAQ["de donde proviene la informacion"] = "fuente_informacion"
FRASES_FAQ["lugares turisticos"] = "que_info_hay"
FRASES_FAQ["que lugares turisticos hay"] = "que_info_hay"
FRASES_FAQ["lugares turisticos del norte de manabi"] = "que_info_hay"

# Preguntas nuevas, coloquiales, que alguien investigando la zona haría —
# usando siempre datos ya verificados en el proyecto, nunca inventados.
RESPUESTAS_FIJAS["gentilicio"] = {"respuesta": "A las personas de Manabí se les dice **manabitas**. 🌊"}
FRASES_FAQ["como se le dice a la gente de manabi"] = "gentilicio"
FRASES_FAQ["gentilicio de manabi"] = "gentilicio"
FRASES_FAQ["como se les dice a los de manabi"] = "gentilicio"

RESPUESTAS_FIJAS["dias_recomendados"] = {"respuesta": "Depende de tu ritmo, pero como referencia: con **3 a 4 días** puedes conocer lo esencial de 2 o 3 cantones (playa, algún sitio natural y gastronomía). Para recorrer los 5 cantones con calma, sin apuros, lo ideal es pensar en **una semana**. ¿Quieres que te arme una ruta según los días que tengas?"}
FRASES_FAQ["cuantos dias necesito"] = "dias_recomendados"
FRASES_FAQ["cuantos dias se necesitan"] = "dias_recomendados"
FRASES_FAQ["cuantos dias recomiendas"] = "dias_recomendados"

FRASES_FAQ["es seguro viajar a manabi"] = "seguridad"
FRASES_FAQ["es seguro visitar manabi"] = "seguridad"
FRASES_FAQ["que tan seguro es"] = "seguridad"

RESPUESTAS_FIJAS["comida_tipica_que_probar"] = {"respuesta": "Algunos platos y bebidas típicas del Norte de Manabí que vale la pena probar: **ceviche** de la costa, **encocado de corvina**, **chame frito** (un pez de agua dulce típico de la zona), la **chicha de maíz** como bebida tradicional, y dulces como la **comida típica la Tonga**. Pregúntame por restaurantes específicos si quieres probar alguno de estos. 🍽️"}
FRASES_FAQ["que comida tipica debo probar"] = "comida_tipica_que_probar"
FRASES_FAQ["que es tipico comer"] = "comida_tipica_que_probar"
FRASES_FAQ["que se come en manabi"] = "comida_tipica_que_probar"

RESPUESTAS_FIJAS["ruta_spondylus"] = {"respuesta": "La **Ruta del Spondylus** es la carretera costera que conecta los balnearios y pueblos del litoral ecuatoriano, desde Esmeraldas hasta Guayas. El Norte de Manabí (Pedernales, Jama, San Vicente, Canoa, Bahía de Caráquez) forma parte de este corredor turístico costero. 🛣️"}
FRASES_FAQ["que es la ruta del spondylus"] = "ruta_spondylus"
FRASES_FAQ["que es la ruta spondylus"] = "ruta_spondylus"

def verificar_saludo(texto_norm: str):
    texto_limpio = texto_norm.strip()
    palabras_texto = set(texto_limpio.split())

    SALUDOS_PUROS = {"hola", "hey", "hi", "hello", "saludos", "buenas"}
    GRACIAS_PUROS = {"gracias", "grax", "thanks"}

    if len(palabras_texto) <= 3 and palabras_texto & SALUDOS_PUROS:
        return RESPUESTAS_FIJAS["saludo"]["respuesta"], "saludo"
    if len(palabras_texto) <= 4 and palabras_texto & GRACIAS_PUROS:
        return RESPUESTAS_FIJAS["gracias"]["respuesta"], "gracias"

    # "iche" como palabra exacta (no subcadena) -- así no choca con "viche"
    # (el plato), que sí contiene "iche" como subcadena pero es una palabra
    # distinta por completo.
    if "iche" in palabras_texto:
        return RESPUESTAS_FIJAS["iche_cultura"]["respuesta"], "iche_cultura"

    for frase, clave in FRASES_FAQ.items():
        if frase in texto_limpio:
            return RESPUESTAS_FIJAS[clave]["respuesta"], clave

    FRASES_EXACTAS = {
        "buenos dias": "saludo",
        "buenas tardes": "saludo",
        "buenas noches": "saludo",
        "quien eres": "quien_eres",
        "que eres": "quien_eres",
        "como te llamas": "quien_eres",
        "quien es mana": "quien_eres",
        "que es mana": "quien_eres",
        "para que sirves": "quien_eres",
        "que puedes hacer": "quien_eres",
        "que puedes": "quien_eres",
        "en que me ayudas": "quien_eres",
        "como me ayudas": "quien_eres",
        "que sabes": "quien_eres",
        "muchas gracias": "gracias",
        "thank you": "gracias",
        "como llegar": "como_llegar",
        "como ir": "como_llegar",
        "desde quito": "como_llegar",
        "desde guayaquil": "como_llegar",
        "desde manta": "como_llegar",
        "llegar al norte": "como_llegar",
        "como me movilizo": "como_llegar",
        "ver ballenas": "ballenas",
        "ballena jorobada": "ballenas",
        "avistamiento de ballenas": "ballenas",
        "avistamiento": "ballenas",
        "fin de semana": "rutas",
        "plan de viaje": "rutas",
        "2 dias": "rutas",
        "dos dias": "rutas",
        "3 dias": "rutas",
        "tres dias": "rutas",
        "1 semana": "rutas",
        "una semana": "rutas",
        "2 semanas": "rutas",
        "dos semanas": "rutas",
        "viaje en pareja": "ruta_pareja",
        "ruta en pareja": "ruta_pareja",
        "plan en pareja": "ruta_pareja",
        "escapada romantica": "ruta_pareja",
        "viaje romantico": "ruta_pareja",
        "viaje en familia": "ruta_familia",
        "ruta en familia": "ruta_familia",
        "plan en familia": "ruta_familia",
        "con niños": "ruta_familia",
        "con ninos": "ruta_familia",
        "un cantón en un día": "ruta_un_dia",
        "un canton en un dia": "ruta_un_dia",
        "conocer un canton": "ruta_un_dia",
        "es seguro": "seguridad",
        "es peligroso": "seguridad",
        "que hacer en el norte": "que_hacer",
        "que visitar en el norte": "que_hacer",
        "recomendaciones": "que_hacer",
    }

    for frase, clave in FRASES_EXACTAS.items():
        if frase in texto_limpio:
            return RESPUESTAS_FIJAS[clave]["respuesta"], clave

    PALABRAS_CORTAS = {
        "clima": "clima",
        "temperatura": "clima",
        "itinerario": "rutas",
        "recorrido": "rutas",
        "ruta": "rutas",
        "rutas": "rutas",
        "ballenas": "ballenas",
        "seguridad": "seguridad",
    }

    for palabra, clave in PALABRAS_CORTAS.items():
        if palabra in palabras_texto:
            return RESPUESTAS_FIJAS[clave]["respuesta"], clave

    return None, None

def escapar_markdown(texto: str) -> str:
    """Elimina todos los asteriscos del texto"""
    if not texto:
        return texto
    return str(texto).replace('*', '')

PALABRAS_EVENTO = {"evento", "eventos", "festival", "festivales", "feria", "ferias", "actividad", "actividades", "agenda", "fiesta", "fiestas"}

def detectar_consulta_evento(texto_norm: str):
    """Detecta si la pregunta es sobre eventos, y si menciona un mes específico
    (ej. 'eventos en septiembre'). Devuelve (es_sobre_eventos, mes_numero_o_None)."""
    palabras = set(texto_norm.split())
    es_evento = bool(palabras & PALABRAS_EVENTO)
    mes_detectado = None
    for nombre_mes, numero in MESES_ES.items():
        if nombre_mes in texto_norm:
            mes_detectado = numero
            break
    return es_evento, mes_detectado

def armar_respuesta_eventos(eventos: list, mes: int = None) -> tuple:
    """Arma la respuesta de eventos ordenada cronológicamente, con enlaces
    clicables (mismo patrón que armar_respuesta usa para lugares)."""
    import datetime as _dt
    hoy = _dt.date.today()

    def fecha_ordenable(ev):
        f = ev.get("Fecha Inicio", "")
        try:
            return _dt.datetime.strptime(f[:10], "%Y-%m-%d").date()
        except (ValueError, TypeError):
            return _dt.date.max  # los "Variable" quedan al final

    vigentes = []
    for ev in eventos:
        f = ev.get("Fecha Inicio", "")
        if not f:
            continue
        if f.strip().lower().startswith("variable"):
            if mes is None:  # solo se muestran eventos "Variable" si no se pidió un mes específico
                vigentes.append(ev)
            continue
        try:
            fecha_ev = _dt.datetime.strptime(f[:10], "%Y-%m-%d").date()
        except (ValueError, TypeError):
            continue
        if fecha_ev < hoy:
            continue
        if mes is not None and fecha_ev.month != mes:
            continue
        vigentes.append(ev)

    vigentes.sort(key=fecha_ordenable)

    if not vigentes:
        mes_txt = f" en {[k for k,v in MESES_ES.items() if v==mes][0]}" if mes else ""
        return f"No encontré eventos próximos{mes_txt}. ¿Te ayudo con algo más? 🌊", []

    items = []
    for i, ev in enumerate(vigentes[:6]):
        nombre = escapar_markdown(ev.get("Nombre", ""))
        canton = escapar_markdown(ev.get("Cantón", ""))
        fecha_txt = ev.get("Fecha Inicio", "")
        if fecha_txt and not fecha_txt.lower().startswith("variable"):
            try:
                d = _dt.datetime.strptime(fecha_txt[:10], "%Y-%m-%d").date()
                fecha_txt = d.strftime("%d de %B").replace(
                    "January","enero").replace("February","febrero").replace("March","marzo"
                ).replace("April","abril").replace("May","mayo").replace("June","junio"
                ).replace("July","julio").replace("August","agosto").replace("September","septiembre"
                ).replace("October","octubre").replace("November","noviembre").replace("December","diciembre")
            except (ValueError, TypeError):
                pass
        linea = f"<span class='chat-evento-link' data-idx='{i}' style='cursor:pointer;text-decoration:underline;text-decoration-style:dotted;'>📅 {nombre}</span>"
        detalles = " — ".join(filter(None, [canton, fecha_txt]))
        if detalles:
            linea += f" ({detalles})"
        if ev.get("Descripción"):
            linea += f"\n   {ev['Descripción'][:100]}"
        items.append(linea)

    cuerpo = "\n\n".join(items)
    pie = "\n\n¿Quieres más información sobre alguno?" if len(vigentes) <= 6 else f"\n\n_...y {len(vigentes)-6} más._"
    return f"Encontré estos eventos:\n\n{cuerpo}{pie}", vigentes[:6]

# Palabras que se ignoran al buscar por nombre específico
PALABRAS_IGNORAR = {
    "dame", "dime", "busca", "buscar", "informacion", "informacion",
    "sobre", "del", "de", "la", "el", "los", "las", "un", "una",
    "quiero", "saber", "conocer", "hay", "existe", "tienen",
    "donde", "cual", "cuales", "como", "que", "me", "si",
    "tener", "necesito", "necesitas", "busco", "encontrar", "encuentrame",
    "mostrar", "muestrame", "muestra", "cuentame", "dime", "por", "favor",
    "porfavor", "porfa", "para", "puedes", "podrias", "ayuda", "ayudame",
    "algo", "algun", "alguna", "en", "y", "a",
    "manabi", "manabia", "ecuador", "norte", "hacer", "hago", "haciendo",
}

# ── MEMORIA DE 1 MENSAJE ──
# Frases cortas que SOLO tienen sentido si vienen después de una pregunta de Mana.
# Ojo: nunca incluir palabras que empiecen una pregunta real (ej. "quiero", "busco"),
# o interceptarían preguntas nuevas como si fueran continuaciones.
PALABRAS_CONTINUACION = {
    "si", "dale", "ok", "okay", "claro", "vale",
    "porfa", "porfavor", "sip", "obvio", "aja", "listo", "mas", "eso"
}

def es_continuacion(texto_norm: str) -> bool:
    palabras = set(texto_norm.split())
    if len(palabras) == 0 or len(palabras) > 3:
        return False
    return bool(palabras & PALABRAS_CONTINUACION)



MENSAJE_SIN_INFO = "Perdón, no encuentro información al respecto. Solo te puedo ayudar con turismo en el **Norte de Manabí** (Pedernales, Jama, San Vicente, Sucre y Chone), y lo que sé viene únicamente de la base de datos compartida, que reúne fuentes verificadas — puedes verla completa en el **Centro de Datos**, al final de la página. Sí puedo ayudarte con hospedaje, restaurantes, playas, naturaleza, rutas, transporte y más de esa zona."
MENSAJE_FUERA_DE_ZONA = MENSAJE_SIN_INFO

def respuesta_sin_info(canton: str = "", fuera_de_zona: bool = False) -> dict:
    """Mensaje fijo cuando Mana no tiene información (o la pregunta no es del Norte de Manabí),
    con una sugerencia de evento próximo cuando hay alguno."""
    base = MENSAJE_FUERA_DE_ZONA if fuera_de_zona else MENSAJE_SIN_INFO
    r = _respuesta_sin_info_base(base, canton)
    r["_sin_info"] = True          # chat_mana puede intentar antes con Claude (conocimiento general)
    return r

def _respuesta_sin_info_base(base: str, canton: str) -> dict:
    resultados_eventos = buscar_eventos(canton=canton)
    if resultados_eventos:
        respuesta_ev, lista_eventos = armar_respuesta_eventos(resultados_eventos)
        if lista_eventos:
            return {
                "respuesta": f"{base} Mientras tanto, te puedo recomendar algún evento próximo:\n\n{respuesta_ev.split(':',1)[1].strip()}",
                "contexto": {},
                "eventos": lista_eventos
            }
    return {"respuesta": f"{base} ¿Qué necesitas? 🌊", "contexto": {}}

@app.get("/mana/estado")
def estado_mana(probar: bool = False):
    info = claude_mana.diagnostico(probar)
    # Qué conocimiento cargó este servidor (para comprobar que los archivos se subieron bien)
    info["conocimiento"] = {
        "guias_rutas_y_transporte": len(conocimiento.CHUNKS),
        "textos_de_la_pagina": len(conocimiento.SITIO),
        "documentos_de_la_pagina": sorted({c["doc"] for c in conocimiento.SITIO}),
        "lugares_en_la_base": len(buscar_lugares()),
    }
    return info


@app.post("/mana/chat")
def chat_mana(request: PreguntaRequest, http_request: Request = None):
    # Envolvente: maneja mensajes de "repíteme eso" / "no entendí" ANTES de
    # tocar la lógica normal de búsqueda, y guarda cada respuesta que Mana da
    # en el contexto (como "ultima_respuesta") para poder repetirla si lo piden.
    texto_norm = normalizar(request.texto)
    FRASES_REPETIR = [
        "repite eso", "repiteme eso", "repite lo anterior", "puedes repetir",
        "repite por favor", "que dijiste", "repite la respuesta",
        "me lo repites", "me repites eso", "como dijiste", "puedes repetirlo",
        "repiteme", "repite", "repitelo", "repitemelo", "repetir",
    ]
    FRASES_EXPLICAR_MEJOR = [
        "no entendi", "no te entendi", "explica de nuevo", "explicame de nuevo",
        "explicamelo de nuevo", "no entendi el mensaje", "puedes explicar de nuevo",
        "explica mejor", "explicalo mejor", "explicame mejor", "puedes explicar mejor",
        "no me quedo claro", "no quedo claro", "no entendi bien",
    ]
    if any(f in texto_norm for f in FRASES_REPETIR + FRASES_EXPLICAR_MEJOR):
        ultima = request.contexto.get("ultima_respuesta") if request.contexto else None
        if ultima:
            es_explicacion = any(f in texto_norm for f in FRASES_EXPLICAR_MEJOR)
            # Mana no reformula con otras palabras (no es un modelo de lenguaje),
            # así que "explica mejor" repite la misma información, pero con un
            # aviso honesto en vez de fingir que es una explicación distinta.
            prefijo = "No tengo una forma distinta de explicarlo, pero te lo comparto de nuevo por si ayuda:\n\n" if es_explicacion else ""
            return {"respuesta": prefijo + ultima, "contexto": request.contexto}
        return {
            "respuesta": "Todavía no hemos hablado de nada que pueda repetirte — ¿en qué te ayudo? 🌊",
            "contexto": request.contexto or {}
        }

    ip = _ip_cliente(http_request)
    historial_previo = (request.contexto or {}).get("historial", []) if request.contexto else []

    resultado = (_responder_por_atributo(request) or _responder_con_guia(request, ip, historial_previo)
                 or _responder_con_conocimiento(request, ip, historial_previo))
    if resultado is None:
        resultado = _chat_mana_interno(request)
        organizado = _organizar_por_tipo(request, resultado, ip, historial_previo)
        resultado = organizado if organizado is not None else _refinar_con_claude(request, resultado, ip, historial_previo)
    # Si no hay información en la base ni en los documentos, Claude intenta con conocimiento general
    # de Manabí y del turismo (señalado como tal) antes de rendirse.
    if resultado.get("_sin_info") and not resultado.get("_ya_consultado") and claude_mana.claude_activo():
        extra = _responder_con_conocimiento(request, ip, historial_previo, forzar=True)
        if extra and not extra.get("_sin_info"):
            resultado = extra
    for k in ("_resultados", "_filtros", "_sin_info", "_ya_consultado"):
        resultado.pop(k, None)

    if resultado.get("respuesta"):
        if resultado.get("contexto") is None:
            resultado["contexto"] = {}
        resultado["contexto"]["ultima_respuesta"] = resultado["respuesta"]
        # Memoria corta de la conversación (solo texto plano, últimos 3 turnos), para que
        # Claude entienda seguimientos como "¿y para niños?".
        plano = re.sub(r"<[^>]+>", "", resultado["respuesta"])[:400]
        resultado["contexto"]["historial"] = (list(historial_previo) + [{"u": request.texto[:300], "m": plano}])[-3:]
    return resultado


def _ip_cliente(http_request) -> str:
    try:
        xff = http_request.headers.get("x-forwarded-for", "")
        if xff:
            return xff.split(",")[0].strip()
        return http_request.client.host if http_request.client else "0"
    except Exception:
        return "0"


# Claves de respuestas fijas viejas que ahora se responden con las guías verificadas
# (rutas/itinerarios y transporte). Si la guía no logra puntaje, se usan estos bloques.
CLAVES_GUIA = {
    "como_llegar": ["t1", "t2"], "como_llegar_general": ["t1", "t2"],
    "rutas": ["r1", "r2"], "dias_recomendados": ["r1", "r2"],
    "ruta_pareja": ["r8", "r12"], "ruta_familia": ["r9", "r13"], "ruta_un_dia": ["r8", "r9", "r10"],
}
UMBRAL_GUIA = 5.0

# ───────────────────────── Búsqueda por característica (mascotas, niños, WiFi…) ─────────────────────────
# Se revisa la columna correspondiente de la base. Si esa columna aún no tiene datos, Mana lo dice
# con honestidad en vez de adivinar con la descripción.
ATRIBUTOS = [
    {"patron": r"mascota|perro|gato|pet ?friendly|petfriendly", "col": "Pet Friendly", "modo": "si",
     "titulo": "aceptan mascotas", "falta": "qué lugares aceptan mascotas"},
    {"patron": r"\bni(n|ñ)(o|a)s?\b|\bbebes?\b|\bhij(o|a)s\b|\bchicos\b", "col": "Es para niños", "modo": "si",
     "titulo": "aptos para niños", "falta": "qué lugares son aptos para niños"},
    {"patron": r"wi ?-?fi|internet", "col": "WiFi", "modo": "si",
     "titulo": "tienen WiFi", "falta": "qué lugares tienen WiFi"},
    {"patron": r"parqueadero|parking|estacionamiento|aparcamiento", "col": "Parking", "modo": "si",
     "titulo": "tienen parqueadero", "falta": "qué lugares tienen parqueadero"},
    {"patron": r"tarjeta", "col": "Métodos de pago", "modo": "contiene", "buscar": "tarjeta",
     "titulo": "aceptan tarjeta", "falta": "qué lugares aceptan tarjeta"},
    {"patron": r"ingles|english", "col": "Idiomas", "modo": "contiene", "buscar": "ingl",
     "titulo": "atienden en inglés", "falta": "qué lugares atienden en inglés"},
]
_PALABRAS_RUTA = ("ruta", "itinerario", "dias", "semana", "feriado", "viaje")

def _cumple_atributo(lugar: dict, attr: dict) -> bool:
    v = normalizar(str(lugar.get(attr["col"], "") or ""))
    if not v:
        return False
    if attr["modo"] == "contiene":
        return attr["buscar"] in v
    return v in ("si", "yes", "true", "x", "1", "verdadero") or v.startswith("si ") or v.startswith("si,")

def _detectar_atributo(texto_norm: str):
    for a in ATRIBUTOS:
        if re.search(a["patron"], texto_norm):
            return a
    return None

def _pool_busqueda(categoria: str, canton: str) -> list:
    if categoria and categoria != "GENERAL":
        return buscar_por_grupo_categorias(expandir_grupo_de_categoria(categoria), canton)
    return buscar_lugares(canton=canton)

def _responder_por_atributo(request: PreguntaRequest):
    texto = corregir_typos(request.texto.strip())
    texto_norm = normalizar(texto)
    ctx = request.contexto or {}
    if not texto or es_continuacion(texto_norm) or ctx.get("categoria_seguimiento"):
        return None
    if any(p in texto_norm.split() or p in texto_norm for p in _PALABRAS_RUTA):
        return None
    attr = _detectar_atributo(texto_norm)
    if not attr or re.search(r"\b(seguro|segura|seguros|seguridad|peligro\w*|riesgo\w*|enferm\w*|salud|vacuna\w*)\b", texto_norm):
        return None                      # "¿es seguro ir con niños?" es una pregunta de consejo, no un filtro
    categoria, canton = interpretar_consulta(texto)
    pool = _pool_busqueda(categoria, canton)
    zona = _zona(canton)
    donde = f" en {zona}" if zona else " en el Norte de Manabí"
    tipo = (categoria.split(",")[0].strip().lower() if categoria and categoria != "GENERAL" else "")
    todos = buscar_lugares()
    if not any(str(l.get(attr["col"], "") or "").strip() for l in todos):
        msg = (f"Todavía no tengo registrado en la base de datos {attr['falta']}: ese dato aún no está verificado, y no quiero darte información que no esté comprobada. "
               "Lo más seguro es confirmarlo directamente con el lugar por teléfono o WhatsApp.")
        if pool and tipo:
            resp, ctx_n, mostrados = armar_respuesta(pool, canton, categoria, offset=0, consulta="",
                                                     intro_custom=msg + f"\n\nMientras tanto, estas son las opciones de {tipo}{donde}:\n\n")
            return {"respuesta": resp, "contexto": ctx_n, "lugares": mostrados}
        return {"respuesta": msg + " ¿Te ayudo a buscar algún lugar en concreto? 🌊", "contexto": {}}
    cumplen = [l for l in pool if _cumple_atributo(l, attr)]
    if not cumplen:
        def _registrado(l):
            return normalizar(str(l.get(attr["col"], "") or "")) not in ("", "n/d", "nd", "n/a", "sin dato")
        con_dato = sum(1 for l in pool if _registrado(l))
        if pool and con_dato == 0:
            que = f"de {tipo}" if tipo else "de esta zona"
            txt = (f"Todavía no tengo registrado en la base si los lugares {que}{donde} tienen ese dato ({attr['titulo']}): "
                   "está sin verificar, y prefiero no inventarlo. Lo mejor es confirmarlo con el lugar por teléfono o WhatsApp. "
                   "Puedo mostrarte las opciones sin ese filtro si quieres. 🌊")
        else:
            txt = (f"De los {con_dato} lugares{donde}" + (f" (tipo: {tipo})" if tipo else "") + f" que tienen ese dato registrado, ninguno figura como «{attr['titulo']}». "
                   "Los demás están sin verificar. Puedo mostrarte las opciones sin ese filtro si quieres. 🌊")
        return {"respuesta": txt,
                "contexto": {"canton": canton, "categoria": categoria, "consulta": "", "mostrados": 0, "total": 0}}
    extra = "" if (tipo or canton) else "\n\nDime el cantón o el tipo de lugar (playas, restaurantes, hospedaje…) y lo afino."
    intro = f"Estos lugares {attr['titulo']}{donde}" + (f" ({tipo})" if tipo else "") + f" — son {len(cumplen)} en total:\n\n"
    resp, ctx_n, mostrados = armar_respuesta(cumplen, canton, categoria, offset=0, consulta="", intro_custom=intro)
    ctx_n["atributo"] = attr["col"]
    return {"respuesta": resp + extra, "contexto": ctx_n, "lugares": mostrados}


def _responder_con_guia(request: PreguntaRequest, ip: str, historial: list):
    """Preguntas de rutas/itinerarios y de transporte: se responden con las guías curadas
    (texto verificado). Si hay Claude, solo personaliza una introducción y elige bloques."""
    texto = corregir_typos(request.texto.strip())
    if not texto:
        return None
    texto_norm = normalizar(texto)
    contexto_previo = request.contexto or {}
    if re.search(r"\b(seguro|segura|seguridad|peligro\w*|riesgo\w*|enferm\w*|vacuna\w*)\b", texto_norm):
        return None                      # consejos de seguridad/salud: los responde el modo conocimiento
    # Seguimientos de preguntas anteriores ("sí", "más") se manejan en el flujo normal
    if contexto_previo.get("categoria_seguimiento") or es_continuacion(texto_norm):
        return None
    resp_fija, clave = verificar_saludo(texto_norm)
    if resp_fija and clave not in CLAVES_GUIA:
        return None

    elegidos = []
    general = conocimiento.es_pregunta_general_de_rutas(texto)
    grupo = conocimiento.grupo_de_viaje(texto)
    if grupo:
        nombres = {"pareja": "parejas", "familia": "familias", "mayores": "adultos mayores"}
        return {"respuesta": conocimiento.CHUNKS_POR_ID["r2"]["texto"] + f"\n\nPara {nombres[grupo]} tengo rutas de **1 día, 2 días, 3 días** y de **una semana**. ¿Cuántos días tienes? 🗺️", "contexto": {}}
    if general:
        elegidos = conocimiento.chunks_presentacion_rutas()
    elif conocimiento.intencion_guia(texto) or clave in CLAVES_GUIA:
        candidatos = conocimiento.buscar_guia(texto, k=3)
        categoria_db, _ = interpretar_consulta(texto)
        pide_db = bool(categoria_db) and categoria_db != "GENERAL" and not conocimiento.pide_transporte_o_precio(texto)
        if candidatos:
            mejor = candidatos[0][0]
            if mejor >= (8.0 if pide_db else UMBRAL_GUIA):
                elegidos = [c for _, c in candidatos]
        if not elegidos and clave in CLAVES_GUIA:
            elegidos = [conocimiento.CHUNKS_POR_ID[i] for i in CLAVES_GUIA[clave]]
    if not elegidos:
        return None

    lead = ""
    a_mostrar = elegidos[:1] if not general and clave not in CLAVES_GUIA else elegidos[:3]
    if general or (clave in CLAVES_GUIA and not conocimiento.buscar_guia(texto, 1)):
        a_mostrar = elegidos
    if claude_mana.claude_activo() and not general:
        d = claude_mana.consultar(texto, historial, [], elegidos[:3], ip)
        if d:
            if d["estado"] == "fuera_de_zona":
                return respuesta_sin_info("", fuera_de_zona=True)
            if d["estado"] == "sin_info":
                return respuesta_sin_info("")
            if d["guias"]:
                a_mostrar = [conocimiento.CHUNKS_POR_ID[g] for g in d["guias"]]
            lead = d["texto"]
    cuerpo = "\n\n".join(conocimiento.texto_filtrado(c, texto) for c in a_mostrar)
    respuesta = (lead + "\n\n" if lead else "") + cuerpo
    if any(c["fuente"] == "transporte" for c in a_mostrar):
        respuesta += "\n\n_Valores referenciales de noviembre de 2026; confírmalos antes de viajar._"
    return {"respuesta": respuesta, "contexto": {}}


# ───────────────────────── Conocimiento: la plataforma, cultura, historia, gastronomía… ─────────────────────────
UMBRAL_SITIO = 6.0          # puntaje mínimo para responder sin IA con un texto de la página

def _responder_con_conocimiento(request: PreguntaRequest, ip: str, historial: list, forzar: bool = False):
    """Preguntas que no son 'búsqueda de un lugar': qué es Manabía, preguntas frecuentes, cultura,
    historia, tradiciones, gastronomía, cantones, privacidad… Con Claude: responde con los textos de
    la página + guías + lugares de la base como contexto verificado (y conocimiento general de Manabí,
    señalado como tal). Sin Claude: devuelve el texto de la página que mejor responde."""
    texto = corregir_typos(request.texto.strip())
    if len(texto) < 4:
        return None
    texto_norm = normalizar(texto)
    ctx_prev = request.contexto or {}
    if ctx_prev.get("categoria_seguimiento") or es_continuacion(texto_norm):
        return None
    resp_fija, _ = verificar_saludo(texto_norm)
    if resp_fija and not re.search(r"\b(seguro|segura|seguridad|peligro\w*|riesgo\w*|enferm\w*|vacuna\w*)\b", texto_norm):
        return None
    info = conocimiento.pide_conocimiento(texto)
    categoria, canton = interpretar_consulta(texto)
    hay_cat = bool(categoria) and categoria != "GENERAL"
    if hay_cat and not info and not forzar:
        return None                      # búsqueda de lugares: la resuelve la base de datos
    candidatos = conocimiento.mejor_candidato_sitio(texto, 4)
    mejor = candidatos[0][0] if candidatos else 0.0
    cubre = bool(candidatos) and conocimiento.cobertura_sitio(texto, candidatos[0][1]) >= 0.99 and mejor >= 2.0
    activo = claude_mana.claude_activo()
    palabras = len(texto_norm.split())
    if not forzar and not info and not (activo and not hay_cat and not canton and palabras >= 3) and mejor < UMBRAL_SITIO * 1.6:
        return None

    sitio = [c for s, c in candidatos if s >= max(2.0, mejor * 0.45)][:3]
    if re.search(r"contact|correo|escrib|whatsapp|mail", texto_norm) and "contacto_1" in conocimiento.SITIO_POR_ID \
            and conocimiento.SITIO_POR_ID["contacto_1"] not in sitio:
        sitio.append(conocimiento.SITIO_POR_ID["contacto_1"])
    guias = []
    g = conocimiento.buscar_guia(texto, k=2) if conocimiento.intencion_guia(texto) else []
    if g and g[0][0] >= UMBRAL_GUIA:
        guias = [c for _, c in g][:2]
    try:
        lugares = buscar_lugares(consulta=texto, canton=canton, categoria=categoria if hay_cat else "")[:6]
    except Exception:
        lugares = []

    if activo:
        d = claude_mana.consultar_conocimiento(texto, historial, sitio, guias, lugares, ip)
        if d:
            if d["estado"] == "fuera_de_zona":
                r = respuesta_sin_info("", fuera_de_zona=True); r["_ya_consultado"] = True
                return r
            if d["estado"] == "sin_info" or not d["texto"]:
                if not sitio or not (mejor >= UMBRAL_SITIO or cubre):
                    r = respuesta_sin_info(canton); r["_ya_consultado"] = True
                    return r
            else:
                cuerpo = d["texto"]
                if d["origen"] == "general":
                    cuerpo += "\n\n_Esto es información general sobre Manabí; no está en la base de datos verificada de Manabía._"
                if d["lugares"]:
                    elegidos = [lugares[i] for i in d["lugares"]]
                    respuesta, ctx, mostrados = armar_respuesta(
                        elegidos, canton, categoria if hay_cat else "", offset=0, consulta="",
                        intro_custom=cuerpo + "\n\nTe dejo lugares de la base que puedes visitar:\n\n",
                        pie_custom="\n\n¿Te ayudo con algo más?")
                    ctx["mostrados"], ctx["total"] = 0, len(elegidos)
                    return {"respuesta": respuesta, "contexto": ctx, "lugares": mostrados}
                return {"respuesta": cuerpo, "contexto": {"ultimo_canton_mencionado": normalizar(canton)} if canton else {}}
    # Sin Claude (o sin respuesta): texto de la página tal cual
    if sitio and (mejor >= UMBRAL_SITIO or (info and cubre)) and conocimiento.cobertura_sitio(texto, sitio[0]) >= 0.5:
        c = sitio[0]
        if c["tipo"] == "faq":
            cuerpo = f"**{c['pregunta']}**\n{c['texto']}"
        else:
            cuerpo = (f"**{c['titulo']}**\n" if c["titulo"] else "") + conocimiento.bloque_relevante(texto, c)
        cierre = "¿Quieres que te recomiende lugares para vivir esto? 🌊" if c["tipo"] == "cultura" else "¿Te ayudo con algo más? 🌊"
        return {"respuesta": cuerpo + "\n\n" + cierre, "contexto": {}}
    return None


# ───────────────────────── Respuestas organizadas por tipo (subcategoría) ─────────────────────────
_CONECTORES = {"de", "del", "y", "e", "en", "para", "con"}

def _plural_tipo(nombre: str) -> str:
    """'Hotel' -> 'Hoteles', 'Casa de Huéspedes' -> 'Casas de Huéspedes', 'Hostería' -> 'Hosterías'."""
    palabras = (nombre or "").replace(",", " ,").split()
    out, antes_de_conector = [], True
    for w in palabras:
        if w.lower() in _CONECTORES or w == ",":
            antes_de_conector = False
        if antes_de_conector and w.lower() not in _CONECTORES and not w.lower().endswith("s"):
            w = w + ("es" if w[-1].lower() in "lrnzdj" else "s")
        out.append(w)
    return " ".join(out).replace(" ,", ",")

def _por_tipo(resultados: list) -> list:
    """[(Subcategoría, [lugares])] de mayor a menor cantidad, sin perder el orden interno."""
    grupos = {}
    for l in resultados:
        grupos.setdefault((l.get("Subcategoría") or "Otros").strip() or "Otros", []).append(l)
    orden = ["hotel", "hosteria", "hostal", "casa de huespedes", "lodge", "hacienda turistica", "resort", "refugio", "campamento turistico",
             "restaurante", "cafeteria", "bar"]
    def clave(kv):
        n = normalizar(kv[0])
        return (orden.index(n) if n in orden else 50, -len(kv[1]))
    return sorted(grupos.items(), key=clave)

def _linea_compacta(lugar: dict, indice: int) -> str:
    nombre = escapar_markdown(lugar.get("Nombre", ""))
    ubic = escapar_markdown(lugar.get("Parroquia", "") or lugar.get("Cantón", ""))
    tel = lugar.get("Teléfono", "") or lugar.get("WhatsApp", "")
    linea = f"• <span class='chat-lugar-link' data-idx='{indice}' style='cursor:pointer;text-decoration:underline;text-decoration-style:dotted;'>{nombre}</span>"
    if ubic:
        linea += f" — {ubic}"
    if tel:
        linea += f" · 📞 {escapar_markdown(tel)}"
    return linea

_NOMBRES_ZONA = {"sucre": "Bahía de Caráquez / Sucre", "san vicente": "San Vicente / Canoa", "bahia": "Bahía de Caráquez",
                 "bahia de caraquez": "Bahía de Caráquez", "canoa": "Canoa", "charapoto": "Charapotó", "cojimies": "Cojimíes",
                 "leonidas": "Leónidas Plaza", "pedernales": "Pedernales", "jama": "Jama", "chone": "Chone"}

def _zona(canton: str) -> str:
    return _NOMBRES_ZONA.get((canton or "").lower(), (canton or "").title())

MAX_TIPOS_AMPLIA = 4      # tipos mostrados en una búsqueda amplia
MAX_POR_TIPO = 3          # lugares por tipo en una búsqueda amplia

def _organizar_por_tipo(request, resultado: dict, ip: str, historial: list):
    """Reglas de Mana para búsquedas de varios lugares:
    - Pregunta AMPLIA ("dónde hospedarme", "dónde comer"): se muestran todos los tipos que hay
      (hoteles, hosterías...) cada uno con sus lugares.
    - Pregunta ESPECÍFICA ("un hotel", "un bar"): solo ese tipo, y al final se ofrecen los otros.
    El orden, los conteos y los datos salen de la base; Claude solo aporta frases cortas."""
    resultados = resultado.get("_resultados")
    if not resultados:
        return None
    canton_u, categoria_u, consulta_u = resultado.get("_filtros", ("", "", ""))
    if not categoria_u or categoria_u == "GENERAL":
        return None
    es_especifica = categoria_u in SUBCATEGORIAS_ESPECIFICAS.values()
    tipos = _por_tipo(resultados)

    if es_especifica:
        categoria_padre = resultados[0].get("Categoría", "")
        hermanos = buscar_por_grupo_categorias([categoria_padre], canton_u) if categoria_padre else []
        propio = normalizar(categoria_u)
        otros = [(t, ls) for t, ls in _por_tipo(hermanos) if normalizar(t) != propio]
        if not otros and len(resultados) <= 5:
            return None   # no hay nada que ofrecer: respuesta normal
        modo = "especifico"
        grupos_ia = [{"clave": "G1", "tipo": _plural_tipo(categoria_u), "n": len(resultados), "ejemplos": resultados[:3]}] + \
                    [{"clave": f"G{i+2}", "tipo": _plural_tipo(t), "n": len(ls), "ejemplos": ls[:2]} for i, (t, ls) in enumerate(otros[:4])]
    else:
        if len(tipos) < 2:
            return None   # un solo tipo: respuesta normal
        modo = "amplio"
        otros = []
        grupos_ia = [{"clave": f"G{i+1}", "tipo": _plural_tipo(t), "n": len(ls), "ejemplos": ls[:3]} for i, (t, ls) in enumerate(tipos[:MAX_TIPOS_AMPLIA])]

    zona = _zona(canton_u)
    ia = claude_mana.consultar_agrupado(request.texto.strip(), historial, grupos_ia, modo, zona, ip) if claude_mana.claude_activo() else None
    if ia and ia["estado"] == "fuera_de_zona" and not canton_u:
        return respuesta_sin_info("", fuera_de_zona=True)
    ia = ia if (ia and ia["estado"] == "ok") else {"intro": "", "grupos": {}, "cierre": ""}

    # ── Pregunta específica: tarjetas completas del tipo pedido + oferta de los demás tipos
    if es_especifica:
        lista_otros = ", ".join(f"**{_plural_tipo(t)}** ({len(ls)})" for t, ls in otros[:5])
        intro = (ia["intro"] + "\n\n") if ia["intro"] else None
        cierre = ia["cierre"] or "Si quieres ver otras opciones, dime cuál te interesa."
        if otros:
            pie_extra = f"\n\nTambién tengo: {lista_otros}. {cierre}"
        else:
            pie_extra = "\n\n" + cierre
        respuesta, ctx, mostrados = armar_respuesta(resultados, canton_u, categoria_u, offset=0, consulta=consulta_u, intro_custom=intro)
        hay_mas = len(resultados) > 5
        if hay_mas:
            respuesta = respuesta.rsplit("\n\n_...y", 1)[0] + f"\n\n_...y {len(resultados)-5} más de este tipo; di «más» para verlos._" + pie_extra
        else:
            respuesta = respuesta.rsplit("\n\n¿Te ayudo con algo más?", 1)[0] + pie_extra
        return {"respuesta": respuesta, "contexto": ctx, "lugares": mostrados}

    # ── Pregunta amplia: todos los tipos, cada uno con sus lugares
    total = len(resultados)
    nombre_cat = categoria_u.split(",")[0].strip().lower()
    intro = ia["intro"] or (f"En {zona} encontré {total} opciones de {nombre_cat}:" if zona else f"Encontré {total} opciones de {nombre_cat} en el Norte de Manabí:")
    bloques, mostrados, idx = [], [], 0
    for i, (tipo, lugares) in enumerate(tipos[:MAX_TIPOS_AMPLIA]):
        frase = ia["grupos"].get(f"G{i+1}", "")
        cab = f"**{_plural_tipo(tipo)}** ({len(lugares)})" + (f" — {frase}" if frase else "")
        lineas = []
        for l in lugares[:MAX_POR_TIPO]:
            lineas.append(_linea_compacta(l, idx)); mostrados.append(l); idx += 1
        if len(lugares) > MAX_POR_TIPO:
            lineas.append(f"_...y {len(lugares) - MAX_POR_TIPO} más; pídeme «{_plural_tipo(tipo).lower()} en {zona or 'la zona'}»_")
        bloques.append(cab + "\n" + "\n".join(lineas))
    restantes = tipos[MAX_TIPOS_AMPLIA:]
    cierre = ia["cierre"] or "Dime qué tipo te interesa y te doy más detalles."
    if restantes:
        cierre = f"También hay: {', '.join(f'{_plural_tipo(t).lower()} ({len(ls)})' for t, ls in restantes)}. " + cierre
    respuesta = intro + "\n\n" + "\n\n".join(bloques) + "\n\n" + cierre
    ctx = {"canton": canton_u, "categoria": categoria_u, "consulta": consulta_u, "mostrados": total, "total": total}
    return {"respuesta": respuesta, "contexto": ctx, "lugares": mostrados}


def _refinar_con_claude(request: PreguntaRequest, resultado: dict, ip: str, historial: list) -> dict:
    """Si hay Claude, elige y ordena los lugares REALES encontrados en la base según lo que
    pidió la persona y redacta una introducción corta. Los datos de cada lugar
    (teléfono, horario, enlaces) siguen saliendo de la base, sin pasar por Claude."""
    resultados = resultado.get("_resultados")
    if not resultados or not claude_mana.claude_activo():
        return resultado
    canton_u, categoria_u, consulta_u = resultado.get("_filtros", ("", "", ""))
    d = claude_mana.consultar(request.texto.strip(), historial, resultados[:12], [], ip)
    if not d:
        return resultado
    if d["estado"] == "fuera_de_zona" and not (canton_u or categoria_u):
        return respuesta_sin_info("", fuera_de_zona=True)   # solo si el acierto fue por texto libre
    if d["estado"] != "ok" or not d["lugares"]:
        return resultado          # la búsqueda en la base ya es verificada: se deja tal cual
    elegidos = [resultados[i] for i in d["lugares"]]
    intro = (d["texto"] + "\n\n") if d["texto"] else ""
    respuesta, ctx, mostrados = armar_respuesta(
        elegidos, canton_u, categoria_u, offset=0, consulta=consulta_u,
        intro_custom=intro,
        pie_custom="\n\n_¿Quieres que te muestre otras opciones?_" if len(resultados) > len(elegidos) else "\n\n¿Te ayudo con algo más?",
    )
    # "sí"/"más" mostrará la lista completa desde el inicio de la búsqueda original
    ctx["mostrados"], ctx["total"] = 0, len(resultados)
    return {"respuesta": respuesta, "contexto": ctx, "lugares": mostrados}

def _chat_mana_interno(request: PreguntaRequest):
    texto = request.texto.strip()
    contexto_previo = request.contexto or {}

    if not texto:
        return {"respuesta": "¡Hola! Soy Mana 🌊 ¿En qué puedo ayudarte hoy?", "contexto": {}}

    texto = corregir_typos(texto)
    texto_norm = normalizar(texto)

    # 1. Verificar respuestas fijas PRIMERO (saludo, ballenas, clima, rutas, etc.)
    #    Esto tiene prioridad sobre la memoria de continuación, para que una pregunta
    #    real como "quiero ver ballenas" nunca sea interceptada por error.
    respuesta_fija, clave_fija = verificar_saludo(texto_norm)
    if respuesta_fija:
        # Varias respuestas fijas terminan haciendo una pregunta de seguimiento
        # ("¿Busco agencias de turismo en Bahía?", "¿Necesitas info de transporte?").
        # Se guarda a qué categoría apunta esa pregunta, para que si el usuario
        # responde "sí" (o nombra un cantón), Mana sepa qué buscar de verdad.
        seguimiento = CATEGORIA_SEGUIMIENTO_POR_CLAVE.get(clave_fija)
        contexto_salida = {
            "categoria_seguimiento": seguimiento["categoria"],
            "canton_mencionado": seguimiento["canton"],
        } if seguimiento else {}
        if clave_fija == "los_5_cantones":
            contexto_salida["ultimo_canton_mencionado"] = "chone"  # el último de la lista
        return {"respuesta": respuesta_fija, "contexto": contexto_salida}

    # 1.5. El mensaje confirma la pregunta de seguimiento de una respuesta fija
    # anterior (ej. dijo "sí" después de que Mana preguntó por agencias de turismo,
    # o "sí, de Canoa" después de la pregunta sobre transporte) -> se busca
    # directamente en la categoría implícita, en vez de perderse.
    categoria_seguimiento_previa = contexto_previo.get("categoria_seguimiento", "")
    if categoria_seguimiento_previa:
        palabras_msg = set(texto_norm.split())
        tiene_confirmacion = bool(palabras_msg & PALABRAS_CONTINUACION)
        categoria_nueva, canton_nuevo = interpretar_consulta(texto)
        if tiene_confirmacion and not categoria_nueva:
            canton_final = canton_nuevo or contexto_previo.get("canton_mencionado", "")
            resultados_seg = buscar_por_grupo_categorias(expandir_grupo_de_categoria(categoria_seguimiento_previa), canton_final)
            if resultados_seg:
                respuesta_seg, nuevo_contexto_seg, lugares_seg = armar_respuesta(resultados_seg, canton_final, categoria_seguimiento_previa, offset=0, consulta="")
                return {"respuesta": respuesta_seg, "contexto": nuevo_contexto_seg, "lugares": lugares_seg}
            else:
                lugar_txt = f" en {canton_final.title()}" if canton_final else ""
                return {
                    "respuesta": f"No encontré opciones para eso{lugar_txt} por ahora. ¿Te ayudo con algo más? 🌊",
                    "contexto": {}
                }

    # 2. Memoria de 1 mensaje: el usuario responde algo corto tipo "sí" / "dale" / "más"
    if es_continuacion(texto_norm):
        total_previo = contexto_previo.get("total", 0)
        mostrados_previo = contexto_previo.get("mostrados", 0)

        if total_previo > mostrados_previo:
            # Había más resultados pendientes de la búsqueda anterior -> mostrar el siguiente tramo
            canton = contexto_previo.get("canton", "")
            categoria = contexto_previo.get("categoria", "")
            consulta = contexto_previo.get("consulta", "")
            if contexto_previo.get("atributo"):
                attr = next((a for a in ATRIBUTOS if a["col"] == contexto_previo["atributo"]), None)
                resultados = [l for l in _pool_busqueda(categoria, canton) if attr and _cumple_atributo(l, attr)]
            else:
                resultados = buscar_lugares(consulta=consulta, canton=canton, categoria=categoria)
            respuesta, nuevo_contexto, lugares_mostrados = armar_respuesta(resultados, canton, categoria, offset=mostrados_previo, consulta=consulta)
            if contexto_previo.get("atributo"):
                nuevo_contexto["atributo"] = contexto_previo["atributo"]
            return {"respuesta": respuesta, "contexto": nuevo_contexto, "lugares": lugares_mostrados}
        else:
            # No hay contexto pendiente claro -> pedir que aclare, en vez de perderse
            return {
                "respuesta": "¡Cuéntame! ¿Qué necesitas: hospedaje, restaurantes, playas, eventos o algo más? 🌊",
                "contexto": {}
            }

    # 2.35. Búsqueda inversa: "¿de qué cantón es Charapotó?" — se revisa antes
    # de la pregunta de parroquias (que va en sentido contrario: cantón -> lista
    # de parroquias), porque aquí es al revés: parroquia -> su cantón.
    frases_pregunta_inversa = ["canton es", "canton pertenece", "que canton", "pertenece la parroquia", "pertenece al canton"]
    if any(f in texto_norm for f in frases_pregunta_inversa):
        _, valor_detectado = interpretar_consulta(texto)
        if valor_detectado and valor_detectado in PARROQUIA_A_CANTON:
            canton_real = PARROQUIA_A_CANTON[valor_detectado]
            return {
                "respuesta": f"{valor_detectado.title()} pertenece al cantón **{canton_real}**. 📍",
                "contexto": {"ultimo_canton_mencionado": normalizar(canton_real)}
            }

    # 2.4. Consulta sobre parroquias de un cantón — se resuelve con datos reales
    # de la hoja Cantones, en vez de caer en una búsqueda libre que no tiene
    # sentido para este tipo de pregunta. Si el mensaje no nombra el cantón
    # (ej. "y cuáles son SUS parroquias"), se usa el último cantón del que se
    # habló, guardado en el contexto de la conversación.
    if "parroquia" in texto_norm or "parroquias" in texto_norm:
        _, canton_parroquia = interpretar_consulta(texto)
        if not canton_parroquia:
            canton_parroquia = contexto_previo.get("ultimo_canton_mencionado", "")
        if canton_parroquia and canton_parroquia in PARROQUIAS_POR_CANTON:
            return {
                "respuesta": PARROQUIAS_POR_CANTON[canton_parroquia],
                "contexto": {"ultimo_canton_mencionado": canton_parroquia}
            }

    # 2.5. Consulta sobre eventos (con o sin mes específico) — se resuelve aparte,
    # con prioridad sobre la búsqueda de negocios, porque "eventos en septiembre"
    # no es una búsqueda de un lugar.
    es_evento, mes_detectado = detectar_consulta_evento(texto_norm)
    if es_evento:
        _, canton_evento = interpretar_consulta(texto)
        eventos_encontrados = buscar_eventos(canton=canton_evento)
        respuesta_ev, lista_eventos = armar_respuesta_eventos(eventos_encontrados, mes_detectado)
        return {"respuesta": respuesta_ev, "contexto": {}, "eventos": lista_eventos}

    # 3. Interpretar categoría y cantón
    categoria, canton = interpretar_consulta(texto)

    resultados = []
    # Filtros que realmente produjeron 'resultados' — se guardan en el contexto
    # tal cual se usaron, para que "sí"/"más" reproduzca la MISMA búsqueda
    # exacta en vez de combinar cantón+categoría+texto a la fuerza.
    canton_usado, categoria_usado, consulta_usada = "", "", ""

    # 2.7. Caso especial: "surf". Casi no hay lugares etiquetados con la
    # subcategoría "Surf" en la base (2 nada más), así que preguntar por surf
    # se combina con las playas reales (que sí están bien pobladas) para dar
    # una respuesta útil en vez de casi vacía.
    if "surf" in texto_norm:
        resultados_surf = buscar_lugares(consulta="surf")
        resultados_playas = buscar_lugares(consulta="playas")
        vistos = {r["Nombre"] for r in resultados_surf}
        resultados = resultados_surf + [r for r in resultados_playas if r["Nombre"] not in vistos]
        if resultados:
            consulta_usada = "surf"
            respuesta, nuevo_contexto, lugares_mostrados = armar_respuesta(resultados, "", "", offset=0, consulta=consulta_usada)
            return {"respuesta": respuesta, "contexto": nuevo_contexto, "lugares": lugares_mostrados, "_resultados": resultados, "_filtros": ("", "", consulta_usada)}

    # 3. Búsqueda por nombre específico — limpia palabras vacías.
    # Normalmente se intenta primero, aunque se haya detectado una categoría o
    # cantón, porque una palabra como "iglesia" puede ser tanto el nombre de un
    # lugar específico como una palabra clave de categoría.
    #
    # EXCEPCIÓN importante: si después de quitar palabras vacías quedan 1 o 2
    # palabras Y son justamente las que activaron la categoría/subcategoría y
    # el cantón (ej. "comida", "hotel jama"), se salta la búsqueda de nombre
    # específico y se va directo a la categoría completa. La razón: con pocas
    # palabras genéricas, la búsqueda de nombre libre a veces encuentra 1 o 2
    # coincidencias sueltas (lugares que por casualidad tienen esas palabras
    # juntas en su nombre), dejando fuera todos los que no las tienen escritas
    # tal cual — ej. "hotel jama" solo encontraba los que decían "Hotel" en el
    # nombre, sin contar lodges, hosterías, etc. del mismo cantón.
    palabras_busqueda = [p for p in texto.split() if normalizar(p) not in PALABRAS_IGNORAR]
    texto_limpio_busqueda = " ".join(palabras_busqueda)

    es_solo_la_palabra_de_categoria = (
        categoria and categoria != "GENERAL"
        and (len(palabras_busqueda) == 1 or (len(palabras_busqueda) == 2 and canton))
    )

    if len(palabras_busqueda) >= 1 and not es_solo_la_palabra_de_categoria:
        # Si la persona nombró un lugar (cantón o parroquia), la búsqueda por texto se queda DENTRO de esa zona
        resultados = buscar_lugares(consulta=texto_limpio_busqueda, canton=canton) if canton else buscar_lugares(consulta=texto_limpio_busqueda)
        if resultados:
            consulta_usada = texto_limpio_busqueda
            if canton:
                canton_usado = canton

    # 4. Si hay categoría Y cantón
    if not resultados and categoria and categoria != "GENERAL" and canton:
        resultados = buscar_por_grupo_categorias(expandir_grupo_de_categoria(categoria), canton)
        if resultados:
            categoria_usado, canton_usado = categoria, canton

    # 5. Si hay solo categoría
    if not resultados and categoria and categoria != "GENERAL" and not canton:
        resultados = buscar_por_grupo_categorias(expandir_grupo_de_categoria(categoria))
        if resultados:
            categoria_usado = categoria

    # 6. Si hay cantón con categoría GENERAL → buscar todo en ese cantón
    if not resultados and canton:
        resultados = buscar_lugares(canton=canton, consulta=texto_limpio_busqueda)
        if resultados:
            canton_usado, consulta_usada = canton, texto_limpio_busqueda
        if not resultados:
            resultados = buscar_lugares(canton=canton)
            if resultados:
                canton_usado = canton
                if categoria and categoria != "GENERAL":
                    # Pidió un tipo de lugar que NO hay en esa zona: se dice con claridad y se muestra lo que sí hay ahí
                    zona = _NOMBRES_ZONA.get(canton, canton.title())
                    respuesta, nuevo_contexto, lugares_mostrados = armar_respuesta(
                        resultados, canton_usado, "", offset=0, consulta="",
                        intro_custom=f"No tengo lugares de tipo «{categoria.lower()}» registrados en {zona}. Esto es lo que sí tengo ahí ({len(resultados)}):\n\n")
                    return {"respuesta": respuesta, "contexto": nuevo_contexto, "lugares": lugares_mostrados}

    # 7. Búsqueda libre general (solo si no se nombró una zona: con zona, nunca se sale de ella)
    if not resultados and not canton:
        resultados = buscar_lugares(consulta=texto_limpio_busqueda)
        if resultados:
            consulta_usada = texto_limpio_busqueda

    # 8. Sin resultados → siempre se explica el alcance de la información, y si
    # hay eventos próximos se agregan como sugerencia dentro del mismo mensaje
    # (antes eran 2 caminos separados que se excluían entre sí).
    if not resultados:
        return respuesta_sin_info(canton)

    respuesta, nuevo_contexto, lugares_mostrados = armar_respuesta(resultados, canton_usado, categoria_usado, offset=0, consulta=consulta_usada)
    return {"respuesta": respuesta, "contexto": nuevo_contexto, "lugares": lugares_mostrados, "_resultados": resultados, "_filtros": (canton_usado, categoria_usado, consulta_usada)}


def armar_respuesta(resultados: list, canton: str, categoria: str, offset: int = 0, consulta: str = "", intro_custom=None, pie_custom=None) -> tuple:
    total = len(resultados)
    tramo = resultados[offset:offset + 5]

    # Defensivo: si esto es una continuación ("sí", "más") y no queda nada que mostrar
    # (por ejemplo porque la búsqueda en vivo trajo menos resultados que la vez anterior),
    # se cierra la conversación con honestidad en vez de mostrar una burbuja vacía.
    if offset > 0 and not tramo:
        contexto_cerrado = {"canton": canton, "categoria": categoria, "consulta": consulta, "mostrados": offset, "total": offset}
        return "Eso era todo lo que tenía para esta búsqueda. ¿Te ayudo con algo más? 🌊", contexto_cerrado

    NOMBRES_CANTON = {
        "sucre": "Bahía de Caráquez / Sucre",
        "san vicente": "San Vicente / Canoa",
        "pedernales": "Pedernales",
        "jama": "Jama",
        "chone": "Chone",
        "bahia": "Bahía de Caráquez",
        "bahia de caraquez": "Bahía de Caráquez",
        "canoa": "Canoa",
        "charapoto": "Charapotó",
        "san isidro": "San Isidro",
        "cojimies": "Cojimíes",
        "leonidas": "Leónidas Plaza",
    }

    if offset == 0:
        if canton:
            nombre_lugar = NOMBRES_CANTON.get(canton.lower(), canton.title())
            intro = f"Encontré {total} opción(es) en {nombre_lugar}:\n\n"
        elif categoria and categoria != "GENERAL":
            nombre_cat = categoria.split(",")[0].strip()
            intro = f"Encontré {total} opción(es) de {nombre_cat} en el Norte de Manabí:\n\n"
        else:
            intro = f"Encontré {total} resultado(s):\n\n"
    else:
        intro = "Aquí tienes más opciones:\n\n"

    if intro_custom is not None:
        intro = intro_custom
    items = []
    lugares_mostrados = []
    for indice, lugar in enumerate(tramo):
        nombre = escapar_markdown(lugar.get("Nombre", ""))
        if not nombre:
            continue
        desc = escapar_markdown(lugar.get("Descripción", ""))
        canton_lugar = escapar_markdown(lugar.get("Cantón", ""))
        parroquia = escapar_markdown(lugar.get("Parroquia", ""))
        subcategoria = escapar_markdown(lugar.get("Subcategoría", ""))
        telefono = lugar.get("Teléfono", "")
        whatsapp = lugar.get("WhatsApp", "") or telefono
        horario = escapar_markdown(lugar.get("Horario", ""))
        precio = escapar_markdown(lugar.get("Precio", ""))

        linea = f"<span class='chat-lugar-link' data-idx='{indice}' style='cursor:pointer;text-decoration:underline;text-decoration-style:dotted;'>📍 {nombre}</span>"
        ubicacion = ", ".join(filter(None, [parroquia, canton_lugar]))
        if ubicacion:
            linea += f" — {ubicacion}"
        if subcategoria:
            linea += f"\n   🏷️ {subcategoria}"
        if desc:
            linea += f"\n   {desc[:120]}{'...' if len(desc) > 120 else ''}"
        if horario:
            linea += f"\n   🕐 {horario}"
        if precio:
            linea += f"\n   💰 {precio}"
        if telefono:
            linea += f"\n   📞 {telefono}"
        wa_link = construir_whatsapp_link(whatsapp)
        if wa_link:
            linea += f"\n   <a href='{wa_link}' target='_blank' rel='noopener' style='color:#25D366;font-weight:600;text-decoration:none;'>💬 Escribir por WhatsApp</a>"
        maps_link = construir_maps_link(lugar.get("Lat"), lugar.get("Lng"), nombre, parroquia, canton_lugar, lugar.get("Dirección", ""), lugar.get("CodigoPlus", ""))
        if maps_link:
            linea += f"\n   <a href='{maps_link}' target='_blank' rel='noopener' style='color:#1E3A6E;font-weight:600;text-decoration:none;'>📍 Cómo llegar</a>"
        items.append(linea)
        lugares_mostrados.append(lugar)

    cuerpo = "\n\n".join(items)
    mostrados = offset + len(tramo)

    if total > mostrados:
        pie = f"\n\n_...y {total - mostrados} más. ¿Quieres que te muestre más opciones?_"
    else:
        pie = "\n\n¿Te ayudo con algo más?"

    if pie_custom is not None:
        pie = pie_custom

    nuevo_contexto = {
        "canton": canton,
        "categoria": categoria,
        "consulta": consulta,
        "mostrados": mostrados,
        "total": total,
    }

    return intro + cuerpo + pie, nuevo_contexto, lugares_mostrados

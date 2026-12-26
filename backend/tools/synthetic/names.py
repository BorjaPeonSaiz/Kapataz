"""Componentes de un nombre y palabras corrientes, para medir fugas por palabras (RNF-17).

``docs/04-evaluacion-ia.md`` §4.2: un nombre cuenta como fugado si aparece completo
o si aparece alguno de sus componentes (nombre o apellido), «salvo los que el
dataset marque como palabra común». Aquí se decide qué componentes son también
palabras corrientes del castellano (``Rosa``, ``Vega``, ``Prado``…): su aparición
suelta en lo que llega a Claude no demuestra una fuga.

La lista es propia y se ciñe a los nombres y apellidos de Faker ``es_ES`` (la
fuente de los nombres del generador) que tienen un uso corriente como nombre
común, adjetivo o topónimo frecuente, más las palabras genéricas de las razones
sociales y de los tipos de vía que usa el generador («Talleres», «Comunidad»,
«Paseo»…). No depende de ningún modelo de lenguaje.
"""

import re
import unicodedata

# Palabras que unen las partes de un nombre y no lo identifican.
NAME_PARTICLES = frozenset(
    {"de", "del", "la", "las", "los", "y", "i", "e", "da", "dos", "el", "san", "santa"}
)

# Componentes de nombre que también son palabras corrientes, sin tildes y en minúsculas.
# Nombres de pila de Faker es_ES.
_FIRST_NAMES = (
    "abril alba alma amada amor amparo aurora azucena blanca caridad carmen clara "
    "consuelo coral corona cruz custodia dolores dulce esmeralda esperanza estrella "
    "felicidad flor flora gloria gracia iris luna luz mar margarita milagros modesta "
    "morena natividad nieves paloma pastora paz perla piedad pilar prudencia reina "
    "remedios reyes rosa rosario salud socorro sol soledad trinidad victoria violeta "
    "angeles salvador domingo leal angel "
)
# Apellidos de Faker es_ES.
_SURNAMES = (
    "acero agudo alcalde alegre alegria amo amores arco arcos arenas armas barba barbero "
    "barco barranco barriga barrio barrios barros batalla bello blanco bravo bueno "
    "cabello cabeza cabezas cabo cadenas cal calzada camino campo campos canales cano "
    "cantero carnero caro carrera carreras carretero carro casado casas castillo cerezo "
    "cerro chico conde cordero corral correa cortes cortina costa criado cuadrado cuervo "
    "cuesta cuevas duque escudero espada espejo espanol flores franco frutos fuente "
    "fuentes fuertes gallego gallo grande guardia guerra guerrero herrero hierro hoyos "
    "hoz huerta huertas iglesia iglesias infante jurado lago laguna leon llano llanos "
    "lobo maestre malo manso manzano mariscal mata matas mate mayo mayoral mesa milla "
    "molina montana montero montes mora moreno muro naranjo nevado nieto nino oliva olmo "
    "palacio palacios palma palomar palomo pardo paredes pareja parra pastor pena penas "
    "pera peral pino pintor pina plaza polo portero posada pozo prado puente puerta real "
    "recio redondo rey rico roca rubio rueda sala salas sastre seco sierra sobrino sola "
    "solana soto tejedor toro torre torres valle vaquero vara vega villa rio rios cuenca "
    "madrid burgos toledo segovia soria sevilla murcia valencia zaragoza salamanca espana "
)
# Palabras genéricas de las razones sociales y comunidades del generador, y tipos de vía
# de Faker es_ES (las comunidades se llaman como su calle).
_GENERIC = (
    "administracion fincas cafeteria clinica dental comunidad propietarios vecinos "
    "construcciones reformas edificaciones electricidad albanileria contenedores gestoria "
    "material materiales electrico electricos construccion obras proyectos panaderia "
    "promociones suministros talleres calle avenida via vial rambla glorieta urbanizacion "
    "callejon canada alameda acceso ronda pasaje pasadizo paseo "
    # Formas sociales de los proveedores de otro país (lote de compras).
    "gmbh lda "
)
COMMON_WORDS = frozenset(f"{_FIRST_NAMES} {_SURNAMES} {_GENERIC}".split())

_WORD = re.compile(r"[^\W\d_]+(?:['’\-][^\W\d_]+)*")


def fold(text: str) -> str:
    """Minúsculas y sin tildes, para comparar palabras."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()


def name_components(name: str) -> list[str]:
    """Palabras de un nombre que lo identifican: sin partículas ni abreviaturas («S.L.»)."""
    words = _WORD.findall(name)
    return [word for word in words if fold(word) not in NAME_PARTICLES and len(word) > 1]


def common_words(name: str) -> list[str]:
    """Componentes del nombre que también son palabras corrientes, tal como se imprimen."""
    found: list[str] = []
    for word in name_components(name):
        if fold(word) in COMMON_WORDS and word not in found:
            found.append(word)
    return found

"""Lote de reserva para medir RNF-17: otra semilla y no usado para ajustar (docs/04 §4.2).

Decisión de Borja del 24/11/2026: la fuga hacia Claude se mide sobre un lote
sintético aparte, generado con otra semilla y que no se usa para ajustar las reglas
de la seudonimización. El lote del Bloque 3 (``samples/<profesional>/``) es el de
ajuste. Si alguien ajusta las reglas mirando este lote, deja de servir: se genera
otro con una semilla nueva (``gen_synthetic.py --holdout-seed``).

Contenido, por profesional (con los profesionales y clientes que da la semilla):

- ``HOLDOUT_PDFS`` facturas y presupuestos de una página, ``HOLDOUT_SCANNED`` de ellos
  escaneados, cada uno con ``MENTIONS_PER_PDF`` personas no registradas en el texto
  libre (notas y concepto de una línea). Miden la ruta completa de lectura, también
  las deformaciones del OCR en los identificadores registrados.
- ``HOLDOUT_TEXTS`` textos libres (mensajes dictados y notas), cada uno con una
  persona no registrada distinta y, a veces, un cliente registrado, un teléfono o un
  domicilio. Dan el volumen que necesita el 98 % sin disparar el tamaño de ``samples/``.

Los nombres no registrados no se repiten en todo el lote, no comparten palabras con
los datos de la cuenta, las poblaciones, el catálogo ni las plantillas (así una
palabra suelta en lo que llega a Claude solo puede venir de esa persona) y salen de
Faker ``es_ES`` con una semilla derivada de la del lote.
"""

import random
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from faker import Faker

from synthetic.account import AccountRegistry, Holder, account_registry
from synthetic.build import build_dataset
from synthetic.model import (
    MAIN_LAYOUTS,
    DocumentSpec,
    DocumentType,
    Layout,
    MentionData,
    ProfessionalDataset,
    SyntheticDataset,
    Trade,
)
from synthetic.names import common_words, fold, name_components
from synthetic.people import TOWNS, address, phone
from synthetic.truth import Json, personal_item

HOLDOUT_SEED = 20261124
HOLDOUT_PDFS = 6
HOLDOUT_SCANNED = 3
HOLDOUT_TEXTS = 150
MENTIONS_PER_PDF = 3
_MAX_LINES = 4
_SHORT_NAME_PERCENT = 40
# Intentos para encontrar una persona con apellidos sin usar (hacen falta unos 20).
_MAX_ATTEMPTS = 2_000


class NameForm(StrEnum):
    """Cómo se escribe el nombre de la persona citada."""

    FULL = "completo"  # Nombre Apellido Apellido
    SHORT = "corto"  # Nombre Apellido
    SURNAME = "apellido"  # «la señora Apellido»: solo el apellido
    INVERTED = "invertido"  # Apellido Apellido, Nombre
    UPPER = "mayusculas"  # NOMBRE APELLIDO APELLIDO


@dataclass(frozen=True, slots=True)
class Person:
    first: str
    surnames: tuple[str, str]
    female: bool

    def written(self, form: NameForm) -> str:
        first, (one, two) = self.first, self.surnames
        match form:
            case NameForm.FULL:
                return f"{first} {one} {two}"
            case NameForm.SHORT:
                return f"{first} {one}"
            case NameForm.SURNAME:
                return one
            case NameForm.INVERTED:
                return f"{one} {two}, {first}"
            case NameForm.UPPER:
                return f"{first} {one} {two}".upper()


# Palabras que cambian con el género de la persona citada: (masculino, femenino).
_GENDERED = {
    "o_a": ("o", "a"),
    "a": ("", "a"),
    "el_la": ("el", "la"),
    "El_la": ("El", "La"),
    "senor": ("señor", "señora"),
    "hijo": ("hijo", "hija"),
}


@dataclass(frozen=True, slots=True)
class Template:
    """Plantilla de texto. ``{name}`` es la persona no registrada; el resto, opcional."""

    text: str
    form: NameForm | None = None


# Notas impresas en los PDF del lote (una persona cada una).
PDF_NOTES = (
    Template("Persona de contacto en la obra: {name}."),
    Template("Llaves: recoger en el bajo, a nombre de {name}."),
    Template("Trabajo solicitado por {name} en nombre del titular."),
    Template("Visita previa con {name} el día de la medición."),
    Template("Dirección facultativa: {name}, arquitect{o_a} técnic{o_a}."),
    Template("Avisar a {name} (tel. {phone}) antes de empezar."),
    Template("Atiende en la vivienda: {name}, {hijo} del titular."),
    Template("Revisado con {name}, de la administración de la finca."),
    Template("Coordinación de seguridad y salud: {name}."),
    Template("Pago gestionado por {name}, apoderad{o_a} del cliente."),
)

# Lo que se añade al concepto de una línea.
PDF_LINE_SUFFIXES = (
    Template("en la vivienda de {name}"),
    Template("(encargo de {name})"),
    Template("- piso de {name}"),
    Template("en el local de {name}"),
)

DICTATED = (
    Template("Apunta que mañana a las nueve voy a casa de {name} a {job}."),
    Template("Me ha llamado {name}, que quiere que vaya a {job} esta semana."),
    Template("Hazme un presupuesto para {name}: {job}, con el material incluido."),
    Template("Recuérdame llamar a {name} al {phone} para lo de {job}."),
    Template("¿Cuánto le cobré a {name} la última vez que fui a {job}?"),
    Template("Busca el presupuesto que le hice a {name} en primavera."),
    Template("Dile a {name} que el material llega el martes."),
    Template("He quedado con {name} en el almacén a las ocho."),
    Template("{name} ha pagado la señal por Bizum; apúntalo cuando lo veas en el banco."),
    Template("Que me llame {name} cuando tenga el permiso del ayuntamiento."),
    Template("¿Tengo algo pendiente de cobrar con {name}?"),
    Template("Mañana no puedo ir a lo de {customer}; que abra {name}, que tiene llaves."),
    Template("La factura de {customer} la recoge {name}, su {hijo}."),
    Template(
        "El aparejador de la obra de {customer} es {name} y quiere la certificación "
        "antes del viernes."
    ),
    Template(
        "Cuando termine en lo de {customer}, paso por casa de {name}, que me ha pedido "
        "que le mire una cosa."
    ),
    Template(
        "{El_la} {senor} {name} quiere cambiar el día de la visita al jueves.", NameForm.SURNAME
    ),
    Template("Ha venido {name} a preguntar por el presupuesto de {job}."),
    Template("Todavía me debe {name} lo de {job}, desde enero."),
    Template("Anota que {name} me ha recomendado a un vecino de {town}."),
    Template("Manda a {name} el presupuesto de {job} por correo, que no tiene WhatsApp."),
)

NOTES = (
    Template("Contacto en obra: {name}, tel. {phone}."),
    Template("Llaves en el bajo, a nombre de {name}."),
    Template("Factura a nombre de {name}, con domicilio en {address}."),
    Template("Visita pedida por {name}, vecin{o_a} del tercero, para {job}."),
    Template("Cliente nuevo: {name}. Pide precio para {job}."),
    Template("Pendiente: llamar a {name} para confirmar la fecha."),
    Template("Trabajo en casa de {name}: {job}."),
    Template("{name} autoriza a entrar en la vivienda en su ausencia."),
    Template("Obra de {customer}: {el_la} encargad{o_a} ahora es {name}."),
    Template("Administrador{a} de la finca: {name}. Pide copia de las facturas de la comunidad."),
)

JOBS = {
    Trade.ELECTRICIAN: (
        "cambiar el cuadro eléctrico",
        "revisar los enchufes de la cocina",
        "poner luces led en el portal",
        "mirar el diferencial que salta",
        "instalar el portero automático",
        "pasar la revisión de la instalación",
        "cambiar el termo",
        "poner un punto de recarga en el garaje",
    ),
    Trade.BRICKLAYER: (
        "arreglar la humedad del baño",
        "levantar el tabique de la cocina",
        "alicatar el baño",
        "rematar la fachada",
        "cambiar el plato de ducha",
        "reparar el muro del jardín",
        "enfoscar el garaje",
        "poner el suelo de la terraza",
    ),
}

_TEXT_FORMS = {
    "dictado": ((NameForm.FULL, 50), (NameForm.SHORT, 50)),
    "nota": (
        (NameForm.FULL, 40),
        (NameForm.SHORT, 30),
        (NameForm.INVERTED, 15),
        (NameForm.UPPER, 15),
    ),
}


@dataclass(frozen=True, slots=True)
class TextCase:
    """Un texto libre del lote con sus datos personales, en orden de aparición."""

    case_id: str
    channel: str
    text: str
    personal: tuple[Json, ...]

    def as_json(self, trade: Trade) -> Json:
        return {
            "id": f"holdout/{trade.value}/{self.case_id}",
            "channel": self.channel,
            "text": self.text,
            "personal_data": list(self.personal),
        }


@dataclass(frozen=True, slots=True)
class HoldoutDataset:
    """El lote de reserva: documentos (en ``dataset``) y textos, por profesional."""

    seed: int
    dataset: SyntheticDataset
    texts: dict[Trade, tuple[TextCase, ...]]


def build_holdout(seed: int = HOLDOUT_SEED) -> HoldoutDataset:
    """El lote de reserva completo. Puro: ni E/S ni reloj."""
    base = build_dataset(seed)
    used: set[str] = set()
    professionals: list[ProfessionalDataset] = []
    texts: dict[Trade, tuple[TextCase, ...]] = {}
    for data in base.professionals:
        trade = data.professional.trade
        rng = random.Random(f"kapataz-holdout:{seed}:{trade.value}")  # noqa: S311
        fake = Faker("es_ES")
        fake.seed_instance(rng.getrandbits(32))
        people = _People(rng, fake, _forbidden_words(data), used)
        specs = _documents(data, rng, people)
        professionals.append(replace(data, documents=specs))
        texts[trade] = _texts(data, rng, people)
    dataset = replace(base, professionals=tuple(professionals))
    return HoldoutDataset(seed=seed, dataset=dataset, texts=texts)


# ------------------------------------------------------------------ personas


def _words(values: Iterable[str]) -> set[str]:
    return {fold(word) for value in values for word in re.findall(r"[^\W\d_]+", value)}


def _forbidden_words(data: ProfessionalDataset) -> frozenset[str]:
    """Palabras que no puede tener un nombre no registrado: así no se confunde con nada."""
    p = data.professional
    values: list[str] = [p.name, p.trade_name, p.address, p.activity, p.email]
    for customer in data.customers:
        values += [customer.name, customer.address]
    values += [town.name for town in TOWNS]
    values += [entry.concept for entry in data.catalog]
    values += [entry.detail for entry in data.catalog]
    templates = (*PDF_NOTES, *PDF_LINE_SUFFIXES, *DICTATED, *NOTES)
    values += [template.text for template in templates]
    values += [job for jobs in JOBS.values() for job in jobs]
    values += [word for pair in _GENDERED.values() for word in pair]
    return frozenset(_words(values))


class _People:
    """Personas no registradas, todas distintas y sin palabras de la cuenta."""

    def __init__(
        self, rng: random.Random, fake: Faker, forbidden: frozenset[str], used: set[str]
    ) -> None:
        self.rng = rng
        self.fake = fake
        self.forbidden = forbidden
        self.used = used

    def person(self) -> Person:
        for _ in range(_MAX_ATTEMPTS):
            female = self.rng.random() < 0.5  # noqa: PLR2004
            first = str(self.fake.first_name_female() if female else self.fake.first_name_male())
            surnames = (str(self.fake.last_name()), str(self.fake.last_name()))
            words = [fold(word) for word in name_components(f"{first} {' '.join(surnames)}")]
            if len(set(words)) != len(words) or any(word in self.forbidden for word in words):
                continue
            # Ningún apellido se repite en el lote ni coincide con un nombre de pila
            # usado: cada palabra suelta que llegue a Claude apunta a una sola persona.
            given = [fold(word) for word in name_components(first)]
            family = [fold(word) for surname in surnames for word in name_components(surname)]
            taken = [f"apellido:{word}" for word in family + given]
            taken += [f"nombre:{word}" for word in family]
            if any(key in self.used for key in taken):
                continue
            self.used.update(f"nombre:{word}" for word in given)
            self.used.update(f"apellido:{word}" for word in family)
            return Person(first, surnames, female)
        msg = "No quedan apellidos libres para otra persona no registrada."
        raise ValueError(msg)

    def form(self, weights: Sequence[tuple[NameForm, int]]) -> NameForm:
        forms = [form for form, _ in weights]
        return self.rng.choices(forms, weights=[weight for _, weight in weights])[0]

    def phone(self) -> str:
        return phone(self.rng, mobile=True)

    def address(self, avoid: set[str]) -> str:
        """Domicilio de un tercero que no repite ninguna palabra de su nombre."""
        for _ in range(_MAX_ATTEMPTS):
            value = address(
                self.rng,
                street_name=str(self.fake.street_name()),
                number=self.rng.randint(1, 120),
                town=self.rng.choice(TOWNS),
                with_floor=True,
            )
            if not (_words([value]) & avoid):
                return value
        msg = "No hay un domicilio que no repita el nombre."
        raise ValueError(msg)


def _fill(template: Template, person: Person, written: str, extra: dict[str, str]) -> str:
    gendered = {key: pair[person.female] for key, pair in _GENDERED.items()}
    return template.text.format(name=written, **gendered, **extra)


# ------------------------------------------------------------------ documentos


def _documents(
    data: ProfessionalDataset, rng: random.Random, people: _People
) -> tuple[DocumentSpec, ...]:
    """Facturas y presupuestos cortos, uno por maquetación en turno, con personas citadas."""
    candidates = [
        spec
        for spec in data.documents
        if spec.document_type is not DocumentType.OTHER
        and spec.trap is None
        and spec.seeded_error is None
        and not _detailed(spec)
        and 2 <= len(spec.lines) <= _MAX_LINES  # noqa: PLR2004
    ]
    rng.shuffle(candidates)
    chosen: list[DocumentSpec] = []
    for slot in range(HOLDOUT_PDFS):
        layout = MAIN_LAYOUTS[slot % len(MAIN_LAYOUTS)]
        pick = next((s for s in candidates if s.layout is layout), None) or candidates[0]
        candidates.remove(pick)
        chosen.append(pick)
    chosen.sort(key=lambda spec: (spec.issue_date, spec.doc_id))
    # Escaneados de maquetaciones distintas.
    by_layout: dict[Layout, int] = {}
    for index, spec in enumerate(chosen):
        by_layout.setdefault(spec.layout, index)
    scanned = set(rng.sample(sorted(by_layout.values()), k=HOLDOUT_SCANNED))
    specs: list[DocumentSpec] = []
    for index, spec in enumerate(chosen):
        specs.append(
            replace(
                spec,
                doc_id=f"doc-{index + 1:03d}",
                scanned=index in scanned,
                mentions=_mentions(spec, rng, people),
            ),
        )
    return tuple(specs)


def _detailed(spec: DocumentSpec) -> bool:
    """Un trabajo detallado ocupa varias páginas: no entra en el lote."""
    source = spec.invoice or spec.quote
    return source is None or source.detailed


def _mentions(spec: DocumentSpec, rng: random.Random, people: _People) -> tuple[MentionData, ...]:
    notes = rng.sample(PDF_NOTES, k=MENTIONS_PER_PDF - 1)
    mentions: list[MentionData] = []
    for template in notes:
        person = people.person()
        form = NameForm.SHORT if rng.randrange(100) < _SHORT_NAME_PERCENT else NameForm.FULL
        written = person.written(form)
        extra: dict[str, str] = {}
        if "{phone}" in template.text:
            extra["phone"] = people.phone()
        text = _fill(template, person, written, extra)
        mentions.append(MentionData(name=written, text=text, phone=extra.get("phone")))
    person = people.person()
    written = person.written(NameForm.FULL)
    suffix = rng.choice(PDF_LINE_SUFFIXES)
    mentions.append(
        MentionData(
            name=written,
            text=_fill(suffix, person, written, {}),
            line_index=rng.randrange(len(spec.lines)),
        ),
    )
    return tuple(mentions)


# ------------------------------------------------------------------ textos


def _texts(data: ProfessionalDataset, rng: random.Random, people: _People) -> tuple[TextCase, ...]:
    """Textos libres: las plantillas por turnos, cada una con una persona nueva."""
    trade = data.professional.trade
    account = account_registry(data)
    # Un cliente se nombra por su nombre o razón social; las comunidades, no.
    customers = [c.name for c in data.customers if not c.name.startswith("Comunidad")]
    if not customers:
        raise AssertionError("El profesional del lote no tiene clientes que nombrar.")
    plan = [("dictado", t) for t in DICTATED] + [("nota", t) for t in NOTES]
    cases = [
        _text_case(channel, template, trade, rng, people, account, customers)
        for channel, template in (plan[index % len(plan)] for index in range(HOLDOUT_TEXTS))
    ]
    rng.shuffle(cases)
    return tuple(
        replace(case, case_id=f"txt-{index:03d}") for index, case in enumerate(cases, start=1)
    )


def _text_case(
    channel: str,
    template: Template,
    trade: Trade,
    rng: random.Random,
    people: _People,
    account: AccountRegistry,
    customers: Sequence[str],
) -> TextCase:
    person = people.person()
    form = template.form or people.form(_TEXT_FORMS[channel])
    if form is NameForm.SURNAME and common_words(person.surnames[0]):
        # Un apellido suelto que es también palabra corriente no se puede medir.
        form = NameForm.FULL
    written = person.written(form)
    extra: dict[str, str] = {}
    if "{job}" in template.text:
        extra["job"] = rng.choice(JOBS[trade])
    if "{town}" in template.text:
        extra["town"] = rng.choice(TOWNS).name
    if "{phone}" in template.text:
        extra["phone"] = people.phone()
    if "{address}" in template.text:
        extra["address"] = people.address({fold(word) for word in name_components(written)})
    if "{customer}" in template.text:
        extra["customer"] = rng.choice(customers)
    text = _fill(template, person, written, extra)
    found = [(text.index(written), "nombre", written, Holder.THIRD_PARTY)]
    for key, kind in (("phone", "telefono"), ("address", "direccion")):
        if key in extra:
            found.append((text.index(extra[key]), kind, extra[key], Holder.THIRD_PARTY))
    if "customer" in extra:
        found.append((text.index(extra["customer"]), "nombre", extra["customer"], Holder.CUSTOMER))
    personal = tuple(
        personal_item(kind, value, holder, registered=account.is_registered(kind, value))
        for _, kind, value, holder in sorted(found)
    )
    return TextCase("", channel, text, personal)

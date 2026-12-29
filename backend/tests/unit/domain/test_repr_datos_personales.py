"""El ``repr`` de los objetos con datos personales oculta parte del valor.

Una sola política (``domain.redaction``) para NIF, email, teléfono, IBAN,
nombres o razones sociales, domicilios y nombres de fichero; los hashes de
contraseña, los tokens de sesión, los PDF y el texto de los documentos no
salen. El valor entero sigue en el atributo (``value`` y ``str`` en los
objetos de valor).

El barrido recorre todas las dataclasses de ``domain/`` y de ``application/``:
si una nueva tiene un campo con datos personales y no oculta su ``repr``,
falla hasta que se le pone una muestra aquí (o ``field(repr=False)``).
"""

import importlib
import pkgutil
from dataclasses import fields, is_dataclass, replace
from datetime import UTC, datetime
from types import ModuleType, NoneType, UnionType
from typing import Union, get_args, get_origin
from uuid import UUID, uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

import kapataz.application
import kapataz.domain
from kapataz.application.errors import ApplicationError
from kapataz.application.ports.documents import DocumentSummary
from kapataz.application.ports.llm import (
    ChatTurn,
    TextDelta,
    ToolCallRequested,
    ToolDefinition,
    ToolResult,
)
from kapataz.application.ports.pdf import DocumentPage, PdfPageText
from kapataz.application.ports.platform import PublishedModel
from kapataz.application.ports.pseudonymizer import KnownParty, PartyRole
from kapataz.application.ports.sanitized_prompt import mint_sanitized_prompt
from kapataz.application.ports.structured_llm import SystemPrompt
from kapataz.application.use_cases.demo_space import DemoDiscarded, DemoImportedDocument
from kapataz.application.use_cases.documents.correct_extraction import (
    ExtractionCorrection,
    PartyCorrection,
)
from kapataz.application.use_cases.documents.get_document_file import DocumentFile
from kapataz.application.use_cases.documents.import_documents import (
    AlreadyImported,
    Imported,
    Rejected,
)
from kapataz.application.use_cases.invoices.issue_summary import ShownParty
from kapataz.application.use_cases.session_opening import IssuedSession
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import (
    AuthenticatedUser,
    EmailVerification,
    SessionId,
    Tenant,
    TenantId,
    TenantKind,
    User,
    UserId,
)
from kapataz.domain.assistant.tools import ToolSpec
from kapataz.domain.billing.billing_record import SystemInfo
from kapataz.domain.billing.party import IssuerContact, Party, PartyCopy
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.errors import DuplicateDocumentError
from kapataz.domain.documents.extraction import (
    Confidence,
    DocumentKind,
    Extracted,
    ExtractedParty,
    ExtractionField,
)
from kapataz.domain.documents.historical import HistoricalParty, historical_from
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import (
    DocumentStatus,
    OtherDocumentKind,
    SourceDocument,
    TextSource,
)
from kapataz.domain.platform.admin import PlatformAdmin, PlatformAdminId
from kapataz.domain.platform.settings import KnownModel
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId
from kapataz.domain.redaction import ELLIPSIS, masked_repr, redacted
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.domain.settings.professional import Professional
from tests.unit.domain.document_factories import extraction

NOW = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
# IBAN de ejemplo publicado (ISO 13616), no una cuenta de nadie.
IBAN = "ES9121000418450200051332"

# ---------------------------------------------------------------- política

# Campos que, por su nombre, llevan datos personales o secretos: personas,
# razones sociales, contactos, domicilios, NIF, nombres de fichero (suelen
# llevar el del cliente), el PDF, el hash de la contraseña, el token de sesión
# y el contenido canónico del registro (que lleva nombres y NIF). El asunto
# de un documento importado sí está: suele decir dónde es la obra o de quién
# («Reforma del local de Ruiz en la calle Mayor»). Los demás textos libres
# (conceptos, descripciones, motivos) no están: son del oficio, no de personas.
SENSITIVE_FIELDS = frozenset(
    {
        "name",
        "names",
        "tax_ids",
        "addresses",
        "emails",
        "phones",
        "ibans",
        "filename",
        "content",
        "token",
        "trade_name",
        "producer_name",
        "issuer_name",
        "recipient_name",
        "address",
        "email",
        "phone",
        "iban",
        "tax_id",
        "password_hash",
        "canonical_json",
        "subject",
    }
)
# Objetos de valor que se ocultan en su propio ``repr``: un campo de estos
# tipos ya va oculto, esté donde esté.
SELF_REDACTED_TYPES = (TaxId, SupplierTaxId, EmailAddress, PhoneNumber, Iban)
# Campos que se llaman como uno sensible y no lo son, con el motivo. Añadir
# uno aquí es una decisión de revisión, no un atajo para que pase la prueba.
NOT_PERSONAL: dict[tuple[type, str], str] = {
    (SystemPrompt, "name"): "nombre del prompt versionado (ADR-019), no de una persona",
    (ToolDefinition, "name"): "nombre de una herramienta del catálogo, no de una persona",
    (ToolCallRequested, "name"): "nombre de la herramienta que pide el modelo, no de una persona",
    (ToolSpec, "name"): "nombre de una herramienta del catálogo del dominio (ToolName)",
    (KnownModel, "name"): "nombre de un modelo de Claude (RF-SA-02), no de una persona",
    (PublishedModel, "name"): "nombre de un modelo de Claude (ADR-005), no de una persona",
}

# Muestras inventadas, con valores que no se confunden con el resto del repr.
NAME = "Marta Quiroga Peñalver"
TRADE_NAME = "Fontanería Quiroga"
ADDRESS = "Calle Wenceslao Yagüe 17, 39005 Santander"
EMAIL = "marta.quiroga@fontaneria-quiroga.es"
NIF = "12345678Z"
PRINTED_NIF = "12345678A"  # impreso y mal leído: no es un NIF válido
PASSWORD_HASH = "$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo"
# Ids fijos: uno aleatorio podría compartir cifras con un NIF y enturbiar la prueba.
TENANT = TenantId(UUID(int=1))
USER = UserId(UUID(int=2))
FILENAME = "Factura-Quiroga-Peñalver.pdf"
PDF = b"%PDF-1.7 Marta Quiroga Penalver, Calle Wenceslao Yague 17"
SESSION_TOKEN = "sesion-de-prueba-sesion-de-prueba"
SUBJECT = "Reforma del baño en Calle Wenceslao Yagüe 17"


def _customer() -> Customer:
    return Customer(
        id=CustomerId(UUID(int=3)),
        tenant_id=TENANT,
        name=NAME,
        tax_id=TaxId(NIF),
        address=ADDRESS,
        created_at=NOW,
    )


def _historical(kind: DocumentKind) -> object:
    return historical_from(
        extraction(kind=kind, subject=Extracted(SUBJECT, Confidence.HIGH)),
        historical_id=UUID(int=7),
        tenant_id=TENANT,
        source_document_id=SourceDocumentId(UUID(int=6)),
        customer_id=CustomerId(UUID(int=3)),
        approved_at=NOW,
    )


def _source_document() -> SourceDocument:
    return SourceDocument.upload(
        id=SourceDocumentId(UUID(int=6)),
        tenant_id=TENANT,
        filename=FILENAME,
        content_hash=ContentHash.of(PDF),
        at=NOW,
    )


SAMPLES: tuple[object, ...] = (
    PlatformAdmin(
        id=PlatformAdminId(UUID(int=8)),
        email=EMAIL,
        password_hash=PASSWORD_HASH,
        encrypted_secret=b"secreto-cifrado",
        last_used_step=1,
    ),
    TaxId(NIF),
    EmailAddress(EMAIL),
    PhoneNumber("+34612345678"),
    Iban(IBAN),
    Tenant(id=TENANT, name=NAME, kind=TenantKind.STANDARD, parent_tenant_id=None, created_at=NOW),
    User(
        id=USER,
        tenant_id=TENANT,
        email=EMAIL,
        password_hash=PASSWORD_HASH,
        email_verified_at=None,
        created_at=NOW,
    ),
    EmailVerification(
        id=UUID(int=4), email=EMAIL, expires_at=NOW, used_at=None, password_hash=PASSWORD_HASH
    ),
    AuthenticatedUser(
        user_id=USER, tenant_id=TENANT, email=EMAIL, session_id=SessionId(UUID(int=5))
    ),
    _customer(),
    SupplierTaxId(NIF),
    Supplier(
        id=SupplierId(UUID(int=7)),
        tenant_id=TENANT,
        name=NAME,
        tax_id=SupplierTaxId(NIF),
        address=ADDRESS,
        created_at=NOW,
    ),
    Party(NAME, TaxId(NIF), ADDRESS),
    ShownParty(name=NAME, tax_id=NIF, address=ADDRESS),
    PartyCopy(NAME, TaxId(NIF), ADDRESS),
    IssuerContact(
        trade_name=TRADE_NAME,
        phone=PhoneNumber("+34612345678"),
        email=EmailAddress(EMAIL),
        iban=Iban(IBAN),
    ),
    Professional(
        tenant_id=TENANT,
        name=NAME,
        tax_id=TaxId(NIF),
        address=ADDRESS,
        updated_at=NOW,
        trade_name=TRADE_NAME,
        phone=PhoneNumber("+34612345678"),
        email=EmailAddress(EMAIL),
        iban=Iban(IBAN),
    ),
    HistoricalParty(name=NAME, tax_id=PRINTED_NIF, address=ADDRESS),
    ExtractedParty(
        name=Extracted(NAME, Confidence.HIGH),
        tax_id=Extracted(PRINTED_NIF, Confidence.LOW),
        address=Extracted(ADDRESS, Confidence.MEDIUM),
    ),
    ExtractionField("customer.name", "el nombre del cliente", Extracted(NAME, Confidence.HIGH)),
    ExtractionField("issuer.tax_id", "el NIF del emisor", Extracted(PRINTED_NIF, Confidence.HIGH)),
    ExtractionField("customer.address", "el domicilio", Extracted(ADDRESS, Confidence.HIGH)),
    ExtractionField("subject", "el asunto", Extracted(SUBJECT, Confidence.MEDIUM)),
    extraction(subject=Extracted(SUBJECT, Confidence.HIGH)),
    _historical(DocumentKind.INVOICE),
    _historical(DocumentKind.QUOTE),
    SystemInfo(
        producer_name=NAME,
        producer_tax_id=TaxId("A58818501"),
        system_name="Kapataz",
        system_id="KZ",
        version="0123abc",
        installation_number="local-1",
        only_verifactu=True,
        multi_taxpayer=True,
        has_multiple_taxpayers=True,
    ),
    _source_document(),
    # De application/.
    DemoImportedDocument(
        filename=FILENAME,
        content=PDF,
        text_source=TextSource.PDF_TEXT,
        outcome=DemoDiscarded(other=OtherDocumentKind.PURCHASE_ORDER),
    ),
    DocumentSummary(
        id=SourceDocumentId(UUID(int=6)),
        filename=FILENAME,
        status=DocumentStatus.UPLOADED,
        kind=None,
        discarded_as=None,
        failure=None,
        uploaded_at=NOW,
        approved_at=None,
    ),
    DocumentFile(FILENAME, PDF),
    Imported(FILENAME, _source_document()),
    AlreadyImported(FILENAME, DuplicateDocumentError(SourceDocumentId(UUID(int=6)), NOW)),
    Rejected(FILENAME, ApplicationError("El fichero no es un PDF.")),
    PartyCorrection(name=NAME, tax_id=PRINTED_NIF, address=ADDRESS),
    ExtractionCorrection(issuer=PartyCorrection(), customer=PartyCorrection(), subject=SUBJECT),
    IssuedSession(token=SESSION_TOKEN, expires_at=NOW),
    KnownParty(
        role=PartyRole.CUSTOMER,
        names=(NAME, TRADE_NAME),
        tax_ids=(NIF,),
        addresses=(ADDRESS,),
        emails=(EMAIL,),
        phones=("+34612345678",),
        ibans=(IBAN,),
    ),
)


def _dataclasses_of(*packages: ModuleType) -> list[type]:
    found: list[type] = []
    for package in packages:
        for info in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
            module = importlib.import_module(info.name)
            found += [
                obj
                for obj in vars(module).values()
                if isinstance(obj, type) and is_dataclass(obj) and obj.__module__ == module.__name__
            ]
    return found


SWEPT_DATACLASSES = _dataclasses_of(kapataz.domain, kapataz.application)


def _self_redacted(annotation: object) -> bool:
    """Si el campo es de un objeto de valor que se oculta solo (o None)."""
    if get_origin(annotation) in {Union, UnionType}:
        return all(_self_redacted(arg) for arg in get_args(annotation) if arg is not NoneType)
    return annotation in SELF_REDACTED_TYPES


def _exposed_sensitive_fields(cls: type) -> list[str]:
    """Campos sensibles que el repr generado por la dataclass enseñaría en claro."""
    return [
        f.name
        for f in fields(cls)
        if f.repr
        and f.name in SENSITIVE_FIELDS
        and not _self_redacted(f.type)
        and (cls, f.name) not in NOT_PERSONAL
    ]


def _clear_texts(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, bytes):
        return [value.decode("latin-1")]
    if isinstance(value, tuple):
        return [text for item in value for text in _clear_texts(item)]
    if isinstance(value, SELF_REDACTED_TYPES):
        return [value.value]
    if isinstance(value, Extracted):
        return _clear_texts(value.value)
    msg = f"La prueba no sabe qué es dato personal en un {type(value).__name__}."
    raise AssertionError(msg)


def _hidden_texts(sample: object) -> list[str]:
    """Los datos en claro de la muestra, que su repr no puede enseñar."""
    if isinstance(sample, SELF_REDACTED_TYPES):
        return [sample.value]
    if isinstance(sample, ExtractionField):
        return _clear_texts(sample.extracted)
    assert is_dataclass(sample)
    return [
        text
        for f in fields(sample)
        if f.name in SENSITIVE_FIELDS
        for text in _clear_texts(getattr(sample, f.name))
    ]


def _shows_too_much(text: str, shown: str) -> bool:
    """Si ``shown`` contiene más de la mitad seguida de ``text``.

    Es la garantía de ``redacted``: nunca deja ver más de la mitad del valor.
    """
    size = len(text) // 2 + 1
    return any(text[start : start + size] in shown for start in range(len(text) - size + 1))


# ---------------------------------------------------------------- pruebas


@pytest.mark.req("RNF-01")
@pytest.mark.parametrize(
    ("value", "expected", "hidden"),
    [
        (TaxId("12345678Z"), "TaxId('1...8Z')", "12345678Z"),
        (TaxId("B39145198"), "TaxId('B...98')", "B39145198"),
        (EmailAddress("ana.perez@reformas.example"), "EmailAddress('a...@...example')", "perez"),
        (EmailAddress("a@b.es"), "EmailAddress('...@...es')", "a@b"),
        (PhoneNumber("+34612345678"), "PhoneNumber('+34...78')", "612345678"),
        (Iban(IBAN), "Iban('ES...1332')", IBAN),
    ],
)
def test_el_repr_oculta_parte_del_valor(value: object, expected: str, hidden: str) -> None:
    assert repr(value) == expected
    assert hidden not in repr(value)
    # El valor completo sigue disponible para quien lo necesita.
    assert hidden in str(value)


@pytest.mark.req("RNF-01")
def test_las_entidades_no_muestran_los_datos_en_su_repr() -> None:
    tenant = TenantId(uuid4())
    professional = Professional(
        tenant_id=tenant,
        name="Reformas Ejemplo",
        tax_id=TaxId("12345678Z"),
        address="Calle Mayor 1, 39001 Santander",
        updated_at=NOW,
        phone=PhoneNumber("+34612345678"),
        email=EmailAddress("ana@reformas.example"),
        iban=Iban(IBAN),
    )
    customer = Customer(
        id=CustomerId(uuid4()),
        tenant_id=tenant,
        name="Marta",
        tax_id=TaxId("00000000T"),
        address=None,
        created_at=NOW,
    )
    shown = repr(professional) + repr(customer)
    for value in ("12345678Z", "612345678", "ana@reformas", IBAN, "00000000T"):
        assert value not in shown
    for value in ("Reformas Ejemplo", "Calle Mayor", "Santander", "Marta"):
        assert value not in shown


@pytest.mark.req("RNF-01")
def test_el_barrido_encuentra_las_dataclasses_del_dominio_y_la_aplicacion() -> None:
    # Sin esto, un fallo al recorrer los módulos dejaría el barrido en nada y
    # las pruebas siguientes pasarían sin comprobar.
    expected = {Customer, Party, Professional, User, HistoricalParty, DemoImportedDocument}
    assert expected <= set(SWEPT_DATACLASSES)


@pytest.mark.req("RNF-01")
def test_toda_dataclass_con_datos_personales_tiene_muestra() -> None:
    sampled = {type(sample) for sample in SAMPLES}
    # Una base que no se instancia (la de factura y presupuesto del histórico)
    # queda cubierta por las muestras de sus subclases, que heredan su repr.
    missing = {
        cls.__qualname__: exposed
        for cls in SWEPT_DATACLASSES
        if (exposed := _exposed_sensitive_fields(cls))
        and not any(issubclass(kind, cls) for kind in sampled)
    }
    assert not missing, (
        "Estas dataclasses enseñarían datos personales en su repr: ocúltalos con "
        "domain.redaction o field(repr=False) y añade una muestra a SAMPLES."
    )
    assert set(SELF_REDACTED_TYPES) <= sampled


@pytest.mark.req("RNF-01")
@pytest.mark.parametrize("sample", SAMPLES, ids=lambda sample: type(sample).__name__)
def test_el_repr_de_cada_muestra_no_ensena_sus_datos(sample: object) -> None:
    shown = repr(sample)
    hidden = _hidden_texts(sample)
    assert hidden, "La muestra no lleva ningún dato personal que comprobar."
    for text in hidden:
        assert text not in shown
        assert not _shows_too_much(text, shown), f"{shown} deja ver demasiado de un dato."


@pytest.mark.req("RNF-01")
def test_el_nombre_del_fichero_deja_ver_la_inicial_y_el_pdf_solo_su_tamano() -> None:
    demo = next(sample for sample in SAMPLES if isinstance(sample, DemoImportedDocument))
    assert repr(demo) == (
        f"DemoImportedDocument(filename='F...', bytes={len(PDF)}, outcome=DemoDiscarded)"
    )
    assert repr(DocumentFile(FILENAME, PDF)) == f"DocumentFile(filename='F...', bytes={len(PDF)})"
    assert "filename='F...'" in repr(_source_document())


@pytest.mark.req("RNF-01")
def test_el_texto_de_las_paginas_no_sale_en_el_repr() -> None:
    # Es el texto de una factura: nombres, NIF y domicilios de cualquiera.
    text = f"{NAME} {NIF} {ADDRESS}"
    for page in (
        PdfPageText(number=1, text=text, needs_ocr=False),
        DocumentPage(number=1, text=text, source=TextSource.PDF_TEXT),
    ):
        for hidden in (NAME, NIF, ADDRESS):
            assert hidden not in repr(page)


@pytest.mark.req("RNF-01")
def test_el_texto_del_chat_no_sale_en_el_repr() -> None:
    # En el puerto el texto ya está seudonimizado; aun así no se muestra.
    text = mint_sanitized_prompt(f"Presupuesto para {NAME}, {ADDRESS}")
    shown = (
        ChatTurn(role="user", text=text),
        ToolResult(call_id="toolu_1", content=text),
        TextDelta(f"Presupuesto para {NAME}"),
        ToolCallRequested(call_id="toolu_1", name="buscar_clientes", arguments={"texto": NAME}),
    )

    for item in shown:
        for hidden in (NAME, ADDRESS):
            assert hidden not in repr(item)


@pytest.mark.req("RNF-01")
def test_el_token_de_sesion_no_sale_en_el_repr() -> None:
    assert SESSION_TOKEN not in repr(IssuedSession(token=SESSION_TOKEN, expires_at=NOW))


@pytest.mark.req("RNF-01")
def test_el_hash_de_la_contrasena_no_sale_ni_en_parte() -> None:
    for sample in SAMPLES:
        if isinstance(sample, User | EmailVerification):
            assert "argon2" not in repr(sample)
            assert "password_hash" not in repr(sample)


@pytest.mark.req("RNF-01")
def test_los_nombres_y_domicilios_dejan_ver_la_inicial() -> None:
    assert repr(Party(NAME, TaxId(NIF), ADDRESS)) == (
        "Party(name='M...', tax_id=TaxId('1...8Z'), address='C...')"
    )
    assert repr(HistoricalParty(name=NAME, tax_id=PRINTED_NIF, address=None)) == (
        "HistoricalParty(name='M...', tax_id='1...8A', address=None)"
    )
    assert "email='m...@...es'" in repr(
        AuthenticatedUser(user_id=USER, tenant_id=TENANT, email=EMAIL, session_id=SessionId(USER))
    )


@pytest.mark.req("RNF-01")
@pytest.mark.req("RF-IN-03")
def test_el_asunto_deja_ver_solo_la_inicial() -> None:
    subject = Extracted(SUBJECT, Confidence.HIGH)
    read = extraction(subject=subject)
    invoice = _historical(DocumentKind.INVOICE)

    assert "subject=Extracted(value='R...', confidence=<Confidence.HIGH: 'high'>" in repr(read)
    assert "subject='R...'" in repr(invoice)
    assert repr(invoice).startswith("HistoricalInvoice(")
    assert "subject='R...'" in repr(_historical(DocumentKind.QUOTE))
    assert "value='R...'" in repr(ExtractionField("subject", "el asunto", subject))
    # Sin leer, no hay nada que ocultar.
    assert "subject=None" in repr(extraction())


@pytest.mark.req("RNF-01")
def test_fuera_de_las_partes_el_campo_extraido_se_ve_entero() -> None:
    concept = ExtractionField("lines[0].concept", "el concepto", Extracted("Codo", Confidence.HIGH))
    assert "'Codo'" in repr(concept)


@pytest.mark.req("RNF-01")
def test_ocultar_en_el_repr_no_cambia_la_igualdad_ni_el_hash() -> None:
    user = next(sample for sample in SAMPLES if isinstance(sample, User))
    assert replace(user, password_hash="otro") != user
    assert replace(user, email="otra@ejemplo.es") != user
    assert hash(replace(user)) == hash(user)
    customer = _customer()
    assert replace(customer, name="Otro nombre") != customer
    assert replace(customer, address="Otra calle 2") != customer
    assert customer == _customer()
    assert hash(customer) == hash(_customer())


@pytest.mark.req("RNF-01")
def test_masked_repr_rechaza_mascaras_de_campos_que_no_existen() -> None:
    with pytest.raises(ValueError, match="no existen"):
        masked_repr(_customer(), nombre=repr)


@pytest.mark.req("RNF-01")
@given(
    value=st.text(max_size=40),
    head=st.integers(min_value=0, max_value=6),
    tail=st.integers(min_value=0, max_value=6),
)
def test_redacted_nunca_deja_ver_mas_de_la_mitad(value: str, head: int, tail: int) -> None:
    shown = redacted(value, head=head, tail=tail)
    visible = len(shown) - len(ELLIPSIS)
    assert visible <= head + tail
    assert 2 * visible <= len(value)
    assert shown.startswith(value[: min(head, visible)])


@pytest.mark.req("RNF-01")
def test_redacted_rechaza_longitudes_negativas() -> None:
    with pytest.raises(ValueError, match="negativos"):
        redacted("12345678Z", head=-1, tail=2)

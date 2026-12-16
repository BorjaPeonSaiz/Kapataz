"""Agregado PendingAction: la propuesta de escritura del agente que confirma la interfaz.

ADR-018 y RN-04, con las precisiones del Bloque 6 (Borja, 04/12/2026). Las
herramientas de escritura nunca ejecutan nada: devuelven una propuesta con la
operación exacta, ligada a la cuenta, al usuario y a la conversación, firmada
y con caducidad. Solo el botón Confirmar de la interfaz la confirma.

Estados y transiciones::

    pending ──confirm──▶ confirmed ──mark_executed──▶ executed
       │
       ├──discard──▶ discarded
       └──expire───▶ expired

- **Una sola ejecución.** De ``executed`` no se sale, y solo se llega desde
  ``confirmed``. Un segundo Confirmar o un doble clic encuentran la propuesta
  ya confirmada (``PendingActionAlreadyConfirmedError``) y la aplicación
  devuelve el resultado de la primera, sin repetir la operación.
- **Caducidad de 30 minutos**, con el ``Clock``. Después ya no se confirma ni
  se descarta: se marca caducada (``expire``).
- **Firma.** El dominio decide qué se firma (``signing_message``): la versión
  del formato, la propuesta, la cuenta, el usuario, la conversación, la
  herramienta, la huella del contenido y las dos horas. El secreto y el HMAC
  son de la infraestructura, detrás del puerto ``PendingActionSigner``. Así
  ningún cambio en la aplicación puede dejar fuera de la firma al usuario o
  la caducidad sin tocar el dominio y sus pruebas.
- **Fallo cerrado.** Si la verificación lanza una excepción, la firma no vale.
- **Resultado guardado** (Bloque 7, D5): al ejecutarla se guarda qué creó el
  ejecutor (``ExecutionResult``: clase e id). Un segundo Confirmar devuelve
  ese resultado, no solo el estado y las horas.

Desde la base de datos (migración 0017) el contenido es inmutable, la huella
tiene que coincidir con el contenido y los estados solo avanzan por estas
transiciones: el dominio y la tabla dicen lo mismo, y cualquiera de los dos
basta para rechazar un cambio que no las sigue.
"""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Protocol, Self
from uuid import UUID

from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.errors import (
    InvalidPendingActionError,
    InvalidPendingActionTransitionError,
    PendingActionAlreadyConfirmedError,
    PendingActionExpiredError,
    PendingActionRejectedError,
)
from kapataz.domain.assistant.ids import AgentRunId, ConversationId, PendingActionId
from kapataz.domain.assistant.tools import ToolKind, ToolName, find_tool
from kapataz.domain.clock import Clock

PENDING_ACTION_TTL: Final = timedelta(minutes=30)
# Tope del contenido canónico. Una factura con muchas líneas cabe holgada; más
# es una propuesta que nadie puede revisar en una tarjeta. La migración 0017
# lo repite en un CHECK.
MAX_PAYLOAD_LENGTH: Final = 32_000
# P10 (Borja, 10/12/2026): confirmaciones y descartes por minuto y usuario. Lo
# aplica la API en ``/api/pending-actions/*``; la cifra es una regla del
# agregado, no de un middleware, y vive aquí con la caducidad.
MAX_DECISIONS_PER_MINUTE: Final = 10
# Primera línea del mensaje firmado. Si un día cambia lo que se firma, cambia
# la versión: una firma de un formato nunca vale para otro.
SIGNING_FORMAT: Final = "kapataz.pending_action.v1"

_HEX_SHA256 = re.compile(r"[0-9a-f]{64}")

# Contenido de una propuesta: lo que se puede escribir en JSON sin perder
# nada. Sin ``float`` (un importe nunca es float, ADR-009) ni ``Decimal``: la
# aplicación pasa los importes como texto («1250.00»), que es exacto.
type JsonValue = bool | int | str | Sequence[JsonValue] | Mapping[str, JsonValue] | None


class ExecutionResultKind(StrEnum):
    """Qué crea el ejecutor de una propuesta. El valor se guarda (migración 0019)."""

    QUOTE = "quote"
    INVOICE = "invoice"
    PAYMENT = "payment"


# Lo que puede crear cada herramienta de escritura. Un ejecutor que devuelve
# otra cosa es un error de programación: se rechaza antes de guardarlo.
RESULT_KIND_BY_TOOL: Final[Mapping[ToolName, ExecutionResultKind]] = MappingProxyType(
    {
        ToolName.PROPOSE_QUOTE: ExecutionResultKind.QUOTE,
        ToolName.PROPOSE_INVOICE: ExecutionResultKind.INVOICE,
        ToolName.PROPOSE_PAYMENT: ExecutionResultKind.PAYMENT,
        ToolName.PROPOSE_CORRECTIVE_INVOICE: ExecutionResultKind.INVOICE,
    }
)


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    """Lo que creó el ejecutor de una propuesta confirmada: la clase y su id.

    Solo identificadores: sin nombres ni importes, para que pueda ir en la
    respuesta de un segundo Confirmar y en ``audit_events`` (ADR-035).
    """

    kind: ExecutionResultKind
    id: UUID


class PendingActionStatus(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    EXECUTED = "executed"
    DISCARDED = "discarded"
    EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class PayloadFingerprint:
    """SHA-256 en hexadecimal (minúsculas) del contenido canónico de la propuesta."""

    value: str

    def __post_init__(self) -> None:
        if not _HEX_SHA256.fullmatch(self.value):
            raise InvalidPendingActionError("La huella es un SHA-256 en hexadecimal en minúsculas.")

    @classmethod
    def of(cls, payload: str) -> Self:
        return cls(hashlib.sha256(payload.encode("utf-8")).hexdigest())

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class PendingActionSignature:
    """HMAC-SHA256 del mensaje firmado, en hexadecimal (minúsculas).

    No es un secreto: sin la clave no sirve para firmar otra cosa.
    """

    value: str

    def __post_init__(self) -> None:
        if not _HEX_SHA256.fullmatch(self.value):
            raise InvalidPendingActionError("La firma es un HMAC-SHA256 en hexadecimal.")

    def __str__(self) -> str:
        return self.value


class PendingActionSigner(Protocol):
    """Puerto de firma de las propuestas (ADR-018).

    En el dominio, como ``Clock``, porque la regla «solo se confirma con la
    firma válida, y cualquier fallo es un rechazo» es del agregado. El
    adaptador guarda el secreto propio de las propuestas y compara en tiempo
    constante (``infrastructure/security/pending_action_signer.py``).
    """

    def sign(self, message: bytes) -> PendingActionSignature: ...

    def verify(self, message: bytes, signature: PendingActionSignature) -> bool:
        """``True`` solo si ``signature`` es la firma de ``message`` con el secreto."""
        ...


def canonical_payload(arguments: Mapping[str, JsonValue]) -> str:
    """El contenido de la propuesta en JSON canónico: claves ordenadas y sin espacios.

    Función pura. Dos propuestas con el mismo contenido dan el mismo texto y,
    por tanto, la misma huella. Rechaza lo que no se puede firmar sin
    ambigüedad: ``float``, ``Decimal``, claves que no son texto y caracteres
    que no se pueden escribir en UTF-8.
    """
    _check_json(arguments)
    text = json.dumps(
        arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as error:
        msg = "El contenido de la propuesta no se puede escribir en UTF-8."
        raise InvalidPendingActionError(msg) from error
    if len(text) > MAX_PAYLOAD_LENGTH:
        msg = f"El contenido de la propuesta pasa de {MAX_PAYLOAD_LENGTH} caracteres."
        raise InvalidPendingActionError(msg)
    return text


def _check_json(value: object) -> None:
    match value:
        case None | bool() | int() | str():
            return
        case float():
            raise InvalidPendingActionError("Un importe nunca va en float (ADR-009).")
        case Mapping():
            for key, item in value.items():
                if not isinstance(key, str):
                    raise InvalidPendingActionError("Las claves del contenido son texto.")
                _check_json(item)
        case list() | tuple():
            for item in value:
                _check_json(item)
        case _:
            msg = f"El contenido de la propuesta no admite {type(value).__name__}."
            raise InvalidPendingActionError(msg)


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


@dataclass(frozen=True, slots=True, kw_only=True)
class PendingAction:
    """Propuesta de escritura del agente, pendiente de que el usuario la confirme (RN-04)."""

    id: PendingActionId
    tenant_id: TenantId
    user_id: UserId
    conversation_id: ConversationId
    # Turno que la propuso; se suelta si algún día se borra la traza.
    agent_run_id: AgentRunId | None
    tool: ToolName
    # Contenido canónico: lleva nombres, conceptos e importes del cliente.
    payload: str = field(repr=False)
    fingerprint: PayloadFingerprint
    signature: PendingActionSignature
    status: PendingActionStatus
    created_at: datetime
    expires_at: datetime
    # Cuándo se confirmó, se descartó o caducó.
    resolved_at: datetime | None = None
    executed_at: datetime | None = None
    # Qué creó el ejecutor. Desde la fase 2.1 del Bloque 7, ``mark_executed`` lo
    # exige; una fila ejecutada sin él solo podría ser anterior a la migración 0019.
    result: ExecutionResult | None = None

    def __post_init__(self) -> None:
        spec = find_tool(self.tool)
        if spec is None or spec.kind is not ToolKind.WRITE:
            raise InvalidPendingActionError("Solo una herramienta de escritura propone acciones.")
        try:
            loaded = json.loads(self.payload)
        except ValueError as error:
            raise InvalidPendingActionError("El contenido no es JSON válido.") from error
        if not isinstance(loaded, dict) or canonical_payload(loaded) != self.payload:
            raise InvalidPendingActionError("El contenido no es un objeto JSON canónico.")
        if PayloadFingerprint.of(self.payload) != self.fingerprint:
            raise InvalidPendingActionError("La huella no es la del contenido.")
        self._check_times()
        self._check_result()

    def _check_result(self) -> None:
        if self.result is None:
            return
        if self.status is not PendingActionStatus.EXECUTED:
            raise InvalidPendingActionError("Solo la ejecutada tiene resultado.")
        if self.result.kind is not RESULT_KIND_BY_TOOL.get(self.tool):
            raise InvalidPendingActionError("El resultado no es de lo que crea la herramienta.")

    def _check_times(self) -> None:
        moments = (self.created_at, self.expires_at, self.resolved_at, self.executed_at)
        if any(moment is not None and moment.tzinfo is None for moment in moments):
            raise InvalidPendingActionError("Las horas de la propuesta llevan zona horaria.")
        if not timedelta(0) < self.expires_at - self.created_at <= PENDING_ACTION_TTL:
            raise InvalidPendingActionError("La propuesta caduca a los 30 minutos de crearse.")
        status = self.status
        resolved, executed = self.resolved_at, self.executed_at
        if (status is PendingActionStatus.PENDING) != (resolved is None):
            raise InvalidPendingActionError("Solo la pendiente no tiene hora de resolución.")
        if (status is PendingActionStatus.EXECUTED) != (executed is not None):
            raise InvalidPendingActionError("Solo la ejecutada tiene hora de ejecución.")
        if resolved is None:
            return
        if resolved < self.created_at:
            raise InvalidPendingActionError("No se resuelve antes de crearse.")
        # Confirmada, ejecutada o descartada a tiempo; caducada, después.
        in_time = resolved < self.expires_at
        if in_time == (status is PendingActionStatus.EXPIRED):
            raise InvalidPendingActionError("La hora de resolución no cuadra con la caducidad.")
        if executed is not None and executed < resolved:
            raise InvalidPendingActionError("No se ejecuta antes de confirmarse.")

    @classmethod
    def propose(
        cls,
        *,
        id: PendingActionId,  # noqa: A002 - el nombre del campo, como en el resto del dominio
        tenant_id: TenantId,
        user_id: UserId,
        conversation_id: ConversationId,
        agent_run_id: AgentRunId | None,
        tool: ToolName,
        arguments: Mapping[str, JsonValue],
        clock: Clock,
        signer: PendingActionSigner,
    ) -> Self:
        """Crea la propuesta firmada, que caduca a los 30 minutos. No escribe nada más."""
        now = clock.now()
        payload = canonical_payload(arguments)
        fingerprint = PayloadFingerprint.of(payload)
        expires_at = now + PENDING_ACTION_TTL
        message = _signing_message(
            id, tenant_id, user_id, conversation_id, tool, fingerprint, now, expires_at
        )
        return cls(
            id=id,
            tenant_id=tenant_id,
            user_id=user_id,
            conversation_id=conversation_id,
            agent_run_id=agent_run_id,
            tool=tool,
            payload=payload,
            fingerprint=fingerprint,
            signature=signer.sign(message),
            status=PendingActionStatus.PENDING,
            created_at=now,
            expires_at=expires_at,
        )

    @property
    def arguments(self) -> Mapping[str, JsonValue]:
        """El contenido, para el ejecutor del Bloque 7 u 8; siempre el firmado."""
        loaded: Mapping[str, JsonValue] = json.loads(self.payload)
        return loaded

    def signing_message(self) -> bytes:
        """Lo que se firma: todo lo que liga la propuesta, en un formato sin ambigüedad."""
        return _signing_message(
            self.id,
            self.tenant_id,
            self.user_id,
            self.conversation_id,
            self.tool,
            self.fingerprint,
            self.created_at,
            self.expires_at,
        )

    def is_expired_at(self, moment: datetime) -> bool:
        return moment >= self.expires_at

    def confirm(
        self, *, tenant_id: TenantId, user_id: UserId, clock: Clock, signer: PendingActionSigner
    ) -> Self:
        """El usuario pulsa Confirmar en la interfaz (RN-04).

        Comprueba, por este orden, la cuenta y el usuario, la firma, el estado
        y la caducidad. Las dos primeras dan el mismo error, sin decir cuál
        falló.
        """
        self._check_owner(tenant_id, user_id)
        if not self._signature_is_valid(signer):
            raise PendingActionRejectedError("La propuesta no se puede confirmar.")
        if self.status in {PendingActionStatus.CONFIRMED, PendingActionStatus.EXECUTED}:
            raise PendingActionAlreadyConfirmedError("La propuesta ya está confirmada.")
        self._require(PendingActionStatus.PENDING, "confirmar")
        now = clock.now()
        if self.is_expired_at(now):
            raise PendingActionExpiredError("La propuesta ha caducado.")
        return replace(self, status=PendingActionStatus.CONFIRMED, resolved_at=now)

    def discard(self, *, tenant_id: TenantId, user_id: UserId, clock: Clock) -> Self:
        """El usuario pulsa Descartar. No hace falta la firma: descartar no escribe nada."""
        self._check_owner(tenant_id, user_id)
        self._require(PendingActionStatus.PENDING, "descartar")
        now = clock.now()
        if self.is_expired_at(now):
            raise PendingActionExpiredError("La propuesta ha caducado.")
        return replace(self, status=PendingActionStatus.DISCARDED, resolved_at=now)

    def expire(self, *, clock: Clock) -> Self:
        """La marca caducada, una vez pasados sus 30 minutos sin decidir."""
        self._require(PendingActionStatus.PENDING, "dar por caducada")
        now = clock.now()
        if not self.is_expired_at(now):
            msg = "La propuesta aún no ha caducado."
            raise InvalidPendingActionTransitionError(msg)
        return replace(self, status=PendingActionStatus.EXPIRED, resolved_at=now)

    def mark_executed(self, *, clock: Clock, result: ExecutionResult) -> Self:
        """El ejecutor ha hecho la operación confirmada. Solo una vez.

        ``result`` es lo que creó, y se guarda para devolverlo en un segundo
        Confirmar (D5). Tiene que ser de la clase que crea la herramienta.
        """
        self._require(PendingActionStatus.CONFIRMED, "ejecutar")
        return replace(
            self, status=PendingActionStatus.EXECUTED, executed_at=clock.now(), result=result
        )

    def _check_owner(self, tenant_id: TenantId, user_id: UserId) -> None:
        if (tenant_id, user_id) != (self.tenant_id, self.user_id):
            raise PendingActionRejectedError("La propuesta no se puede confirmar.")

    def _require(self, status: PendingActionStatus, action: str) -> None:
        if self.status is not status:
            msg = f"No se puede {action} una propuesta en estado {self.status.value}."
            raise InvalidPendingActionTransitionError(msg)

    def _signature_is_valid(self, signer: PendingActionSigner) -> bool:
        try:
            return signer.verify(self.signing_message(), self.signature) is True
        except Exception:  # noqa: BLE001 - fallo cerrado (ADR-018): cualquier error es un rechazo
            return False


def _signing_message(
    action_id: PendingActionId,
    tenant_id: TenantId,
    user_id: UserId,
    conversation_id: ConversationId,
    tool: ToolName,
    fingerprint: PayloadFingerprint,
    created_at: datetime,
    expires_at: datetime,
) -> bytes:
    # Una línea por campo: ninguno puede llevar un salto de línea (UUID,
    # nombre de herramienta, hexadecimal y fecha ISO), así que no hay dos
    # propuestas distintas con el mismo mensaje.
    lines = (
        SIGNING_FORMAT,
        str(action_id),
        str(tenant_id),
        str(user_id),
        str(conversation_id),
        tool.value,
        fingerprint.value,
        _utc(created_at),
        _utc(expires_at),
    )
    return "\n".join(lines).encode("utf-8")

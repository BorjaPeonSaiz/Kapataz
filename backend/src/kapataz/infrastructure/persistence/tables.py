"""Tablas de SQLAlchemy 2 (estilo tipado). Las migraciones las crean y deben coincidir.

Las filas no salen de ``infrastructure/persistence``: el repositorio las
convierte en entidades del dominio.
"""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from kapataz.domain.billing.money import Money
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.infrastructure.persistence.money import Cents, Price

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# Tablas sin RLS porque se leen antes de saber la cuenta (ADR-024, arquitectura §5.4).
# Una prueba de integración falla si aparece otra tabla sin RLS.
GLOBAL_TABLES_WITHOUT_RLS = frozenset(
    {
        "users",
        "sessions",
        "email_verifications",
        "password_resets",
        "login_challenges",
        "auth_throttles",
        "account_deletions",
        "account_file_purges",
        "subscriptions",
        "payment_events",
        "platform_settings",
        "platform_admins",
        "platform_sessions",
        "platform_allowed_emails",
        "platform_audit_events",
    }
)


class Xid8(UserDefinedType[str]):
    """Número de transacción de PostgreSQL (``xid8``). La app no lo lee."""

    cache_ok = True

    def get_col_spec(self, **_: object) -> str:
        return "XID8"


# SQLAlchemy no lo conoce: sin esto, comparar los modelos con la base de datos avisa.
ischema_names["xid8"] = Xid8


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TenantRow(Base):
    __tablename__ = "tenants"
    __table_args__ = (
        CheckConstraint("kind IN ('standard', 'courtesy', 'demo')", name="kind"),
        CheckConstraint("ai_token_limit > 0", name="ai_token_limit"),
        CheckConstraint("(kind = 'demo') = (parent_tenant_id IS NOT NULL)", name="demo_has_parent"),
        CheckConstraint("demo_loading_since IS NULL OR kind = 'demo'", name="demo_loading"),
        # Un espacio de demostración por cuenta (migración 0004).
        Index("uq_tenants_parent_tenant_id", "parent_tenant_id", unique=True),
        # El listado de cuentas de la superadministración (migración 0036).
        Index(
            "ix_tenants_created_at_id",
            "created_at",
            "id",
            postgresql_where=text("kind <> 'demo'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str | None] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16))
    parent_tenant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Migración 0036 (RF-SA-03): el límite de IA propio, o el de la plataforma. La app no lo
    # escribe: solo lo cambian las funciones de la zona, que lo registran.
    ai_token_limit: Mapped[int | None] = mapped_column(BigInteger)
    # Migración 0039: desde cuándo se cargan los datos de ejemplo; NULL si ya están enteros.
    demo_loading_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserRow(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(btrim(email))", name="email_normalized"),
        CheckConstraint(
            "(ai_notice_version IS NULL) = (ai_notice_accepted_at IS NULL)", name="ai_notice"
        ),
        CheckConstraint(
            "(second_factor_activated_at IS NULL) = (second_factor_last_step IS NULL) "
            "AND (second_factor_activated_at IS NULL OR second_factor_secret IS NOT NULL)",
            name="second_factor_active",
        ),
        CheckConstraint(
            "cardinality(recovery_code_hashes) <= 10 "
            "AND (second_factor_activated_at IS NOT NULL OR recovery_code_hashes = '{}')",
            name="recovery_codes",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Migración 0033 (RNF-01): el aviso de IA que aceptó, o nada.
    ai_notice_version: Mapped[str | None] = mapped_column(String(32))
    ai_notice_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Migración 0035 (RF-AC-04). Aparte: solo las lee ``get_second_factor``, y no van en cada
    # lectura del usuario. El secreto, cifrado; sin fecha, preparado y sin activar.
    second_factor_secret: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    second_factor_activated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), deferred=True
    )
    second_factor_last_step: Mapped[int | None] = mapped_column(BigInteger, deferred=True)
    recovery_code_hashes: Mapped[list[str]] = mapped_column(
        ARRAY(String(64)), server_default=text("'{}'"), deferred=True
    )


class SessionRow(Base):
    __tablename__ = "sessions"
    __table_args__ = (Index("ix_sessions_user_id", "user_id"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # SHA-256 en hexadecimal del token de la cookie; el token en claro no se guarda.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Migración 0021 (ADR-024): la sesión trabaja en la demostración de la cuenta.
    in_demo: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Migración 0035 (K7): dos nombres de una lista cerrada, no la cabecera del navegador.
    browser: Mapped[str | None] = mapped_column(String(40))
    system: Mapped[str | None] = mapped_column(String(40))


class LoginChallengeRow(Base):
    """Sesiones a medias, entre la contraseña y el código (migración 0035, RF-AC-04)."""

    __tablename__ = "login_challenges"
    __table_args__ = (
        Index("ix_login_challenges_user_id", "user_id"),
        Index("ix_login_challenges_expires_at", "expires_at"),
        # Al quinto fallo se borra.
        CheckConstraint("failures BETWEEN 0 AND 4", name="failures"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    failures: Mapped[int] = mapped_column(SmallInteger)


class PlatformAuditEventRow(Base):
    """Todo cambio de la plataforma (migraciones 0035 y 0036, RF-SA-06). Solo inserción.

    ``kapataz_app`` no puede leerla ni escribirla: lo hacen funciones del
    propietario, que resuelven el autor. Sin datos personales y sin clave
    foránea, para que quede aunque se borre la cuenta. El único email que
    puede llevar es el de soporte (ADR-039).
    """

    __tablename__ = "platform_audit_events"
    __table_args__ = (
        CheckConstraint(
            "action IN ('second_factor_removed', 'setting_changed', 'model_activated',"
            " 'model_reverted', 'account_limit_changed', 'courtesy_account_created',"
            " 'email_allowed', 'email_disallowed', 'admin_created',"
            " 'admin_second_factor_renewed')",
            name="action_known",
        ),
        CheckConstraint(
            "actor IN ('admin', 'server') AND (actor = 'admin') = (admin_id IS NOT NULL)",
            name="author",
        ),
        CheckConstraint("(setting IS NULL) <> (subject_id IS NULL)", name="what"),
        Index("ix_platform_audit_events_occurred_at", "occurred_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    action: Mapped[str] = mapped_column(String(40))
    # La cuenta, el usuario, el email habilitado o el superadministrador; en un ajuste, nada.
    subject_id: Mapped[UUID | None] = mapped_column()
    actor: Mapped[str] = mapped_column(String(10))
    admin_id: Mapped[UUID | None] = mapped_column()
    setting: Mapped[str | None] = mapped_column(String(40))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)


class PlatformAdminRow(Base):
    """El superadministrador (migración 0036, RF-SA-01). Solo se crea en el servidor.

    El rol de la app la lee y gasta el código; no puede insertar ni cambiar nada
    más. Sin segundo factor comprobado no hay fila.
    """

    __tablename__ = "platform_admins"
    __table_args__ = (CheckConstraint("email = lower(btrim(email))", name="email_normalized"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    second_factor_secret: Mapped[bytes] = mapped_column(LargeBinary)
    second_factor_last_step: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class PlatformSessionRow(Base):
    """Sesiones de la zona (migración 0036, K8), aparte de ``sessions``. Se borran al salir."""

    __tablename__ = "platform_sessions"
    __table_args__ = (
        CheckConstraint("expires_at <= created_at + interval '8 hours'", name="lifetime"),
        Index("ix_platform_sessions_admin_id", "admin_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    admin_id: Mapped[UUID] = mapped_column(ForeignKey("platform_admins.id", ondelete="CASCADE"))
    # SHA-256 en hexadecimal del token de la cookie; el token en claro no se guarda.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # La hora la pone la base de datos: la app no tiene permiso para insertarla.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now() + interval '8 hours'")
    )


class AccountDeletionRow(Base):
    """El permiso de ``delete_account_data``, solo durante su transacción (migración 0038)."""

    __tablename__ = "account_deletions"

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    xact_id: Mapped[str] = mapped_column(Xid8())


class AccountFilePurgeRow(Base):
    """Carpetas de cuentas borradas que siguen en el disco (migración 0038, ADR-039)."""

    __tablename__ = "account_file_purges"

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class PlatformAllowedEmailRow(Base):
    """Quién puede registrarse con el registro cerrado (migración 0036, RF-SA-07)."""

    __tablename__ = "platform_allowed_emails"
    __table_args__ = (CheckConstraint("email = lower(btrim(email))", name="email_normalized"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class EmailVerificationRow(Base):
    """Peticiones de registro (migración 0034): la cuenta se crea al verificar."""

    __tablename__ = "email_verifications"
    __table_args__ = (
        Index(
            "ix_email_verifications_pending_email",
            "email",
            postgresql_where=text("used_at IS NULL"),
        ),
        Index("ix_email_verifications_expires_at", "expires_at"),
        # Pendiente y con email, con la contraseña del registro (F-02); si no, sin ella.
        CheckConstraint(
            "(used_at IS NULL AND email IS NOT NULL) = (password_hash IS NOT NULL)",
            name="password_hash_pending",
        ),
        CheckConstraint("email = lower(btrim(email))", name="email_normalized"),
        CheckConstraint("token_hash IS NULL OR email IS NOT NULL", name="token_needs_email"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    # Nulo si no hay nada que enviar (F-03).
    email: Mapped[str | None] = mapped_column(String(254))
    # Lo pone el worker al enviar el enlace.
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    password_hash: Mapped[str | None] = mapped_column(Text)


class PasswordResetRow(Base):
    """Peticiones de recuperar la contraseña (migración 0034, RF-AC-03)."""

    __tablename__ = "password_resets"
    __table_args__ = (
        Index("ix_password_resets_user_id", "user_id"),
        Index("ix_password_resets_expires_at", "expires_at"),
        CheckConstraint("token_hash IS NULL OR user_id IS NOT NULL", name="token_needs_user"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    # Nulo si no hay nada que enviar (F-03).
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthThrottleRow(Base):
    """Contadores del límite de intentos (migración 0034, ADR-025).

    El email y la IP, resumidos con HMAC; vacío, el que no cuenta en ese
    ámbito. En el del dispositivo, ``ip_hash`` es el resumen del dispositivo. La
    clave empieza por el email: así se borran todos los suyos.
    """

    __tablename__ = "auth_throttles"
    __table_args__ = (
        Index("ix_auth_throttles_updated_at", "updated_at"),
        CheckConstraint(
            "scope IN ('login_ip', 'login_email', 'login_email_ip', 'login_device',"
            " 'second_factor', 'second_factor_alert', 'request_ip', 'register_email',"
            " 'recovery_email', 'platform_ip', 'platform_email', 'platform_email_ip',"
            " 'platform_code', 'platform_alert')",
            name="scope_known",
        ),
    )

    email_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    ip_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    scope: Mapped[str] = mapped_column(String(20), primary_key=True)
    attempts: Mapped[list[datetime]] = mapped_column(ARRAY(DateTime(timezone=True)))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# ------------------------------------------------------------------ facturación
#
# Toda tabla de negocio lleva tenant_id con RLS (ADR-024). Las referencias entre
# tablas de negocio son claves foráneas compuestas (tenant_id, …) contra un
# UNIQUE (tenant_id, id) de la tabla referida: la base de datos impide enlazar
# filas de cuentas distintas aunque el código se equivoque (RNF-13).
# Los importes son céntimos en INTEGER (ADR-009, ``Cents``); los porcentajes y
# las cantidades no son importes y van en NUMERIC con la escala del dominio.
# Ninguna tabla de facturación borra en cascada desde ``tenants``: las facturas
# emitidas se conservan (RN-12) y su borrado no puede ser un efecto secundario.

_RECIPIENT_TYPES = "('private', 'community', 'business', 'rented_dwelling')"
# Concepto de las líneas en español sin acentos, para ``precio_habitual``
# (migración 0018). Las consultas usan ``bounded_queries.description_vector``,
# con ``public.kapataz_es``: es la misma configuración (el mismo OID). Aquí va
# tal como la muestra PostgreSQL con ``public`` en la ruta, como la columna de
# ``chunks``, para que Alembic compare el índice sin falsos avisos.
_LINE_SEARCH_VECTOR = "to_tsvector('kapataz_es'::regconfig, description::text)"
_QUANTITY = Numeric(9, 3)
_PERCENTAGE = Numeric(5, 2)


class ProfessionalRow(Base):
    """Datos del emisor: una fila por cuenta (RF-CF-01)."""

    __tablename__ = "professional"
    __table_args__ = (
        CheckConstraint(
            "trade_name = btrim(trade_name) AND trade_name <> ''", name="trade_name_not_blank"
        ),
        # E.164; los españoles, con nueve cifras tras el +34 (PhoneNumber).
        CheckConstraint(
            r"phone ~ '^\+[1-9][0-9]{7,14}$' "
            r"AND (phone NOT LIKE '+34%' OR phone ~ '^\+34[4-9][0-9]{8}$')",
            name="phone_e164",
        ),
        CheckConstraint(
            r"email = lower(btrim(email)) "
            r"AND email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:].]+$'",
            name="email_normalized",
        ),
        CheckConstraint("iban ~ '^[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}$'", name="iban_normalized"),
        CheckConstraint("payment_days BETWEEN 0 AND 365", name="payment_days"),
        # R y P están reservadas: rectificativas y presupuestos.
        CheckConstraint(
            "invoice_series ~ '^[A-Z][A-Z0-9]{0,9}$' AND invoice_series NOT IN ('P', 'R')",
            name="invoice_series",
        ),
        CheckConstraint("lock_version >= 0", name="lock_version"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    tax_id: Mapped[str | None] = mapped_column(String(9))
    address: Mapped[str | None] = mapped_column(String(250))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Contacto y cobro (migración 0009). Se guardan normalizados por su objeto de
    # valor; los CHECK repiten la forma, el control del IBAN lo hace el dominio.
    trade_name: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(16))
    email: Mapped[str | None] = mapped_column(String(254))
    iban: Mapped[str | None] = mapped_column(String(34))
    # Migración 0021 (RF-CF-01, RF-CF-04): plazo de pago y serie de las facturas.
    payment_days: Mapped[int] = mapped_column(Integer, server_default=text("30"))
    invoice_series: Mapped[str] = mapped_column(String(10), server_default=text("'F'"))
    lock_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class CustomerRow(Base):
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_customers_tenant_id_id"),
        # El NIF es único por cuenta cuando existe: los NULL no chocan entre sí.
        UniqueConstraint("tenant_id", "tax_id", name="uq_customers_tenant_id_tax_id"),
        # La v1 solo admite NIF español (§1.4). Los identificadores extranjeros
        # (IDType 02 a 07 de la AEAT) ampliarán esta regla con su migración.
        CheckConstraint(
            "(tax_id IS NULL AND tax_id_type IS NULL AND tax_id_country IS NULL) "
            "OR (tax_id IS NOT NULL AND tax_id_type = 'nif' AND tax_id_country = 'ES')",
            name="tax_id_spanish_nif",
        ),
        CheckConstraint("lock_version >= 0", name="lock_version"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str] = mapped_column(String(120))
    tax_id: Mapped[str | None] = mapped_column(String(9))
    tax_id_type: Mapped[str | None] = mapped_column(String(8))
    tax_id_country: Mapped[str | None] = mapped_column(String(2))
    address: Mapped[str | None] = mapped_column(String(250))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lock_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))


# RF-IN-08 (migración 0005): candidatos a fusión por similitud de nombre, con
# trigramas (gin_trgm_ops) sobre el nombre sin acentos ni mayúsculas. La clase
# de operadores la pone la migración: Alembic solo compara la expresión, y con
# ella declarada aquí la compilaría con un alias que no casa con la reflejada.
Index(
    "ix_customers_name_trgm",
    func.customer_name_key(CustomerRow.name),
    postgresql_using="gin",
)


class CatalogItemRow(Base):
    __tablename__ = "catalog_items"
    __table_args__ = (
        Index("ix_catalog_items_tenant_id", "tenant_id"),
        CheckConstraint("origin IN ('manual', 'history')", name="origin"),
        CheckConstraint("reference_price > 0", name="reference_price_positive"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    concept: Mapped[str] = mapped_column(String(200))
    unit: Mapped[str] = mapped_column(String(20))
    reference_price: Mapped[Money | None] = mapped_column(Cents())
    origin: Mapped[str] = mapped_column(String(16))
    is_material: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Archivar no borra (migración 0019, docs/07 §9.3).
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CatalogSuggestionDismissalRow(Base):
    """Sugerencia del histórico que el usuario descartó (migración 0019, docs/07 §9.4).

    ``unit_key`` vacío: el histórico no traía la unidad y vale para todas.
    """

    __tablename__ = "catalog_suggestion_dismissals"
    __table_args__ = (CheckConstraint("concept_key <> ''", name="concept_key"),)

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    concept_key: Mapped[str] = mapped_column(Text, primary_key=True)
    unit_key: Mapped[str] = mapped_column(Text, primary_key=True)
    dismissed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class QuoteRow(Base):
    __tablename__ = "quotes"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_quotes_tenant_id_id"),
        UniqueConstraint("tenant_id", "series", "year", "number", name="uq_quotes_number"),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name="fk_quotes_customer",
        ),
        Index("ix_quotes_tenant_id_customer_id", "tenant_id", "customer_id"),
        # Listado de presupuestos por fecha (migración 0018).
        Index("ix_quotes_tenant_id_created_at", "tenant_id", "created_at"),
        # La tarea diaria que caduca los enviados (migración 0019).
        Index("ix_quotes_tenant_id_sent", "tenant_id", postgresql_where=text("status = 'sent'")),
        CheckConstraint(
            "status IN ('draft', 'sent', 'accepted', 'rejected', 'expired', "
            "'partially_invoiced', 'invoiced')",
            name="status",
        ),
        CheckConstraint("number >= 1", name="number_positive"),
        CheckConstraint("lock_version >= 0", name="lock_version"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    customer_id: Mapped[UUID]
    series: Mapped[str] = mapped_column(String(10))
    year: Mapped[int] = mapped_column(Integer)
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Bloqueo optimista (migración 0019, ADR-034).
    lock_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class QuoteVersionRow(Base):
    __tablename__ = "quote_versions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_quote_versions_tenant_id_id"),
        UniqueConstraint("tenant_id", "quote_id", "version", name="uq_quote_versions_version"),
        ForeignKeyConstraint(
            ["tenant_id", "quote_id"],
            ["quotes.tenant_id", "quotes.id"],
            name="fk_quote_versions_quote",
            ondelete="CASCADE",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint(f"recipient_type IN {_RECIPIENT_TYPES}", name="recipient_type"),
        CheckConstraint(
            "sent_at IS NOT NULL OR num_nonnulls(issuer_name, issuer_tax_id, issuer_address, "
            "issuer_trade_name, issuer_phone, issuer_email, issuer_iban, recipient_name, "
            "recipient_tax_id, recipient_address) = 0",
            name="sent_parties",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    quote_id: Mapped[UUID]
    version: Mapped[int] = mapped_column(Integer)
    # Nulo en un borrador (migración 0019): se exige en la versión enviada.
    recipient_type: Mapped[str | None] = mapped_column(String(16))
    dwelling_over_two_years: Mapped[bool | None] = mapped_column(Boolean)
    # Solo en la versión enviada: el día del envío en España más ``validity_days``.
    valid_until: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    subject: Mapped[str | None] = mapped_column(String(200))
    conditions: Mapped[str | None] = mapped_column(String(2000))
    validity_days: Mapped[int] = mapped_column(Integer, server_default=text("30"))
    # Con valor, la versión no cambia (trigger KZQ02).
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Migración 0021 (D11): copia de las partes al enviar. Vacía en un borrador y
    # en las versiones enviadas antes, que siguen leyendo los datos de hoy.
    issuer_name: Mapped[str | None] = mapped_column(String(120))
    issuer_tax_id: Mapped[str | None] = mapped_column(String(9))
    issuer_address: Mapped[str | None] = mapped_column(String(250))
    issuer_trade_name: Mapped[str | None] = mapped_column(String(120))
    issuer_phone: Mapped[str | None] = mapped_column(String(16))
    issuer_email: Mapped[str | None] = mapped_column(String(254))
    issuer_iban: Mapped[str | None] = mapped_column(String(34))
    recipient_name: Mapped[str | None] = mapped_column(String(120))
    recipient_tax_id: Mapped[str | None] = mapped_column(String(9))
    recipient_address: Mapped[str | None] = mapped_column(String(250))


class QuoteLineRow(Base):
    __tablename__ = "quote_lines"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_quote_lines_tenant_id_id"),
        UniqueConstraint(
            "tenant_id", "quote_version_id", "position", name="uq_quote_lines_position"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "quote_version_id"],
            ["quote_versions.tenant_id", "quote_versions.id"],
            name="fk_quote_lines_quote_version",
            ondelete="CASCADE",
        ),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "price_source IN ('catalog', 'history_median', 'similar_quote', 'manual', 'none')",
            name="price_source",
        ),
        CheckConstraint("(unit_price IS NULL) = (price_source = 'none')", name="priced"),
        CheckConstraint("NOT (is_material AND outside_works)", name="material_in_works"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    quote_version_id: Mapped[UUID]
    position: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(String(1000))
    quantity: Mapped[Decimal] = mapped_column(_QUANTITY)
    unit_price: Mapped[Money | None] = mapped_column(Cents())
    price_source: Mapped[str] = mapped_column(String(16))
    price_source_samples: Mapped[int | None] = mapped_column(Integer)
    # Concepto del catálogo o presupuesto parecido que se cita (RN-06). Sin
    # clave foránea: puede apuntar a dos tablas distintas, que dice la clase.
    price_source_reference_id: Mapped[UUID | None]
    discount_pct: Mapped[Decimal | None] = mapped_column(_PERCENTAGE)
    is_material: Mapped[bool] = mapped_column(Boolean)
    outside_works: Mapped[bool] = mapped_column(Boolean)
    # Migración 0019: la unidad, la mediana completa y la clase de la cita.
    unit: Mapped[str | None] = mapped_column(String(20))
    price_source_min: Mapped[Money | None] = mapped_column(Cents())
    price_source_max: Mapped[Money | None] = mapped_column(Cents())
    price_source_excluded: Mapped[int | None] = mapped_column(Integer)
    price_source_reference_kind: Mapped[str | None] = mapped_column(String(24))
    # La propuesta que el usuario sustituyó a mano (``ReplacedProposal``), con
    # las mismas columnas del origen y el prefijo ``proposed_``.
    proposed_unit_price: Mapped[Money | None] = mapped_column(Cents())
    proposed_price_source: Mapped[str | None] = mapped_column(String(16))
    proposed_price_source_samples: Mapped[int | None] = mapped_column(Integer)
    proposed_price_source_min: Mapped[Money | None] = mapped_column(Cents())
    proposed_price_source_max: Mapped[Money | None] = mapped_column(Cents())
    proposed_price_source_excluded: Mapped[int | None] = mapped_column(Integer)
    proposed_price_source_reference_id: Mapped[UUID | None]
    proposed_price_source_reference_kind: Mapped[str | None] = mapped_column(String(24))


class InvoiceRow(Base):
    """Factura o rectificativa. Las columnas de importe son copia de lo que calcula el dominio."""

    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_invoices_tenant_id_id"),
        # RN-F-01: un número por cuenta, serie y año. Los borradores no tienen
        # número y los NULL no chocan entre sí.
        UniqueConstraint("tenant_id", "series", "issue_year", "number", name="uq_invoices_number"),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name="fk_invoices_customer",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "quote_version_id"],
            ["quote_versions.tenant_id", "quote_versions.id"],
            name="fk_invoices_quote_version",
        ),
        Index("ix_invoices_tenant_id_customer_id", "tenant_id", "customer_id"),
        Index("ix_invoices_tenant_id_quote_version_id", "tenant_id", "quote_version_id"),
        # Consultas del agente por fecha de emisión (migración 0018).
        Index("ix_invoices_tenant_id_issue_date", "tenant_id", "issue_date"),
        CheckConstraint("status IN ('draft', 'issued')", name="status"),
        CheckConstraint(
            "invoice_type IN ('F1', 'F2', 'F3', 'R1', 'R2', 'R3', 'R4', 'R5')", name="invoice_type"
        ),
        CheckConstraint(
            "(invoice_type LIKE 'R%') = (correction_type IS NOT NULL) "
            "AND (correction_type IS NULL) = (correction_reason IS NULL) "
            "AND (correction_type IS NULL OR correction_type IN ('substitution', 'difference'))",
            name="correction",
        ),
        CheckConstraint(
            "phase_type IS NULL OR phase_type IN ('full', 'advance', 'progress', 'final')",
            name="phase_type",
        ),
        CheckConstraint("operation_class IN ('S1', 'S2', 'N1', 'N2')", name="operation_class"),
        CheckConstraint(
            "(operation_class = 'S1') = (tax_rate IS NOT NULL) "
            "AND (tax_rate IS NULL OR tax_rate IN (21, 10, 4))",
            name="tax_rate",
        ),
        CheckConstraint(
            f"recipient_type IS NULL OR recipient_type IN {_RECIPIENT_TYPES}",
            name="recipient_type",
        ),
        # RN-F-13: el borrador que sale de un presupuesto toma el destinatario y
        # la vivienda de su versión, que los copia al emitir; una emitida los
        # lleva siempre, y la vivienda solo falta si el destinatario es empresa.
        # El de una rectificativa guarda los de la factura que corrige (0023).
        CheckConstraint(
            "(status = 'draft' AND (quote_version_id IS NULL OR correction_type IS NOT NULL "
            "OR (recipient_type IS NULL AND dwelling_over_two_years IS NULL))) "
            "OR (status = 'issued' AND recipient_type IS NOT NULL "
            "AND (recipient_type = 'business' OR dwelling_over_two_years IS NOT NULL))",
            name="works_recipient",
        ),
        CheckConstraint("(guarantee_pct IS NULL) = (guarantee_due_date IS NULL)", name="guarantee"),
        # Defensa en profundidad (ADR-009): los importes los calcula el dominio
        # con Decimal; la base de datos solo comprueba que cuadran entre sí.
        CheckConstraint(
            "total_amount = base_total + tax_total "
            "AND amount_due = total_amount - withholding_amount - guarantee_amount",
            name="amounts",
        ),
        # Un borrador no tiene número, fecha de expedición ni partes; una
        # emitida lo tiene todo (RF-FA-02, RN-F-06).
        CheckConstraint(
            "(status = 'draft' AND number IS NULL AND issue_year IS NULL "
            "AND issue_date IS NULL AND issued_at IS NULL "
            "AND issuer_name IS NULL AND issuer_tax_id IS NULL AND issuer_address IS NULL "
            "AND recipient_name IS NULL AND recipient_tax_id IS NULL "
            "AND recipient_address IS NULL) "
            "OR (status = 'issued' AND number >= 1 AND issue_date IS NOT NULL "
            "AND issue_year = EXTRACT(YEAR FROM issue_date) AND issued_at IS NOT NULL "
            "AND issuer_name IS NOT NULL AND issuer_tax_id IS NOT NULL "
            "AND issuer_address IS NOT NULL AND recipient_name IS NOT NULL "
            "AND recipient_tax_id IS NOT NULL AND recipient_address IS NOT NULL)",
            name="issued_fields",
        ),
        CheckConstraint(
            "status = 'issued' OR num_nonnulls(issuer_trade_name, issuer_phone, "
            "issuer_email, issuer_iban) = 0",
            name="issuer_contact",
        ),
        CheckConstraint("lock_version >= 0", name="lock_version"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    customer_id: Mapped[UUID]
    quote_version_id: Mapped[UUID | None]
    status: Mapped[str] = mapped_column(String(8))
    invoice_type: Mapped[str] = mapped_column(String(2))
    correction_type: Mapped[str | None] = mapped_column(String(16))
    correction_reason: Mapped[str | None] = mapped_column(String(500))
    phase_type: Mapped[str | None] = mapped_column(String(16))
    series: Mapped[str] = mapped_column(String(10))
    issue_year: Mapped[int | None] = mapped_column(Integer)
    number: Mapped[int | None] = mapped_column(Integer)
    issue_date: Mapped[date | None] = mapped_column(Date)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    operation_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    description: Mapped[str | None] = mapped_column(String(500))
    regime_key: Mapped[str] = mapped_column(String(2))
    operation_class: Mapped[str] = mapped_column(String(2))
    tax_rate: Mapped[int | None] = mapped_column(SmallInteger)
    exemption_cause: Mapped[str | None] = mapped_column(String(2))
    recipient_type: Mapped[str | None] = mapped_column(String(16))
    dwelling_over_two_years: Mapped[bool | None] = mapped_column(Boolean)
    gross_amount: Mapped[Money | None] = mapped_column(Cents())
    withholding_pct: Mapped[Decimal | None] = mapped_column(_PERCENTAGE)
    guarantee_pct: Mapped[Decimal | None] = mapped_column(_PERCENTAGE)
    guarantee_due_date: Mapped[date | None] = mapped_column(Date)
    base_total: Mapped[Money] = mapped_column(Cents())
    tax_total: Mapped[Money] = mapped_column(Cents())
    total_amount: Mapped[Money] = mapped_column(Cents())
    withholding_amount: Mapped[Money] = mapped_column(Cents())
    guarantee_amount: Mapped[Money] = mapped_column(Cents())
    amount_due: Mapped[Money] = mapped_column(Cents())
    issuer_name: Mapped[str | None] = mapped_column(String(120))
    issuer_tax_id: Mapped[str | None] = mapped_column(String(9))
    issuer_address: Mapped[str | None] = mapped_column(String(250))
    recipient_name: Mapped[str | None] = mapped_column(String(120))
    recipient_tax_id: Mapped[str | None] = mapped_column(String(9))
    recipient_address: Mapped[str | None] = mapped_column(String(250))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lock_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Migración 0021 (D11): contacto y cobro del emisor, copiados al emitir.
    issuer_trade_name: Mapped[str | None] = mapped_column(String(120))
    issuer_phone: Mapped[str | None] = mapped_column(String(16))
    issuer_email: Mapped[str | None] = mapped_column(String(254))
    issuer_iban: Mapped[str | None] = mapped_column(String(34))


class InvoiceLineRow(Base):
    __tablename__ = "invoice_lines"
    __table_args__ = (
        UniqueConstraint("tenant_id", "invoice_id", "position", name="uq_invoice_lines_position"),
        ForeignKeyConstraint(
            ["tenant_id", "invoice_id"],
            ["invoices.tenant_id", "invoices.id"],
            name="fk_invoice_lines_invoice",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "quote_line_id"],
            ["quote_lines.tenant_id", "quote_lines.id"],
            name="fk_invoice_lines_quote_line",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "prior_invoice_id"],
            ["invoices.tenant_id", "invoices.id"],
            name="fk_invoice_lines_prior_invoice",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "rectified_invoice_id", "rectified_position"],
            ["invoice_lines.tenant_id", "invoice_lines.invoice_id", "invoice_lines.position"],
            name="fk_invoice_lines_rectified",
        ),
        Index(
            "ix_invoice_lines_rectified",
            "tenant_id",
            "rectified_invoice_id",
            "rectified_position",
            postgresql_where=text("rectified_invoice_id IS NOT NULL"),
        ),
        Index("ix_invoice_lines_tenant_id_quote_line_id", "tenant_id", "quote_line_id"),
        Index("ix_invoice_lines_tenant_id_prior_invoice_id", "tenant_id", "prior_invoice_id"),
        Index(
            "ix_invoice_lines_description_search",
            text(_LINE_SEARCH_VECTOR),
            postgresql_using="gin",
        ),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("NOT (is_material AND outside_works)", name="material_in_works"),
        CheckConstraint(
            "origin IS NULL OR origin IN ('quote', 'additional', 'prior_invoice')", name="origin"
        ),
        CheckConstraint(
            "(origin IS NOT DISTINCT FROM 'quote') = (quote_line_id IS NOT NULL) "
            "AND (origin IS NOT DISTINCT FROM 'prior_invoice') = (prior_invoice_id IS NOT NULL)",
            name="origin_reference",
        ),
        CheckConstraint(
            "unit IS NULL OR (char_length(unit) BETWEEN 1 AND 20 "
            "AND unit = btrim(unit) AND unit !~ '[[:cntrl:]]')",
            name="unit",
        ),
        # La línea que corrige una rectificativa por diferencias (migración 0023).
        CheckConstraint(
            "(rectified_invoice_id IS NULL) = (rectified_position IS NULL) "
            "AND (rectified_invoice_id IS NULL OR origin IS NULL)",
            name="rectified",
        ),
        # La cantidad con la que queda la línea corregida (migración 0025).
        CheckConstraint(
            "corrected_quantity IS NULL "
            "OR (rectified_invoice_id IS NOT NULL AND corrected_quantity >= 0)",
            name="corrected_quantity",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    invoice_id: Mapped[UUID]
    position: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(String(1000))
    quantity: Mapped[Decimal] = mapped_column(_QUANTITY)
    unit_price: Mapped[Money] = mapped_column(Cents())
    discount_pct: Mapped[Decimal | None] = mapped_column(_PERCENTAGE)
    is_material: Mapped[bool] = mapped_column(Boolean)
    outside_works: Mapped[bool] = mapped_column(Boolean)
    origin: Mapped[str | None] = mapped_column(String(16))
    quote_line_id: Mapped[UUID | None]
    prior_invoice_id: Mapped[UUID | None]
    unit: Mapped[str | None] = mapped_column(String(20))
    rectified_invoice_id: Mapped[UUID | None]
    rectified_position: Mapped[int | None] = mapped_column(Integer)
    corrected_quantity: Mapped[Decimal | None] = mapped_column(_QUANTITY)


class InvoiceCorrectionRow(Base):
    """Cada factura que rectifica una rectificativa (RN-F-03)."""

    __tablename__ = "invoice_corrections"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "corrective_invoice_id", "position", name="uq_invoice_corrections_position"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "corrective_invoice_id"],
            ["invoices.tenant_id", "invoices.id"],
            name="fk_invoice_corrections_corrective",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "rectified_invoice_id"],
            ["invoices.tenant_id", "invoices.id"],
            name="fk_invoice_corrections_rectified",
        ),
        Index(
            "ix_invoice_corrections_tenant_id_rectified_invoice_id",
            "tenant_id",
            "rectified_invoice_id",
        ),
        CheckConstraint("(rectified_base IS NULL) = (rectified_tax IS NULL)", name="rectified"),
        CheckConstraint("corrective_invoice_id <> rectified_invoice_id", name="not_itself"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    corrective_invoice_id: Mapped[UUID] = mapped_column(primary_key=True)
    rectified_invoice_id: Mapped[UUID] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    rectified_base: Mapped[Money | None] = mapped_column(Cents())
    rectified_tax: Mapped[Money | None] = mapped_column(Cents())


class SeriesCounterRow(Base):
    """Contador por cuenta, serie y año; se bloquea con FOR UPDATE al emitir (RN-F-01)."""

    __tablename__ = "series_counters"
    __table_args__ = (
        CheckConstraint("last_number >= 0", name="last_number"),
        CheckConstraint("(last_number = 0) = (last_issue_date IS NULL)", name="last_issue_date"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    series: Mapped[str] = mapped_column(String(10), primary_key=True)
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_number: Mapped[int] = mapped_column(Integer)
    last_issue_date: Mapped[date | None] = mapped_column(Date)


class BillingRecordRow(Base):
    """Registro de facturación (RN-F-07). Contenido y huella tal como los produce el dominio."""

    __tablename__ = "billing_records"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_billing_records_tenant_id_id"),
        # Una sola cadena por cuenta: dos registros no pueden seguir al mismo, y
        # solo uno puede ser el primero (con NULLS NOT DISTINCT, NULL cuenta como
        # un valor más).
        UniqueConstraint(
            "tenant_id",
            "previous_record_id",
            name="uq_billing_records_previous",
            postgresql_nulls_not_distinct=True,
        ),
        ForeignKeyConstraint(
            ["tenant_id", "invoice_id"],
            ["invoices.tenant_id", "invoices.id"],
            name="fk_billing_records_invoice",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "previous_record_id"],
            ["billing_records.tenant_id", "billing_records.id"],
            name="fk_billing_records_previous",
        ),
        Index("ix_billing_records_tenant_id_invoice_id", "tenant_id", "invoice_id"),
        # RN-F-07: un solo alta por factura; las demás altas son subsanaciones
        # (is_correction, «Subsanacion» de la AEAT).
        Index(
            "uq_billing_records_registration",
            "tenant_id",
            "invoice_id",
            unique=True,
            postgresql_where=text("record_type = 'registration' AND NOT is_correction"),
        ),
        CheckConstraint("record_type IN ('registration', 'cancellation')", name="record_type"),
        CheckConstraint(
            "submission_status IN ('pending', 'accepted', 'accepted_with_errors', 'rejected')",
            name="submission_status",
        ),
        CheckConstraint("hash ~ '^[0-9A-F]{64}$'", name="hash_format"),
        CheckConstraint(
            "(is_first AND previous_record_id IS NULL AND prev_issuer_tax_id IS NULL "
            "AND prev_series_number IS NULL AND prev_issue_date IS NULL AND prev_hash IS NULL) "
            "OR (NOT is_first AND previous_record_id IS NOT NULL "
            "AND prev_issuer_tax_id IS NOT NULL AND prev_series_number IS NOT NULL "
            "AND prev_issue_date IS NOT NULL AND prev_hash IS NOT NULL)",
            name="chain_link",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    invoice_id: Mapped[UUID]
    # Registro anterior de la cadena: lo comprueba el trigger de enlace al insertar.
    previous_record_id: Mapped[UUID | None]
    record_type: Mapped[str] = mapped_column(String(16))
    is_correction: Mapped[bool] = mapped_column(Boolean)
    prior_rejection: Mapped[bool] = mapped_column(Boolean)
    issuer_tax_id: Mapped[str] = mapped_column(String(9))
    series_number: Mapped[str] = mapped_column(String(60))
    issue_date: Mapped[date] = mapped_column(Date)
    is_first: Mapped[bool] = mapped_column(Boolean)
    prev_issuer_tax_id: Mapped[str | None] = mapped_column(String(9))
    prev_series_number: Mapped[str | None] = mapped_column(String(60))
    prev_issue_date: Mapped[date | None] = mapped_column(Date)
    prev_hash: Mapped[str | None] = mapped_column(String(64))
    system_name: Mapped[str] = mapped_column(String(30))
    system_id: Mapped[str] = mapped_column(String(2))
    system_version: Mapped[str] = mapped_column(String(50))
    installation_number: Mapped[str] = mapped_column(String(100))
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    external_ref: Mapped[str | None] = mapped_column(String(60))
    # Texto, no JSONB: JSONB reordena las claves y quita espacios, y el
    # contenido tiene que conservarse tal como se calculó la huella.
    canonical_json: Mapped[str] = mapped_column(Text)
    hash: Mapped[str] = mapped_column(String(64))
    # Columnas de envío: las únicas que el trigger deja cambiar (Bloque 12).
    submission_status: Mapped[str] = mapped_column(String(24))
    error_code: Mapped[str | None] = mapped_column(String(20))
    error_description: Mapped[str | None] = mapped_column(String(1500))
    submission_csv: Mapped[str | None] = mapped_column(String(100))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_with_incident: Mapped[bool] = mapped_column(Boolean)


class BillingChainHeadRow(Base):
    """Cabeza de la cadena de la cuenta: solo el enlace al último registro (RN-F-07)."""

    __tablename__ = "billing_chain_heads"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "last_record_id"],
            ["billing_records.tenant_id", "billing_records.id"],
            name="fk_billing_chain_heads_last_record",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    last_record_id: Mapped[UUID | None]


class PaymentRow(Base):
    """Movimiento de una factura: cobro o devolución, de solo inserción (RF-FA-08, ADR-037)."""

    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_payments_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "invoice_id"],
            ["invoices.tenant_id", "invoices.id"],
            name="fk_payments_invoice",
        ),
        Index("ix_payments_tenant_id_invoice_id", "tenant_id", "invoice_id"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "method IN ('cash', 'card', 'transfer', 'bizum', 'cheque', 'deposit')", name="method"
        ),
        CheckConstraint("kind IN ('payment', 'refund')", name="kind"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    invoice_id: Mapped[UUID]
    amount: Mapped[Money] = mapped_column(Cents())
    paid_at: Mapped[date] = mapped_column(Date)
    method: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kind: Mapped[str] = mapped_column(String(8), server_default=text("'payment'"))


class PaymentVoidRow(Base):
    """Anulación de un movimiento mal anotado: una, y sin vuelta atrás (ADR-037)."""

    __tablename__ = "payment_voids"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["payments.tenant_id", "payments.id"],
            name="fk_payment_voids_payment",
        ),
    )

    payment_id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    # Sin la cuenta: en la demostración actúa el usuario de la cuenta padre (KZA02).
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    voided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# ------------------------------------------------------------ ingesta e histórico
#
# Migración 0005 (ADR-017). Las mismas reglas que en facturación: tenant_id con
# RLS, claves foráneas compuestas y céntimos en INTEGER. Los CHECK con los
# invariantes de SourceDocument y los triggers de solo lectura (KZF08) están en
# la migración, que es la que los crea; aquí van las columnas, las claves y los
# índices que compara test_migrations.py. Los textos impresos admiten
# MAX_TEXT_LENGTH (1000) del dominio de documentos, y el NIF impreso, 20. El
# asunto del histórico (migración 0014), MAX_SUBJECT_LENGTH (200).

_PRINTED_TEXT = String(1000)
_PRINTED_TAX_ID = String(20)
_SUBJECT = String(200)


class SourceDocumentRow(Base):
    """Documento importado (``SourceDocument``). El fichero lo guarda ``FileStoragePort``.

    La clave del fichero no se guarda: se deriva de la cuenta y del id del
    documento, así que ninguna fila puede apuntar al fichero de otra cuenta ni
    a una ruta elegida por el usuario.
    """

    __tablename__ = "source_documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_source_documents_tenant_id_id"),
        # RF-IN-07: un mismo PDF una sola vez por cuenta; en otra cuenta, sí.
        UniqueConstraint(
            "tenant_id", "content_hash", name="uq_source_documents_tenant_id_content_hash"
        ),
        # La extracción vigente es de este documento y de su clase. use_alter:
        # extractions también apunta aquí, y la migración la añade después.
        ForeignKeyConstraint(
            ["tenant_id", "id", "current_extraction_id", "kind"],
            [
                "extractions.tenant_id",
                "extractions.source_document_id",
                "extractions.id",
                "extractions.kind",
            ],
            name="fk_source_documents_current_extraction",
            use_alter=True,
        ),
        # Listado de la ingesta, del más reciente al más antiguo y por páginas
        # con cursor (migración 0010).
        Index("ix_source_documents_tenant_id_uploaded_at", "tenant_id", "uploaded_at", "id"),
        # Posible duplicado (RF-IN-05, migración 0031): de la misma cuenta.
        ForeignKeyConstraint(
            ["tenant_id", "duplicate_of"],
            ["source_documents.tenant_id", "source_documents.id"],
            name="fk_source_documents_duplicate_of",
            ondelete="SET NULL (duplicate_of)",
        ),
        Index(
            "ix_source_documents_tenant_id_duplicate_key",
            "tenant_id",
            "duplicate_key",
            postgresql_where=text("duplicate_key IS NOT NULL"),
        ),
        Index(
            "ix_source_documents_tenant_id_duplicate_of",
            "tenant_id",
            "duplicate_of",
            postgresql_where=text("duplicate_of IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    filename: Mapped[str] = mapped_column(String(255))
    content_hash: Mapped[str] = mapped_column(CHAR(64))
    status: Mapped[str] = mapped_column(String(16))
    # pdf, scan o photo (migración 0029).
    origin: Mapped[str] = mapped_column(String(8))
    kind: Mapped[str | None] = mapped_column(String(20))
    # La clase la eligió el usuario, y si no, qué duda hay del emisor (RN-14, migración 0030).
    kind_chosen: Mapped[bool] = mapped_column(server_default=text("false"))
    issuer_doubt: Mapped[str | None] = mapped_column(String(32))
    # sha256 de emisor, número y fecha, y el otro documento que los tiene iguales.
    duplicate_key: Mapped[str | None] = mapped_column(CHAR(64))
    duplicate_of: Mapped[UUID | None]
    text_source: Mapped[str | None] = mapped_column(String(16))
    discarded_as: Mapped[str | None] = mapped_column(String(32))
    failure: Mapped[str | None] = mapped_column(String(32))
    suspicious_content: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_extraction_id: Mapped[UUID | None]


class ExtractionRow(Base):
    """Una extracción: la del modelo o una corrección. Solo se inserta (RF-IN-06)."""

    __tablename__ = "extractions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_extractions_tenant_id_id"),
        UniqueConstraint(
            "tenant_id", "source_document_id", "id", "kind", name="uq_extractions_document"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "source_document_id"],
            ["source_documents.tenant_id", "source_documents.id"],
            name="fk_extractions_source_document",
            ondelete="CASCADE",
        ),
        # La extracción del modelo es una por documento: la que mide RNF-06.
        Index(
            "uq_extractions_model",
            "tenant_id",
            "source_document_id",
            unique=True,
            postgresql_where=text("origin = 'model'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    source_document_id: Mapped[UUID]
    origin: Mapped[str] = mapped_column(String(8))
    kind: Mapped[str] = mapped_column(String(20))
    # Cuántos campos tiene: el trigger comprueba al confirmar que no se añade
    # ninguno más tarde.
    field_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ExtractionFieldRow(Base):
    """Un campo de una extracción, con la ruta de ``Extraction.fields``.

    ``value`` es el texto canónico (importe con dos decimales y punto, fecha
    ISO, ``true`` o ``false``), o None si el documento no lo trae.
    """

    __tablename__ = "extraction_fields"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "extraction_id"],
            ["extractions.tenant_id", "extractions.id"],
            name="fk_extraction_fields_extraction",
            ondelete="CASCADE",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    extraction_id: Mapped[UUID] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str | None] = mapped_column(String(1000))
    confidence: Mapped[str] = mapped_column(String(8))
    page: Mapped[int | None] = mapped_column(Integer)
    x0: Mapped[int | None] = mapped_column(Integer)
    top: Mapped[int | None] = mapped_column(Integer)
    x1: Mapped[int | None] = mapped_column(Integer)
    bottom: Mapped[int | None] = mapped_column(Integer)


def _historical_header_args(
    table: str,
) -> tuple[UniqueConstraint | ForeignKeyConstraint | Index, ...]:
    return (
        UniqueConstraint("tenant_id", "id", name=f"uq_{table}_tenant_id_id"),
        # Destino de la clave de ``chunks`` (migración 0015): con el cliente en
        # la clave, una fusión de clientes lo actualiza también en sus fragmentos.
        UniqueConstraint(
            "tenant_id", "id", "customer_id", name=f"uq_{table}_tenant_id_id_customer_id"
        ),
        # ADR-017: un histórico por documento.
        UniqueConstraint("tenant_id", "source_document_id", name=f"uq_{table}_source_document"),
        ForeignKeyConstraint(
            ["tenant_id", "source_document_id"],
            ["source_documents.tenant_id", "source_documents.id"],
            name=f"fk_{table}_source_document",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name=f"fk_{table}_customer",
        ),
        Index(f"ix_{table}_tenant_id_customer_id", "tenant_id", "customer_id"),
        # Consultas del agente por fecha de emisión (migración 0018).
        Index(f"ix_{table}_tenant_id_issue_date", "tenant_id", "issue_date"),
    )


class _HistoricalHeaderColumns:
    """Columnas comunes de una factura y un presupuesto del histórico (RF-IN-09).

    Ninguna serie, contador ni enlace con ``billing_records`` (RN-F-08). Base,
    cuota y totales del dominio se derivan de ``historical_vat_rows``.
    """

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    source_document_id: Mapped[UUID]
    customer_id: Mapped[UUID]
    number: Mapped[str] = mapped_column(_PRINTED_TEXT)
    issue_date: Mapped[date] = mapped_column(Date)
    issuer_name: Mapped[str | None] = mapped_column(_PRINTED_TEXT)
    issuer_tax_id: Mapped[str | None] = mapped_column(_PRINTED_TAX_ID)
    issuer_address: Mapped[str | None] = mapped_column(_PRINTED_TEXT)
    customer_name: Mapped[str] = mapped_column(_PRINTED_TEXT)
    customer_tax_id: Mapped[str | None] = mapped_column(_PRINTED_TAX_ID)
    customer_address: Mapped[str | None] = mapped_column(_PRINTED_TEXT)
    reverse_charge: Mapped[bool] = mapped_column(Boolean)
    withholding_rate: Mapped[Decimal | None] = mapped_column(_PERCENTAGE)
    withholding_amount: Mapped[Money | None] = mapped_column(Cents())
    guarantee_rate: Mapped[Decimal | None] = mapped_column(_PERCENTAGE)
    guarantee_amount: Mapped[Money | None] = mapped_column(Cents())
    printed_total: Mapped[Money] = mapped_column(Cents())
    printed_amount_due: Mapped[Money | None] = mapped_column(Cents())
    # Asunto del trabajo (ADR-017, 01/12/2026); lo indexa la búsqueda (ADR-007).
    subject: Mapped[str | None] = mapped_column(_SUBJECT)
    # El trigger comprueba al confirmar que no hay ni más ni menos filas.
    line_count: Mapped[int] = mapped_column(Integer)
    vat_row_count: Mapped[int] = mapped_column(Integer)
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class HistoricalInvoiceRow(_HistoricalHeaderColumns, Base):
    __tablename__ = "historical_invoices"
    __table_args__ = _historical_header_args("historical_invoices")

    due_date: Mapped[date | None] = mapped_column(Date)


class HistoricalQuoteRow(_HistoricalHeaderColumns, Base):
    __tablename__ = "historical_quotes"
    __table_args__ = _historical_header_args("historical_quotes")

    valid_until: Mapped[date | None] = mapped_column(Date)


def _historical_child_args(
    table: str, *unique: str
) -> tuple[UniqueConstraint | ForeignKeyConstraint | Index, ...]:
    parents = ("tenant_id", "historical_invoice_id", "historical_quote_id")
    by_rate = (
        (
            UniqueConstraint(
                *parents, *unique, name=f"uq_{table}_rate", postgresql_nulls_not_distinct=True
            ),
        )
        if unique
        else ()
    )
    return (
        UniqueConstraint(
            *parents, "position", name=f"uq_{table}_position", postgresql_nulls_not_distinct=True
        ),
        *by_rate,
        ForeignKeyConstraint(
            ["tenant_id", "historical_invoice_id"],
            ["historical_invoices.tenant_id", "historical_invoices.id"],
            name=f"fk_{table}_invoice",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "historical_quote_id"],
            ["historical_quotes.tenant_id", "historical_quotes.id"],
            name=f"fk_{table}_quote",
            ondelete="CASCADE",
        ),
        # La restricción única empieza por la factura: el presupuesto necesita
        # su índice para buscar y para borrar en cascada.
        Index(f"ix_{table}_tenant_id_historical_quote_id", "tenant_id", "historical_quote_id"),
    )


class _HistoricalChildColumns:
    """De una factura o de un presupuesto del histórico, nunca de los dos."""

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    historical_invoice_id: Mapped[UUID | None]
    historical_quote_id: Mapped[UUID | None]
    position: Mapped[int] = mapped_column(Integer)


class HistoricalVatRowRow(_HistoricalChildColumns, Base):
    """Fila del desglose de IVA impreso; ``rate`` None con inversión del sujeto pasivo."""

    __tablename__ = "historical_vat_rows"
    __table_args__ = _historical_child_args("historical_vat_rows", "rate")

    rate: Mapped[Decimal | None] = mapped_column(_PERCENTAGE)
    base: Mapped[Money] = mapped_column(Cents())
    tax: Mapped[Money] = mapped_column(Cents())


class HistoricalLineRow(_HistoricalChildColumns, Base):
    __tablename__ = "historical_lines"
    __table_args__ = (
        *_historical_child_args("historical_lines"),
        Index(
            "ix_historical_lines_description_search",
            text(_LINE_SEARCH_VECTOR),
            postgresql_using="gin",
        ),
    )

    description: Mapped[str] = mapped_column(_PRINTED_TEXT)
    quantity: Mapped[Decimal | None] = mapped_column(_QUANTITY)
    unit: Mapped[str | None] = mapped_column(_PRINTED_TEXT)
    unit_price: Mapped[Money | None] = mapped_column(Cents())
    discount: Mapped[Decimal | None] = mapped_column(_PERCENTAGE)
    amount: Mapped[Money] = mapped_column(Cents())
    vat_rate: Mapped[Decimal | None] = mapped_column(_PERCENTAGE)


# ------------------------------------------------------------------ compras
#
# Compras a proveedores (migración 0028, ADR-036), aparte de las ventas: ninguna
# consulta de lo facturado, del precio habitual ni de la búsqueda las lee
# (RN-14). De solo lectura como el histórico, con sus triggers (``KZC01``);
# al excluir el documento fuente las borrará el caso de uso (RN-08, fase 4).


class SupplierRow(Base):
    """Proveedor (``Supplier``), aparte de ``customers``: el mismo NIF puede estar en las dos."""

    __tablename__ = "suppliers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_suppliers_tenant_id_id"),
        UniqueConstraint("tenant_id", "tax_id", name="uq_suppliers_tenant_id_tax_id"),
        CheckConstraint("name = btrim(name) AND name <> ''", name="name_not_blank"),
        # A diferencia de un cliente, el NIF puede ser extranjero (RF-CM-02).
        CheckConstraint(
            "(tax_id IS NULL AND tax_id_type IS NULL AND tax_id_country IS NULL) "
            "OR (tax_id IS NOT NULL AND tax_id ~ '^[A-Z0-9]{1,20}$' AND ("
            "(tax_id_type = 'nif' AND tax_id_country = 'ES' AND length(tax_id) = 9) "
            "OR (tax_id_type = 'nif_iva' AND tax_id_country ~ '^[A-Z]{2}$' "
            "AND tax_id_country <> 'ES') "
            "OR (tax_id_type = 'otro' AND tax_id_country IS NULL)))",
            name="tax_id",
        ),
        CheckConstraint("lock_version >= 0", name="lock_version"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str] = mapped_column(String(120))
    tax_id: Mapped[str | None] = mapped_column(_PRINTED_TAX_ID)
    tax_id_type: Mapped[str | None] = mapped_column(String(8))
    tax_id_country: Mapped[str | None] = mapped_column(String(2))
    address: Mapped[str | None] = mapped_column(String(250))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lock_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))


# Como ``ix_customers_name_trgm``: la clase de operadores la pone la migración.
Index("ix_suppliers_name_trgm", func.customer_name_key(SupplierRow.name), postgresql_using="gin")


class FormerPartyDataRow(Base):
    """Un dato que un cliente, un proveedor o el profesional ya no tiene registrado (S10-54)."""

    __tablename__ = "former_party_data"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name="fk_former_party_data_customer",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "supplier_id"],
            ["suppliers.tenant_id", "suppliers.id"],
            name="fk_former_party_data_supplier",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["professional_id"],
            ["professional.tenant_id"],
            name="fk_former_party_data_professional",
            ondelete="CASCADE",
        ),
        Index(
            "uq_former_party_data_customer",
            "tenant_id",
            "customer_id",
            "kind",
            "value",
            unique=True,
            postgresql_where=text("customer_id IS NOT NULL"),
        ),
        Index(
            "uq_former_party_data_supplier",
            "tenant_id",
            "supplier_id",
            "kind",
            "value",
            unique=True,
            postgresql_where=text("supplier_id IS NOT NULL"),
        ),
        Index(
            "uq_former_party_data_professional",
            "tenant_id",
            "professional_id",
            "kind",
            "value",
            unique=True,
            postgresql_where=text("professional_id IS NOT NULL"),
        ),
        CheckConstraint(
            "num_nonnulls(customer_id, supplier_id, professional_id) = 1", name="owner"
        ),
        # La ficha del profesional es la de su cuenta: una por cuenta, con su mismo id.
        CheckConstraint("professional_id = tenant_id", name="professional"),
        CheckConstraint(
            "kind IN ('name', 'tax_id', 'address') OR "
            "(professional_id IS NOT NULL AND kind IN ('phone', 'email', 'iban'))",
            name="kind",
        ),
        CheckConstraint("value = btrim(value) AND value <> ''", name="value"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    customer_id: Mapped[UUID | None] = mapped_column()
    supplier_id: Mapped[UUID | None] = mapped_column()
    professional_id: Mapped[UUID | None] = mapped_column()
    kind: Mapped[str] = mapped_column(String(8))
    value: Mapped[str] = mapped_column(String(254))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class PurchaseDocumentRow(Base):
    """Compra (``PurchaseDocument``). Base y cuota se derivan de ``purchase_vat_rows``."""

    __tablename__ = "purchase_documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_purchase_documents_tenant_id_id"),
        UniqueConstraint(
            "tenant_id", "source_document_id", name="uq_purchase_documents_source_document"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "source_document_id"],
            ["source_documents.tenant_id", "source_documents.id"],
            name="fk_purchase_documents_source_document",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "supplier_id"],
            ["suppliers.tenant_id", "suppliers.id"],
            name="fk_purchase_documents_supplier",
        ),
        CheckConstraint("kind IN ('invoice', 'delivery_note', 'offer')", name="kind"),
        CheckConstraint("line_count >= 1 AND vat_row_count >= 0", name="row_counts"),
        CheckConstraint(
            "kind <> 'invoice' "
            "OR (number IS NOT NULL AND printed_total IS NOT NULL AND vat_row_count >= 1)",
            name="invoice_complete",
        ),
        # El listado por páginas, con proveedor y sin él (migración 0031).
        Index(
            "ix_purchase_documents_tenant_id_supplier_id",
            "tenant_id",
            "supplier_id",
            "issue_date",
            "id",
        ),
        Index("ix_purchase_documents_tenant_id_issue_date", "tenant_id", "issue_date", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    source_document_id: Mapped[UUID]
    supplier_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(String(16))
    number: Mapped[str | None] = mapped_column(_PRINTED_TEXT)
    issue_date: Mapped[date] = mapped_column(Date)
    withholding_amount: Mapped[Money | None] = mapped_column(Cents())
    printed_total: Mapped[Money | None] = mapped_column(Cents())
    # El trigger comprueba al confirmar que no hay ni más ni menos filas.
    line_count: Mapped[int] = mapped_column(Integer)
    vat_row_count: Mapped[int] = mapped_column(Integer)
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _purchase_child_args(
    table: str,
) -> tuple[UniqueConstraint | ForeignKeyConstraint | CheckConstraint, ...]:
    return (
        UniqueConstraint(
            "tenant_id", "purchase_document_id", "position", name=f"uq_{table}_position"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "purchase_document_id"],
            ["purchase_documents.tenant_id", "purchase_documents.id"],
            name=f"fk_{table}_purchase_document",
            ondelete="CASCADE",
        ),
        CheckConstraint("position >= 0", name="position"),
    )


class PurchaseLineRow(Base):
    """Línea de una compra; precio e importe pueden faltar (un albarán sin valorar)."""

    __tablename__ = "purchase_lines"
    __table_args__ = (
        *_purchase_child_args("purchase_lines"),
        CheckConstraint("quantity IS NULL OR quantity > 0", name="quantity"),
        CheckConstraint(
            "(discount IS NULL OR discount BETWEEN 0 AND 100) "
            "AND (vat_rate IS NULL OR vat_rate BETWEEN 0 AND 100)",
            name="percentages",
        ),
        # Precio de coste (RF-CM-04): por las palabras del concepto, como el
        # precio habitual, o por la referencia exacta del artículo.
        Index(
            "ix_purchase_lines_description_search",
            text(_LINE_SEARCH_VECTOR),
            postgresql_using="gin",
        ),
        Index(
            "ix_purchase_lines_tenant_id_item_reference",
            "tenant_id",
            "item_reference",
            postgresql_where=text("item_reference IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    purchase_document_id: Mapped[UUID]
    position: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(_PRINTED_TEXT)
    item_reference: Mapped[str | None] = mapped_column(_PRINTED_TEXT)
    quantity: Mapped[Decimal | None] = mapped_column(_QUANTITY)
    unit: Mapped[str | None] = mapped_column(_PRINTED_TEXT)
    # Hasta cuatro decimales: un proveedor imprime 0,1234 €/m (R9b-04).
    unit_price: Mapped[UnitPrice | None] = mapped_column(Price())
    discount: Mapped[Decimal | None] = mapped_column(_PERCENTAGE)
    amount: Mapped[Money | None] = mapped_column(Cents())
    vat_rate: Mapped[Decimal | None] = mapped_column(_PERCENTAGE)


class PurchaseVatRowRow(Base):
    """Fila del desglose de IVA de una compra; ``rate`` None con inversión del sujeto pasivo."""

    __tablename__ = "purchase_vat_rows"
    __table_args__ = (
        *_purchase_child_args("purchase_vat_rows"),
        UniqueConstraint(
            "tenant_id",
            "purchase_document_id",
            "rate",
            name="uq_purchase_vat_rows_rate",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("rate IS NULL OR rate BETWEEN 0 AND 100", name="rate"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    purchase_document_id: Mapped[UUID]
    position: Mapped[int] = mapped_column(Integer)
    rate: Mapped[Decimal | None] = mapped_column(_PERCENTAGE)
    base: Mapped[Money] = mapped_column(Cents())
    tax: Mapped[Money] = mapped_column(Cents())


# ------------------------------------------------------------------ búsqueda
#
# Búsqueda híbrida (migración 0015, ADR-007 con los ajustes del 01/12/2026).
# Solo se indexa el histórico aprobado; excluir el documento borra su histórico
# y, en cascada, sus fragmentos y vectores en la misma transacción (RN-08).

# Configuración de búsqueda de texto: ``spanish`` con ``unaccent`` delante de
# ``spanish_stem``. Tal como la muestra PostgreSQL con ``public`` en la ruta,
# para que Alembic compare la columna generada sin falsos avisos.
_SEARCH_VECTOR = "to_tsvector('kapataz_es'::regconfig, content)"


class ChunkRow(Base):
    """Fragmento de un documento del histórico: el documento entero o una línea.

    De una factura o de un presupuesto del histórico, de la última versión
    enviada de un presupuesto de la app o de una factura emitida con la app: de
    uno solo de los cuatro. Cliente, fecha, clase e importe se copian para
    filtrar en SQL; el cliente lo mantiene la clave ``ON UPDATE CASCADE`` si una
    fusión reasigna el histórico, y lo demás no cambia porque ni el histórico,
    ni una versión enviada, ni una factura emitida cambian. Sin NIF en ninguna
    columna.

    ``invoice_id`` no lleva clave foránea (migración 0024): las facturas son
    núcleo fiscal y nada de fuera las apunta (ADR-017).
    """

    __tablename__ = "chunks"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(historical_invoice_id, historical_quote_id, quote_version_id, "
            "invoice_id) = 1",
            name="one_document",
        ),
        CheckConstraint(
            "document_kind IN ('factura', 'presupuesto') "
            "AND (document_kind = 'factura') = "
            "(historical_invoice_id IS NOT NULL OR invoice_id IS NOT NULL)",
            name="document_kind",
        ),
        CheckConstraint("chunk_kind IN ('document', 'line')", name="chunk_kind"),
        CheckConstraint(
            "(chunk_kind = 'line') = (line_position IS NOT NULL) "
            "AND (line_position IS NULL OR line_position >= 0)",
            name="line_position",
        ),
        CheckConstraint(
            "char_length(content) <= 8000 AND content ~ '[^[:space:]]'", name="content"
        ),
        UniqueConstraint("tenant_id", "id", name="uq_chunks_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "historical_invoice_id",
            "historical_quote_id",
            "quote_version_id",
            "invoice_id",
            "line_position",
            name="uq_chunks_position",
            postgresql_nulls_not_distinct=True,
        ),
        ForeignKeyConstraint(
            ["tenant_id", "historical_invoice_id", "customer_id"],
            [
                "historical_invoices.tenant_id",
                "historical_invoices.id",
                "historical_invoices.customer_id",
            ],
            name="fk_chunks_historical_invoice",
            ondelete="CASCADE",
            onupdate="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "historical_quote_id", "customer_id"],
            [
                "historical_quotes.tenant_id",
                "historical_quotes.id",
                "historical_quotes.customer_id",
            ],
            name="fk_chunks_historical_quote",
            ondelete="CASCADE",
            onupdate="CASCADE",
        ),
        # Un presupuesto de la app, por su versión enviada (migración 0020).
        ForeignKeyConstraint(
            ["tenant_id", "quote_version_id"],
            ["quote_versions.tenant_id", "quote_versions.id"],
            name="fk_chunks_quote_version",
            ondelete="CASCADE",
        ),
        Index("ix_chunks_tenant_id_historical_quote_id", "tenant_id", "historical_quote_id"),
        Index("ix_chunks_tenant_id_quote_version_id", "tenant_id", "quote_version_id"),
        Index("ix_chunks_tenant_id_invoice_id", "tenant_id", "invoice_id"),
        Index("ix_chunks_search_vector", "search_vector", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    historical_invoice_id: Mapped[UUID | None]
    historical_quote_id: Mapped[UUID | None]
    quote_version_id: Mapped[UUID | None]
    invoice_id: Mapped[UUID | None]
    document_kind: Mapped[str] = mapped_column(String(16))
    chunk_kind: Mapped[str] = mapped_column(String(16))
    line_position: Mapped[int | None] = mapped_column(Integer)
    customer_id: Mapped[UUID]
    issue_date: Mapped[date] = mapped_column(Date)
    # Base imponible del documento o de la línea (la fija el troceado), en
    # céntimos como todo importe (ADR-009).
    amount: Mapped[Money] = mapped_column(Cents())
    content: Mapped[str] = mapped_column(Text)
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR, Computed(_SEARCH_VECTOR, persisted=True), nullable=False
    )


class ChunkEmbeddingRow(Base):
    """Vector de un fragmento con un modelo.

    ``vector`` sin dimensión fija y el modelo en cada fila: cambiar de modelo
    es reindexar, y la búsqueda filtra por el modelo en uso (LLM08). Sin índice
    aproximado: la búsqueda es exacta (ADR-007, decisión 6). Los componentes son
    ``float`` porque un vector no es un importe.
    """

    __tablename__ = "chunk_embeddings"
    __table_args__ = (
        CheckConstraint("model ~ '^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$'", name="model"),
        CheckConstraint("public.vector_norm(embedding) > 0", name="not_zero"),
        ForeignKeyConstraint(
            ["tenant_id", "chunk_id"],
            ["chunks.tenant_id", "chunks.id"],
            name="fk_chunk_embeddings_chunk",
            ondelete="CASCADE",
        ),
        Index("ix_chunk_embeddings_tenant_id_model", "tenant_id", "model"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    chunk_id: Mapped[UUID] = mapped_column(primary_key=True)
    model: Mapped[str] = mapped_column(String(200), primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(VECTOR())


class PlatformSettingsRow(Base):
    """Ajustes de la plataforma (migraciones 0007 y 0036): una fila, global y sin RLS (ADR-024).

    El rol de la app solo la lee. La cambian las funciones de la 0036, que
    escriben ``platform_audit_events`` a la vez (RF-SA-06).
    """

    __tablename__ = "platform_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="single_row"),
        CheckConstraint("claude_model ~ '^[a-z0-9][a-z0-9.-]{0,99}$'", name="claude_model_format"),
        *(
            CheckConstraint(
                f"effort_{route} IN ('low', 'medium', 'high', 'xhigh', 'max')",
                name=f"effort_{route}_level",
            )
            for route in ("chat", "classification", "extraction")
        ),
        CheckConstraint("jsonb_typeof(allowed_models) = 'object'", name="allowed_models_object"),
        CheckConstraint("newest_opus ~ '^[a-z0-9][a-z0-9.-]{0,99}$'", name="newest_opus_format"),
        CheckConstraint(
            "ai_account_token_limit > 0 AND ai_global_token_limit > 0", name="token_limits"
        ),
        CheckConstraint(
            "grace_days BETWEEN 7 AND 365 AND read_only_days BETWEEN 7 AND 365", name="deadlines"
        ),
        CheckConstraint(
            "support_email ~ '^[^@[:space:]]+@[^@[:space:]]+$'", name="support_email_format"
        ),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    claude_model: Mapped[str | None] = mapped_column(Text)
    effort_chat: Mapped[str | None] = mapped_column(Text)
    effort_classification: Mapped[str | None] = mapped_column(Text)
    effort_extraction: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    # Por modelo: input, output, cache_creation y cache_read, en dólares por millón de tokens y
    # como texto (nunca float), y allowed.
    allowed_models: Mapped[dict[str, dict[str, object]]] = mapped_column(
        JSONB, server_default=text("'{}'")
    )
    previous_claude_model: Mapped[str | None] = mapped_column(Text)
    # Lo apunta la comprobación diaria del worker (ADR-005). Nunca cambia el modelo.
    newest_opus: Mapped[str | None] = mapped_column(Text)
    newest_opus_released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    models_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ai_account_token_limit: Mapped[int] = mapped_column(BigInteger, server_default=text("2000000"))
    ai_global_token_limit: Mapped[int] = mapped_column(BigInteger, server_default=text("25000000"))
    grace_days: Mapped[int] = mapped_column(SmallInteger, server_default=text("14"))
    read_only_days: Mapped[int] = mapped_column(SmallInteger, server_default=text("90"))
    registration_open: Mapped[bool] = mapped_column(server_default=text("false"))
    support_email: Mapped[str | None] = mapped_column(String(254))


# ------------------------------------------------------------------ uso de IA


class AiUsageRow(Base):
    """Una petición a Claude de una cuenta (migración 0008, ADR-028).

    Solo cuenta, documento, ruta, modelo, tokens y horas: nada del prompt, del
    documento ni de la respuesta. Nace ``pending`` con los tokens que reserva y
    se cierra con los que informa la API. El documento se suelta si algún día
    se borra: el gasto sigue contando.
    """

    __tablename__ = "ai_usage"
    __table_args__ = (
        CheckConstraint("route IN ('chat', 'clasificacion', 'extraccion')", name="route"),
        CheckConstraint("status IN ('pending', 'completed', 'failed')", name="status"),
        CheckConstraint("char_length(model) BETWEEN 1 AND 100", name="model_length"),
        CheckConstraint(
            "reserved_tokens >= 0 AND input_tokens >= 0 AND output_tokens >= 0 "
            "AND cache_creation_input_tokens >= 0 AND cache_read_input_tokens >= 0",
            name="tokens_not_negative",
        ),
        CheckConstraint("(status = 'pending') = (finished_at IS NULL)", name="finished"),
        CheckConstraint(
            "status <> 'pending' OR (model IS NULL AND input_tokens = 0 AND output_tokens = 0 "
            "AND cache_creation_input_tokens = 0 AND cache_read_input_tokens = 0)",
            name="pending_without_usage",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "source_document_id"],
            ["source_documents.tenant_id", "source_documents.id"],
            name="fk_ai_usage_source_document",
            ondelete="SET NULL (source_document_id)",
        ),
        # El límite suma el uso de la cuenta desde el inicio del mes.
        Index("ix_ai_usage_tenant_id_started_at", "tenant_id", "started_at"),
        # El gasto del mes de todas las cuentas (migración 0036).
        Index("ix_ai_usage_started_at", "started_at"),
        Index("ix_ai_usage_tenant_id_source_document_id", "tenant_id", "source_document_id"),
        # Migración 0018: el turno del agente que hizo la petición (coste por
        # consulta). Si se borra la traza, el uso se queda sin ella y sigue
        # contando para el límite.
        ForeignKeyConstraint(
            ["tenant_id", "agent_run_id"],
            ["agent_runs.tenant_id", "agent_runs.id"],
            name="fk_ai_usage_agent_run",
            ondelete="SET NULL (agent_run_id)",
        ),
        Index("ix_ai_usage_tenant_id_agent_run_id", "tenant_id", "agent_run_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    source_document_id: Mapped[UUID | None]
    route: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(Text)
    reserved_tokens: Mapped[int] = mapped_column(Integer)
    input_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    cache_creation_input_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    cache_read_input_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    agent_run_id: Mapped[UUID | None]


# ------------------------------------------------------------------ agente
#
# Migración 0017 (Bloque 6, ADR-018, ADR-019, ADR-030). Las conversaciones
# guardan el texto real, con RLS y 90 días; las trazas, solo metadatos; las
# propuestas, el contenido canónico firmado. La tabla de equivalencias de la
# seudonimización no se guarda en ninguna (ADR-030).

_AGENT_EFFORTS = "('low', 'medium', 'high', 'xhigh', 'max')"
_AGENT_OUTCOMES = (
    "('ok', 'max_iteraciones', 'limite', 'no_disponible', 'seudonimizacion', 'refusal', 'cortada')"
)
_WRITE_TOOLS = (
    "'proponer_presupuesto', 'proponer_factura', 'proponer_cobro', 'proponer_rectificativa'"
)
_READ_TOOLS = (
    "'buscar_clientes', 'total_facturado', 'ranking_clientes', 'precio_habitual', "
    "'listar_facturas', 'listar_presupuestos', 'pendientes_de_cobro', 'buscar_trabajos_similares', "
    "'buscar_proveedores', 'total_comprado', 'precio_de_coste'"
)


class ConversationRow(Base):
    """Conversación del chat de un usuario (migración 0017)."""

    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("last_message_at >= created_at", name="last_message_at"),
        UniqueConstraint("tenant_id", "id", name="uq_conversations_tenant_id_id"),
        UniqueConstraint(
            "tenant_id", "id", "user_id", name="uq_conversations_tenant_id_id_user_id"
        ),
        Index(
            "ix_conversations_tenant_id_user_id_last_message_at",
            "tenant_id",
            "user_id",
            "last_message_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    # Sin la cuenta (migración 0021): en la demostración actúa el usuario de la
    # cuenta padre. KZA02 exige que sea de la cuenta o de su padre.
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_conversations_user", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_message_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AgentRunRow(Base):
    """Traza de un turno del agente: metadatos, nunca texto (migración 0017)."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint("route IN ('chat')", name="route"),
        CheckConstraint("prompt_version ~ '^[a-z0-9][a-z0-9._-]{0,63}$'", name="prompt_version"),
        CheckConstraint("prompt_hash ~ '^[0-9a-f]{64}$'", name="prompt_hash"),
        CheckConstraint("model ~ '^[a-z0-9][a-z0-9.-]{0,99}$'", name="model"),
        CheckConstraint(f"effort IN {_AGENT_EFFORTS}", name="effort"),
        CheckConstraint("iterations BETWEEN 0 AND 50", name="iterations"),
        CheckConstraint(f"outcome IN {_AGENT_OUTCOMES}", name="outcome"),
        CheckConstraint(
            "(outcome IS NULL) = (finished_at IS NULL) "
            "AND (finished_at IS NULL OR finished_at >= started_at)",
            name="finished",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_agent_runs_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id", "user_id"],
            ["conversations.tenant_id", "conversations.id", "conversations.user_id"],
            name="fk_agent_runs_conversation",
            ondelete="SET NULL (conversation_id)",
        ),
        Index("ix_agent_runs_tenant_id_started_at", "tenant_id", "started_at"),
        Index("ix_agent_runs_tenant_id_conversation_id", "tenant_id", "conversation_id", "user_id"),
        Index("ix_agent_runs_tenant_id_user_id", "tenant_id", "user_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", name="fk_agent_runs_user", ondelete="SET NULL")
    )
    conversation_id: Mapped[UUID | None]
    route: Mapped[str] = mapped_column(String(16))
    prompt_version: Mapped[str] = mapped_column(String(64))
    prompt_hash: Mapped[str] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(100))
    effort: Mapped[str | None] = mapped_column(String(16))
    iterations: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    outcome: Mapped[str | None] = mapped_column(String(24))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConversationMessageRow(Base):
    """Mensaje de una conversación, con su texto real (migración 0017, retención de 90 días)."""

    __tablename__ = "conversation_messages"
    __table_args__ = (
        CheckConstraint("position >= 0", name="position"),
        CheckConstraint("role IN ('user', 'assistant')", name="role"),
        CheckConstraint(
            "char_length(content) <= 20000 AND content ~ '[^[:space:]]' "
            "AND (role = 'assistant' OR char_length(content) <= 4000)",
            name="content",
        ),
        CheckConstraint("role = 'assistant' OR agent_run_id IS NULL", name="agent_run"),
        UniqueConstraint(
            "tenant_id", "conversation_id", "position", name="uq_conversation_messages_position"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_conversation_messages_conversation",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "agent_run_id"],
            ["agent_runs.tenant_id", "agent_runs.id"],
            name="fk_conversation_messages_agent_run",
            ondelete="SET NULL (agent_run_id)",
        ),
        Index("ix_conversation_messages_tenant_id_created_at", "tenant_id", "created_at"),
        Index("ix_conversation_messages_tenant_id_agent_run_id", "tenant_id", "agent_run_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    conversation_id: Mapped[UUID]
    position: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    # Texto real del chat: nombres y domicilios de clientes. Solo aquí, con RLS.
    content: Mapped[str] = mapped_column(Text)
    agent_run_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AgentStepRow(Base):
    """Llamada del modelo a una herramienta: sin texto, sin resultado (migración 0017)."""

    __tablename__ = "agent_steps"
    __table_args__ = (
        CheckConstraint("position >= 0", name="position"),
        CheckConstraint("iteration BETWEEN 1 AND 50", name="iteration"),
        CheckConstraint(f"tool IN ({_READ_TOOLS}, {_WRITE_TOOLS}, 'desconocida')", name="tool"),
        UniqueConstraint("tenant_id", "agent_run_id", "position", name="uq_agent_steps_position"),
        ForeignKeyConstraint(
            ["tenant_id", "agent_run_id"],
            ["agent_runs.tenant_id", "agent_runs.id"],
            name="fk_agent_steps_agent_run",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    agent_run_id: Mapped[UUID]
    position: Mapped[int] = mapped_column(SmallInteger)
    iteration: Mapped[int] = mapped_column(SmallInteger)
    tool: Mapped[str] = mapped_column(String(64))
    allowed: Mapped[bool] = mapped_column(Boolean)
    valid: Mapped[bool | None] = mapped_column(Boolean)
    suspicious: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Solo escalares sin texto libre (traced_arguments); los CHECK de la 0017 lo vigilan.
    parameters: Mapped[dict[str, object]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    row_count: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PendingActionRow(Base):
    """Propuesta de escritura del agente, firmada y con caducidad (migración 0017, ADR-018).

    ``payload`` es el JSON canónico que firma el dominio, en texto para que no
    cambie ni un byte. El trigger ``pending_actions_check_update`` lo deja
    inmutable y solo permite las transiciones de ``PendingAction``.
    """

    __tablename__ = "pending_actions"
    __table_args__ = (
        CheckConstraint(f"tool IN ({_WRITE_TOOLS})", name="tool"),
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'executed', 'discarded', 'expired')", name="status"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id", "user_id"],
            ["conversations.tenant_id", "conversations.id", "conversations.user_id"],
            name="fk_pending_actions_conversation",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "agent_run_id"],
            ["agent_runs.tenant_id", "agent_runs.id"],
            name="fk_pending_actions_agent_run",
            ondelete="SET NULL (agent_run_id)",
        ),
        Index(
            "ix_pending_actions_tenant_id_conversation_id",
            "tenant_id",
            "conversation_id",
            "user_id",
        ),
        Index("ix_pending_actions_tenant_id_agent_run_id", "tenant_id", "agent_run_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    user_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    agent_run_id: Mapped[UUID | None]
    tool: Mapped[str] = mapped_column(String(64))
    payload: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    signature: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Qué creó el ejecutor (migración 0019, ADR-035): solo en una ejecutada.
    result_kind: Mapped[str | None] = mapped_column(String(16))
    result_id: Mapped[UUID | None]


class AuditEventRow(Base):
    """Evento de negocio, solo de inserción (migración 0019, ADR-035).

    ``subject_id`` no tiene clave foránea: el sujeto puede ser de varias
    tablas. ``details`` lleva solo ids, enteros y valores de listas cerradas,
    que valida el dominio. El trigger ``audit_events_append_only`` (``KZA01``)
    rechaza cambios y borrados.
    """

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint("actor IN ('user', 'agent_confirmed', 'system')", name="actor"),
        CheckConstraint("(actor = 'system') = (user_id IS NULL)", name="system_user"),
        CheckConstraint(
            "event_type IN ('quote_created', 'quote_version_created', 'quote_sent', "
            "'quote_accepted', 'quote_rejected', 'quote_expired', 'invoice_draft_created', "
            "'invoice_draft_deleted', 'invoice_issued', 'corrective_issued', "
            "'payment_registered', 'refund_registered', 'payment_voided', "
            "'quote_billing_closed')",
            name="event_type",
        ),
        CheckConstraint("subject_kind IN ('quote', 'invoice')", name="subject_kind"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details"),
        CheckConstraint(
            "(actor = 'agent_confirmed') = (details ? 'pending_action_id')",
            name="pending_action",
        ),
        Index("ix_audit_events_tenant_id_subject_id", "tenant_id", "subject_id", "occurred_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor: Mapped[str] = mapped_column(String(16))
    # Sin la cuenta: en el espacio de demostración actúa el usuario de la cuenta padre.
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    event_type: Mapped[str] = mapped_column(String(32))
    subject_kind: Mapped[str] = mapped_column(String(16))
    subject_id: Mapped[UUID]
    details: Mapped[dict[str, object]] = mapped_column(JSONB)


class TranscriptionRow(Base):
    """Transcripción de un audio dictado: estado, duración y texto de vida corta (0026)."""

    __tablename__ = "transcriptions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed', 'cancelled')", name="status"
        ),
        CheckConstraint("duration_ms BETWEEN 500 AND 60000", name="duration_ms"),
        CheckConstraint("text IS NULL OR status = 'done'", name="text"),
        CheckConstraint(
            "(failure IS NULL AND status <> 'failed') OR (status = 'failed' "
            "AND failure IS NOT NULL AND failure IN "
            "('no-se-ha-entendido', 'fallo-de-transcripcion'))",
            name="failure",
        ),
        CheckConstraint(
            "(finished_at IS NULL) = (status IN ('queued', 'running')) "
            "AND (finished_at IS NULL OR finished_at >= created_at)",
            name="finished_at",
        ),
        CheckConstraint(
            "delivered_at IS NULL OR (status IN ('done', 'failed') "
            "AND delivered_at >= finished_at)",
            name="delivered_at",
        ),
        Index("ix_transcriptions_tenant_id_created_at", "tenant_id", "created_at"),
        Index(
            "uq_transcriptions_active_user",
            "tenant_id",
            "user_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    # Como en conversations (0021): en la demostración dicta el usuario de la cuenta padre.
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_transcriptions_user", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(16))
    duration_ms: Mapped[int] = mapped_column(Integer)
    text: Mapped[str | None] = mapped_column(String(4000))
    failure: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

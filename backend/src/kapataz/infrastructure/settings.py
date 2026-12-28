"""Configuración desde variables de entorno (pydantic-settings).

La lista de variables es un contrato con plataforma-entrega (Dockerfile,
docker-compose.yml y ``/opt/kapataz/.env``). No se añade ni se renombra ninguna
sin acordarlo. Plantilla en ``backend/.env.example``.
"""

from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.registration_policy import RegistrationPolicy
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.errors import DomainError
from kapataz.infrastructure.embeddings.pinning import load_pinned_models
from kapataz.infrastructure.speech.pinning import load_pinned_whisper_models

MIN_SECRET_KEY_LENGTH = 32
# El de HmacPendingActionSigner (MIN_SECRET_BYTES): 256 bits, en bytes UTF-8.
MIN_PENDING_ACTION_SECRET_BYTES = 32
MIN_SECOND_FACTOR_KEY_BYTES = 32


class VoiceWorkerSettings(BaseSettings):
    """Lo único que necesita ``kapataz-voz`` (D1 de la propuesta 03, ADR-011).

    Solo transcribe: la base de datos y la voz. No pide la clave de sesión, la
    firma de las propuestas, la de Claude ni la del SMTP, así que Compose no se
    las da (docker-compose.yml no le pasa el ``.env``). ``Settings``, la de la
    api y el worker, parte de esta.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
        # Un error de configuración no debe volcar el valor (podría ser un secreto).
        hide_input_in_errors=True,
    )

    # Obligatoria y sin valor por defecto (F-08): olvidarla en el servidor no
    # debe dejar la app en modo local, con /docs y /openapi.json publicados.
    app_env: Literal["local", "production"]
    # Sin BYPASSRLS ni propiedad de tablas: kapataz_app en la api y el worker, y
    # kapataz_voice en kapataz-voz (S9-01, migración 0027).
    database_url: str
    # Voz (ADR-011, Bloque 9). El audio espera en un tmpfs que comparten la api y
    # kapataz-voz (D3): nunca en UPLOADS_DIR ni en un volumen con disco.
    voice_audio_dir: Path = Path("/run/kapataz-audio")
    # Motor de la transcripción en kapataz-voz: «fake» (FakeTranscription, sin modelo,
    # ADR-008) o «whisper» (FasterWhisper), que necesita VOICE_MODEL: su nombre en
    # infrastructure/speech/pinned_models.toml, con la carpeta de un subdirectorio por
    # modelo. Los hilos, los mismos que CPU tenga el contenedor (propuesta 03, §6): con
    # más, CTranslate2 se frena solo.
    voice_backend: Literal["fake", "whisper"] = "fake"
    voice_model: str | None = None
    voice_model_dir: Path = Path("/opt/kapataz/models/speech")
    voice_cpu_threads: int = Field(default=1, ge=1, le=64)

    @field_validator("voice_model")
    @classmethod
    def _voice_model_is_pinned(cls, value: str | None) -> str | None:
        if value is not None and value not in load_pinned_whisper_models():
            msg = "VOICE_MODEL no es ningún modelo de speech/pinned_models.toml."
            raise ValueError(msg)
        return value

    @field_validator("voice_model_dir")
    @classmethod
    def _voice_model_dir_is_absolute(cls, value: Path) -> Path:
        if not value.anchor:
            msg = "VOICE_MODEL_DIR debe ser una ruta absoluta."
            raise ValueError(msg)
        return value

    @field_validator("voice_audio_dir")
    @classmethod
    def _voice_audio_dir_is_absolute(cls, value: Path) -> Path:
        if not value.anchor:
            msg = "VOICE_AUDIO_DIR debe ser una ruta absoluta."
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _voice_backend_has_model(self) -> Self:
        if self.voice_backend == "whisper" and self.voice_model is None:
            msg = "VOICE_BACKEND=whisper necesita VOICE_MODEL."
            raise ValueError(msg)
        return self


class Settings(VoiceWorkerSettings):
    """La configuración de la api, del worker y de las herramientas de operador."""

    # Rol propietario (kapataz_owner): solo lo usa Alembic.
    database_migration_url: str | None = None
    secret_key: SecretStr
    # Firma de las propuestas del agente (PendingAction, ADR-018). Propio: no se comparte con
    # SECRET_KEY ni con ninguna otra firma. Obligatorio en producción; en local, sin él, cada
    # proceso usa uno aleatorio y las propuestas no sobreviven a un reinicio (bootstrap).
    pending_action_secret: SecretStr | None = None
    # Cifra el secreto del segundo factor (K5, ADR-025). Propia, y con copia fuera del
    # servidor (ADR-038): si se pierde, nadie con segundo factor puede entrar con su app ni
    # con sus códigos. Obligatoria en producción; en local, sin ella, sale de SECRET_KEY.
    second_factor_key: SecretStr | None = None
    public_base_url: str = "http://localhost:8000"
    # Motor del chat: «fake» (FakeLlm, sin red, ADR-008) o «claude» (ClaudeLlm, Bloque 6),
    # que necesita ANTHROPIC_API_KEY. El modelo no va aquí: sale de platform_settings.
    llm_backend: Literal["fake", "claude"] = "fake"
    # La usa el worker para la ingesta (Bloque 4, ClaudeStructuredLlm) y la api para el
    # chat con LLM_BACKEND=claude. Sin ella no se llama a ninguna IA. Nunca se registra.
    anthropic_api_key: SecretStr | None = None
    # Límite mensual de uso de IA de cada cuenta, en tokens (ADR-028, RF-UC-01). Provisional:
    # ADR-028 deja la unidad y los valores para el Bloque 6, y el Bloque 10 los pasa a
    # platform_settings para que los fije el superadministrador (RF-SA-03).
    ai_monthly_token_limit: int = Field(default=2_000_000, gt=0)
    # Tope global de toda la plataforma en el mes, en la misma unidad (tokens de entrada
    # equivalentes, ADR-028). 25 millones, unos 100 $ al precio de entrada de
    # claude-opus-5-6: provisional aprobado por Borja (08/12/2026) hasta que pase a
    # platform_settings en el Bloque 10, con el de cada cuenta (RF-SA-03).
    ai_global_monthly_token_limit: int = Field(default=25_000_000, gt=0)
    registration_open: bool = False
    # RN-13, ADR-012: emitir facturas fuera de la demostración. A verdadero, la app no arranca
    # mientras no haya envío a la AEAT (Bloque 12, bootstrap).
    real_invoicing_enabled: bool = False
    # Quién produce la app y qué instalación es, en cada registro de facturación (ADR-012). Sin
    # el NIF se usa uno ficticio, que solo vale mientras no se emitan facturas reales (bootstrap).
    system_producer_name: str = Field(default="KodigoLab", min_length=1, max_length=120)
    system_producer_tax_id: TaxId | None = None
    installation_number: str = Field(default="1", min_length=1, max_length=100)
    registration_allowlist: Annotated[tuple[EmailAddress, ...], NoDecode] = ()
    email_backend: Literal["fake", "smtp"] = "fake"
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str | None = None
    cookie_secure: bool = True
    git_commit: str = "dev"
    # Ficheros subidos (FileStoragePort): el volumen kapataz-uploads se monta
    # aquí en la api y en el worker (docker-compose.yml, ADR-014).
    uploads_dir: Path = Path("/data/uploads")
    # Búsqueda híbrida (ADR-007): el modelo de embeddings en uso, por su nombre en
    # pinned_models.toml, y la carpeta con un subdirectorio por modelo. Va en la
    # configuración del despliegue y no en platform_settings: cambiarlo obliga a
    # reindexar. Sin modelo, la búsqueda va solo por texto.
    embeddings_model: str | None = None
    embeddings_model_dir: Path = Path("/opt/kapataz/models/embeddings")
    # Tope diario de audio por cuenta, en segundos (D7, T-43): 30 minutos. Lo aplica la api.
    voice_daily_audio_seconds: int = Field(default=1800, gt=0)

    @field_validator("embeddings_model")
    @classmethod
    def _embeddings_model_is_pinned(cls, value: str | None) -> str | None:
        if value is not None and value not in load_pinned_models():
            msg = "EMBEDDINGS_MODEL no es ningún modelo de pinned_models.toml."
            raise ValueError(msg)
        return value

    @field_validator("embeddings_model_dir")
    @classmethod
    def _embeddings_model_dir_is_absolute(cls, value: Path) -> Path:
        if not value.anchor:
            msg = "EMBEDDINGS_MODEL_DIR debe ser una ruta absoluta."
            raise ValueError(msg)
        return value

    @field_validator("registration_allowlist", mode="before")
    @classmethod
    def _parse_allowlist(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(EmailAddress.parse(item) for item in value.split(",") if item.strip())
        return value

    @field_validator("system_producer_tax_id", mode="before")
    @classmethod
    def _parse_producer_tax_id(cls, value: object) -> object:
        if isinstance(value, str):
            try:
                return TaxId.parse(value)
            except DomainError as error:
                msg = "SYSTEM_PRODUCER_TAX_ID no es un NIF válido."
                raise ValueError(msg) from error
        return value

    @field_validator("secret_key")
    @classmethod
    def _secret_key_is_long(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < MIN_SECRET_KEY_LENGTH:
            msg = f"SECRET_KEY debe tener al menos {MIN_SECRET_KEY_LENGTH} caracteres."
            raise ValueError(msg)
        return value

    @field_validator("pending_action_secret")
    @classmethod
    def _pending_action_secret_is_long(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            size = len(value.get_secret_value().encode())
            if size < MIN_PENDING_ACTION_SECRET_BYTES:
                msg = (
                    f"PENDING_ACTION_SECRET debe tener al menos "
                    f"{MIN_PENDING_ACTION_SECRET_BYTES} bytes."
                )
                raise ValueError(msg)
        return value

    @field_validator("second_factor_key")
    @classmethod
    def _second_factor_key_is_long(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            size = len(value.get_secret_value().encode())
            if size < MIN_SECOND_FACTOR_KEY_BYTES:
                msg = f"SECOND_FACTOR_KEY debe tener al menos {MIN_SECOND_FACTOR_KEY_BYTES} bytes."
                raise ValueError(msg)
        return value

    @field_validator("public_base_url")
    @classmethod
    def _public_base_url_is_http(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            msg = "PUBLIC_BASE_URL debe ser una URL http(s) absoluta."
            raise ValueError(msg)
        return value.rstrip("/")

    @field_validator("uploads_dir")
    @classmethod
    def _uploads_dir_is_absolute(cls, value: Path) -> Path:
        if not value.anchor:
            msg = "UPLOADS_DIR debe ser una ruta absoluta."
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _coherent(self) -> Self:
        if self.app_env == "production":
            if not self.cookie_secure:
                msg = "En producción COOKIE_SECURE debe ser true (RNF-12)."
                raise ValueError(msg)
            if not self.public_base_url.startswith("https://"):
                msg = "En producción PUBLIC_BASE_URL debe ser https (RNF-12)."
                raise ValueError(msg)
            if self.pending_action_secret is None:
                msg = "En producción PENDING_ACTION_SECRET es obligatorio (ADR-018)."
                raise ValueError(msg)
            if self.second_factor_key is None:
                msg = "En producción SECOND_FACTOR_KEY es obligatoria (ADR-025)."
                raise ValueError(msg)
        if (
            self.pending_action_secret is not None
            and self.pending_action_secret.get_secret_value() == self.secret_key.get_secret_value()
        ):
            msg = "PENDING_ACTION_SECRET no puede ser el mismo que SECRET_KEY (ADR-018)."
            raise ValueError(msg)
        if self.second_factor_key is not None and self.second_factor_key.get_secret_value() in {
            self.secret_key.get_secret_value(),
            None
            if self.pending_action_secret is None
            else self.pending_action_secret.get_secret_value(),
        }:
            msg = "SECOND_FACTOR_KEY no puede ser la misma que SECRET_KEY ni que otra (ADR-025)."
            raise ValueError(msg)
        if self.llm_backend == "claude" and self.anthropic_api_key is None:
            msg = "LLM_BACKEND=claude necesita ANTHROPIC_API_KEY."
            raise ValueError(msg)
        if self.email_backend == "smtp" and not (self.smtp_host and self.smtp_from):
            msg = "EMAIL_BACKEND=smtp necesita SMTP_HOST y SMTP_FROM."
            raise ValueError(msg)
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def registration_policy(self) -> RegistrationPolicy:
        return RegistrationPolicy(
            is_open=self.registration_open, allowlist=frozenset(self.registration_allowlist)
        )

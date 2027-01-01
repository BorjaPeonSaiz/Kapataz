"""SmtpEmail: TLS obligatorio y fallos del proveedor tratados (RF-AC-01)."""

import asyncio
import smtplib

import pytest

from kapataz.application.ports.email import EmailDeliveryError
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.infrastructure.email.fake_email import FakeEmail
from kapataz.infrastructure.email.smtp_email import SmtpEmail
from tests.support import harness

TO = EmailAddress.parse("ana@example.com")
LINK = "https://kapataz.test/verificar-email?token=abc"


class RecordingSmtp:
    instances: list["RecordingSmtp"] = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.calls: list[str] = []
        self.sent = []
        RecordingSmtp.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append(f"login:{user}")

    def send_message(self, message, to_addrs):
        assert to_addrs == [message["To"]]
        self.calls.append("send")
        self.sent.append(message)


@pytest.fixture
def smtp(monkeypatch):
    RecordingSmtp.instances = []
    monkeypatch.setattr(smtplib, "SMTP", RecordingSmtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", RecordingSmtp)
    return RecordingSmtp


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A04")
def test_puerto_587_usa_starttls_antes_de_autenticarse(smtp):
    email = SmtpEmail("smtp.ejemplo.eu", 587, "Kapataz <no-responder@kapataz.es>", "u", "p")
    asyncio.run(email.send_email_verification(TO, LINK))

    [client] = smtp.instances
    assert client.calls == ["starttls", "login:u", "send"]
    [message] = client.sent
    assert message["To"] == "ana@example.com"
    assert LINK in message.get_content()


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_el_email_de_verificacion_dice_que_hace_falta_la_contrasena(smtp):
    # F-02: abrir por error el enlace de un registro ajeno no activa nada.
    email = SmtpEmail("smtp.ejemplo.eu", 465, "no-responder@kapataz.es")
    asyncio.run(email.send_email_verification(TO, LINK))

    [client] = smtp.instances
    [message] = client.sent
    content = message.get_content()
    assert "escribe la contraseña\nque elegiste al registrarte" in content
    assert "sin esa contraseña\nno se activa nada" in content


@pytest.mark.req("RF-AC-03")
def test_emails_de_recuperacion_y_de_aviso_del_cambio(smtp):
    email = SmtpEmail("smtp.ejemplo.eu", 465, "no-responder@kapataz.es")
    asyncio.run(email.send_password_reset(TO, "https://kapataz.test/restablecer?token=abc"))
    asyncio.run(email.send_password_changed(TO, "https://kapataz.test/recuperar"))

    [reset], [changed] = (client.sent for client in smtp.instances)
    assert reset["Subject"] == "Elige otra contraseña en Kapataz"
    assert "https://kapataz.test/restablecer?token=abc" in reset.get_content()
    assert "caduca en una hora y solo sirve una vez" in reset.get_content()
    assert changed["Subject"] == "Tu contraseña de Kapataz ha cambiado"
    assert "https://kapataz.test/recuperar" in changed.get_content()


@pytest.mark.req("RF-AC-04")
def test_avisos_del_segundo_factor(smtp):
    email = SmtpEmail("smtp.ejemplo.eu", 465, "no-responder@kapataz.es")
    asyncio.run(email.send_second_factor_blocked(TO, "https://kapataz.test/recuperar"))
    asyncio.run(email.send_second_factor_removed(TO, "https://kapataz.test/recuperar"))

    asyncio.run(email.send_second_factor_activated(TO, "https://kapataz.test/recuperar"))
    asyncio.run(email.send_recovery_codes_renewed(TO, "https://kapataz.test/recuperar"))

    [blocked], [removed], [activated], [renewed] = (client.sent for client in smtp.instances)
    assert blocked["Subject"] == "Alguien sabe tu contraseña de Kapataz"
    assert "no ha podido seguir" in blocked.get_content()
    assert removed["Subject"] == "Verificación en dos pasos desactivada en Kapataz"
    assert activated["Subject"] == "Verificación en dos pasos activada en Kapataz"
    assert renewed["Subject"] == "Códigos de recuperación nuevos en Kapataz"
    for message in (blocked, removed, activated, renewed):
        assert "https://kapataz.test/recuperar" in message.get_content()


@pytest.mark.req("RF-SA-08")
@pytest.mark.parametrize(
    "send",
    [
        "send_email_verification",
        "send_password_reset",
        "send_password_changed",
        "send_second_factor_blocked",
        "send_second_factor_activated",
        "send_recovery_codes_renewed",
        "send_second_factor_removed",
    ],
)
def test_los_emails_llevan_la_direccion_de_soporte_si_la_hay(smtp, send):
    email = SmtpEmail("smtp.ejemplo.eu", 465, "no-responder@kapataz.es")
    asyncio.run(getattr(email, send)(TO, LINK, EmailAddress("ayuda@example.com")))
    asyncio.run(getattr(email, send)(TO, LINK, None))

    [with_support], [without] = (client.sent for client in smtp.instances)
    assert "Escríbenos a ayuda@example.com." in with_support.get_content()
    assert "¿Necesitas ayuda?" not in without.get_content()


@pytest.mark.req("RF-SA-01")
@pytest.mark.owasp("A09")
def test_el_aviso_al_superadministrador_dice_que_hacer_y_no_lleva_enlaces(smtp):
    email = SmtpEmail("smtp.ejemplo.eu", 465, "no-responder@kapataz.es")
    asyncio.run(email.send_platform_code_failed(TO))

    [client] = smtp.instances
    [message] = client.sent
    assert message["To"] == "ana@example.com"
    assert "kapataz-admin" in message.get_content()
    assert "http" not in message.get_content()


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A04")
def test_puerto_465_usa_smtps(smtp):
    email = SmtpEmail("smtp.ejemplo.eu", 465, "no-responder@kapataz.es")
    asyncio.run(email.send_email_verification(TO, LINK))

    [client] = smtp.instances
    assert client.calls == ["send"]


@pytest.mark.req("RF-AC-01")
def test_fallo_del_proveedor_se_convierte_en_error_del_puerto(monkeypatch):
    def broken(*args, **kwargs):
        raise smtplib.SMTPConnectError(421, b"no")

    monkeypatch.setattr(smtplib, "SMTP", broken)
    email = SmtpEmail("smtp.ejemplo.eu", 587, "no-responder@kapataz.es")
    with pytest.raises(EmailDeliveryError):
        asyncio.run(email.send_email_verification(TO, LINK))


class FailingEmail(FakeEmail):
    async def send_email_verification(self, to, verification_url, support=None):
        raise EmailDeliveryError("caído")


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_registro_responde_202_aunque_falle_el_email():
    """Un 5xx revelaría que el email no tenía cuenta: el envío va en el worker (F-03)."""
    with harness(email_port=FailingEmail()) as h:
        response = h.post("/api/auth/register", {"email": "ana@example.com", "password": "x" * 16})
        with pytest.raises(EmailDeliveryError):
            h.deliver_emails()

    assert response.status_code == 202

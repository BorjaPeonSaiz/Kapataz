"""SmtpEmail: envío por SMTP transaccional con un proveedor de la UE."""

import asyncio
import smtplib
import ssl
from email.message import EmailMessage

from kapataz.application.ports.email import EmailDeliveryError
from kapataz.domain.accounts.email_address import EmailAddress

SMTPS_PORT = 465
SMTP_TIMEOUT_SECONDS = 15


class SmtpEmail:
    """SMTPS en el puerto 465; STARTTLS obligatorio en cualquier otro."""

    def __init__(
        self,
        host: str,
        port: int,
        sender: str,
        user: str | None = None,
        password: str | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._sender = sender
        self._user = user
        self._password = password

    async def send_email_verification(
        self, to: EmailAddress, verification_url: str, support: EmailAddress | None = None
    ) -> None:
        await self._send_to_user(
            to,
            "Confirma tu correo en Kapataz",
            "Hola:\n\n"
            "Para activar tu cuenta de Kapataz, abre este enlace y escribe la contraseña\n"
            "que elegiste al registrarte:\n\n"
            f"{verification_url}\n\n"
            "El enlace caduca en 24 horas y solo sirve una vez.\n\n"
            # F-02: el enlace de un registro ajeno no se activa sin su contraseña.
            "Si no has pedido una cuenta, ignora este mensaje: sin esa contraseña\n"
            "no se activa nada.\n",
            support,
        )

    async def send_password_reset(
        self, to: EmailAddress, reset_url: str, support: EmailAddress | None = None
    ) -> None:
        await self._send_to_user(
            to,
            "Elige otra contraseña en Kapataz",
            "Hola:\n\n"
            "Para elegir otra contraseña, abre este enlace:\n\n"
            f"{reset_url}\n\n"
            "El enlace caduca en una hora y solo sirve una vez. Al cambiarla se cierran\n"
            "todas tus sesiones.\n\n"
            "Si no lo has pedido tú, ignora este mensaje: tu contraseña sigue igual.\n",
            support,
        )

    async def send_password_changed(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        await self._send_to_user(
            to,
            "Tu contraseña de Kapataz ha cambiado",
            "Hola:\n\n"
            "Se ha cambiado la contraseña de tu cuenta de Kapataz y se han cerrado las\n"
            "sesiones abiertas. Puede que tengas que volver a entrar.\n\n"
            "Si has sido tú, no tienes que hacer nada. Si no, elige otra ahora mismo en:\n\n"
            f"{recovery_url}\n",
            support,
        )

    async def send_second_factor_blocked(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        await self._send_to_user(
            to,
            "Alguien sabe tu contraseña de Kapataz",
            "Hola:\n\n"
            "Alguien ha escrito bien tu contraseña de Kapataz y ha fallado varias veces el\n"
            "código de la verificación en dos pasos. Sin el código no ha podido seguir.\n\n"
            "Si has sido tú, vuelve a intentarlo. Si no, elige otra contraseña en:\n\n"
            f"{recovery_url}\n",
            support,
        )

    async def send_second_factor_activated(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        await self._send_to_user(
            to,
            "Verificación en dos pasos activada en Kapataz",
            "Hola:\n\n"
            "Desde ahora, para entrar en tu cuenta de Kapataz hace falta un código de tu\n"
            "móvil, además de la contraseña.\n\n"
            "Si has sido tú, no tienes que hacer nada. Si no, alguien sabe tu contraseña.\n"
            "Elige otra ahora mismo en el enlace y escríbenos, porque te pedirá un código que\n"
            "no tienes:\n\n"
            f"{recovery_url}\n",
            support,
        )

    async def send_recovery_codes_renewed(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        await self._send_to_user(
            to,
            "Códigos de recuperación nuevos en Kapataz",
            "Hola:\n\n"
            "Se han pedido códigos de recuperación nuevos para tu cuenta de Kapataz. Los que\n"
            "tenías guardados ya no valen.\n\n"
            "Si has sido tú, no tienes que hacer nada. Si no, elige otra contraseña ahora\n"
            "mismo en el enlace y vuelve a pedir códigos en Ajustes › Seguridad:\n\n"
            f"{recovery_url}\n",
            support,
        )

    async def send_second_factor_removed(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        await self._send_to_user(
            to,
            "Verificación en dos pasos desactivada en Kapataz",
            "Hola:\n\n"
            "Para entrar en tu cuenta de Kapataz ya no se pide un código: basta la\n"
            "contraseña.\n\n"
            "Si has sido tú o nos lo has pedido, no tienes que hacer nada. Si no, elige\n"
            "otra contraseña ahora mismo en:\n\n"
            f"{recovery_url}\n",
            support,
        )

    async def send_platform_code_failed(self, to: EmailAddress) -> None:
        # Sin enlace: la contraseña de la zona solo se cambia en el servidor (ADR-031). Cuentan los
        # códigos de la entrada y los que confirman un cambio con la sesión ya abierta.
        await self._deliver(
            to,
            "Códigos fallados en la zona de administración de Kapataz",
            "Hola:\n\n"
            "Alguien que sabe tu contraseña de la zona de administración de Kapataz, o que\n"
            "tiene tu sesión abierta, ha fallado varias veces el código.\n\n"
            "Si has sido tú, no tienes que hacer nada. Si no, ejecuta esto en el servidor:\n"
            "cambia la contraseña y el segundo factor, y cierra todas tus sesiones.\n\n"
            "kapataz-admin renew-platform-admin --new-password\n",
        )

    async def _send_to_user(
        self, to: EmailAddress, subject: str, body: str, support: EmailAddress | None
    ) -> None:
        if support is not None:
            body = f"{body}\n¿Necesitas ayuda? Escríbenos a {support.value}.\n"
        await self._deliver(to, subject, body)

    async def _deliver(self, to: EmailAddress, subject: str, body: str) -> None:
        message = EmailMessage()
        message["From"] = self._sender
        message["To"] = to.value
        message["Subject"] = subject
        message.set_content(body)
        await asyncio.to_thread(self._send, message, to)

    def _send(self, message: EmailMessage, to: EmailAddress) -> None:
        context = ssl.create_default_context()
        try:
            if self._port == SMTPS_PORT:
                with smtplib.SMTP_SSL(
                    self._host, self._port, timeout=SMTP_TIMEOUT_SECONDS, context=context
                ) as client:
                    self._login_and_send(client, message, to)
            else:
                with smtplib.SMTP(self._host, self._port, timeout=SMTP_TIMEOUT_SECONDS) as client:
                    client.starttls(context=context)
                    self._login_and_send(client, message, to)
        except (smtplib.SMTPException, OSError) as error:
            msg = "El servidor SMTP no aceptó el mensaje."
            raise EmailDeliveryError(msg) from error

    def _login_and_send(
        self, client: smtplib.SMTP, message: EmailMessage, to: EmailAddress
    ) -> None:
        if self._user and self._password:
            client.login(self._user, self._password)
        # Explícito: no lo saca de la cabecera, que admite nombres y listas.
        client.send_message(message, to_addrs=[to.value])

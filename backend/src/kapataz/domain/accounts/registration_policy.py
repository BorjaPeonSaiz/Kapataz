"""Quién puede registrarse (RF-AC-01 y su excepción RN-13)."""

from dataclasses import dataclass, field

from kapataz.domain.accounts.email_address import EmailAddress


@dataclass(frozen=True, slots=True)
class RegistrationPolicy:
    """Registro abierto o cerrado con emails habilitados.

    RN-13: mientras queden pendientes legales, el registro está cerrado y solo se registran los
    emails que habilita el superadministrador (RF-SA-07). ``allowlist`` lleva solo los que
    hacen falta para decidir: al registrarse, el que se pregunta.
    """

    is_open: bool = False
    allowlist: frozenset[EmailAddress] = field(default_factory=frozenset)

    def allows(self, email: EmailAddress) -> bool:
        return self.is_open or email in self.allowlist

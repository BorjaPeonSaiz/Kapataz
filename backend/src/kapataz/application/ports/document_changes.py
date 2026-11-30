"""DocumentChangeFeed: avisos de que un documento de la cuenta ha cambiado de estado (ADR-026).

Es la fuente del SSE de progreso de la ingesta. La migración 0005 avisa por
``NOTIFY`` de cada alta o cambio de estado con la cuenta, el documento y el
estado; el adaptador escucha el canal y reparte a cada suscripción solo los
avisos de su cuenta (RN-10). El aviso no se cree: quien lo recibe vuelve a
leer el documento con la cuenta fijada (RLS), así que un aviso que llegara a
otra cuenta no enseñaría nada.
"""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId


@dataclass(frozen=True, slots=True)
class DocumentChanges:
    """Lo que ha cambiado desde la última vez que se preguntó.

    ``document_ids`` sin repetir: varios avisos del mismo documento se leen una
    vez. ``lost`` dice que se han podido perder avisos (la conexión que escucha
    se cortó o llegaron demasiados de golpe): quien escucha debe volver a leer
    el listado entero.
    """

    document_ids: frozenset[SourceDocumentId] = frozenset()
    lost: bool = False

    @property
    def is_empty(self) -> bool:
        return not self.document_ids and not self.lost


class DocumentChangeSubscription(Protocol):
    async def next_changes(self, max_wait: float) -> DocumentChanges:
        """Espera avisos de la cuenta como mucho ``max_wait`` segundos.

        Devuelve todos los que se hayan juntado; vacío si no llega ninguno.
        """
        ...


class DocumentChangeFeed(Protocol):
    def subscribe(
        self, tenant_id: TenantId
    ) -> AbstractAsyncContextManager[DocumentChangeSubscription]:
        """Suscripción a los avisos de una cuenta, activa en cuanto se entra en el contexto.

        Lo que cambie después de entrar llega; lo de antes, no. Al salir se
        deja de recibir.
        """
        ...

"""Problemas de facturas con miembros de extensión (RFC 9457, ``docs/08`` §2).

Aparte de ``errors.py``, porque el de la emisión lleva un resumen entero y sus
esquemas dependen de ese módulo.
"""

from typing import Literal
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from kapataz.api.errors import Problem, domain_problem, problem_response
from kapataz.api.schemas.documents import MoneyText
from kapataz.api.schemas.invoice_mapping import issue_summary_out
from kapataz.api.schemas.invoices import (
    CorrectionObstacleValue,
    IssueSummaryOut,
    MissingIssueFieldValue,
    PhaseUnavailableValue,
)
from kapataz.application.use_cases.invoices.issue_summary import IssueSummaryOutdatedError
from kapataz.domain.billing.errors import (
    CorrectionNotAvailableError,
    InvoiceSubstitutedError,
    MissingIssueDataError,
    PaymentExceedsPendingError,
    PhaseNotAvailableError,
    RefundExceedsOverpaidError,
)


class MissingIssueDataProblem(Problem):
    """422 `/problemas/faltan-datos-obligatorios`: lo que falta para emitir (RN-F-06)."""

    type: Literal["/problemas/faltan-datos-obligatorios"]
    status: Literal[422]
    missing: list[MissingIssueFieldValue]


class IssueSummaryOutdatedProblem(Problem):
    """409 `/problemas/resumen-de-emision-desactualizado`: no se ha emitido; el resumen nuevo."""

    type: Literal["/problemas/resumen-de-emision-desactualizado"]
    status: Literal[409]
    summary: IssueSummaryOut


class PhaseNotAvailableProblem(Problem):
    """409 `/problemas/fase-no-disponible`: por qué esa fase no se puede preparar ahora."""

    type: Literal["/problemas/fase-no-disponible"]
    status: Literal[409]
    reason: PhaseUnavailableValue


class PaymentExceedsPendingProblem(Problem):
    """409 `/problemas/cobro-superior-al-pendiente`: lo que queda por cobrar (RN-F-10)."""

    type: Literal["/problemas/cobro-superior-al-pendiente"]
    status: Literal[409]
    pending: MoneyText


class RefundExceedsOverpaidProblem(Problem):
    """409 `/problemas/devolucion-superior-a-lo-cobrado-de-mas`: lo que hay que devolver."""

    type: Literal["/problemas/devolucion-superior-a-lo-cobrado-de-mas"]
    status: Literal[409]
    refundable: MoneyText


class InvoiceSubstitutedProblem(Problem):
    """409 `/problemas/factura-ya-sustituida`: la que la sustituye."""

    type: Literal["/problemas/factura-ya-sustituida"]
    status: Literal[409]
    substituted_by: UUID


class CorrectionNotAvailableProblem(Problem):
    """409 `/problemas/correccion-no-disponible`: por qué no se puede preparar."""

    type: Literal["/problemas/correccion-no-disponible"]
    status: Literal[409]
    reason: CorrectionObstacleValue
    extra_vat: MoneyText | None = Field(
        description="Con `vat_increase`, el IVA que ingresa el profesional."
    )


async def _missing_issue_data(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, MissingIssueDataError):
        raise exc
    status, slug, title = domain_problem(exc)
    return problem_response(status, slug, title, extra={"missing": list(exc.missing)})


async def _summary_outdated(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, IssueSummaryOutdatedError):
        raise exc
    status, slug, title = domain_problem(exc)
    summary = issue_summary_out(exc.summary).model_dump(mode="json")
    return problem_response(status, slug, title, extra={"summary": summary})


async def _phase_not_available(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, PhaseNotAvailableError):
        raise exc
    status, slug, title = domain_problem(exc)
    return problem_response(status, slug, title, extra={"reason": exc.reason})


async def _payment_exceeds_pending(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, PaymentExceedsPendingError):
        raise exc
    status, slug, title = domain_problem(exc)
    return problem_response(status, slug, title, extra={"pending": str(exc.pending.amount)})


async def _refund_exceeds_overpaid(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RefundExceedsOverpaidError):
        raise exc
    status, slug, title = domain_problem(exc)
    return problem_response(status, slug, title, extra={"refundable": str(exc.refundable.amount)})


async def _invoice_substituted(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, InvoiceSubstitutedError):
        raise exc
    status, slug, title = domain_problem(exc)
    return problem_response(status, slug, title, extra={"substituted_by": str(exc.substituted_by)})


async def _correction_not_available(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, CorrectionNotAvailableError):
        raise exc
    status, slug, title = domain_problem(exc)
    extra_vat = None if exc.extra_vat is None else str(exc.extra_vat.amount)
    return problem_response(
        status, slug, title, extra={"reason": exc.reason, "extra_vat": extra_vat}
    )


def install_invoice_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(PaymentExceedsPendingError, _payment_exceeds_pending)
    app.add_exception_handler(RefundExceedsOverpaidError, _refund_exceeds_overpaid)
    app.add_exception_handler(InvoiceSubstitutedError, _invoice_substituted)
    app.add_exception_handler(CorrectionNotAvailableError, _correction_not_available)
    app.add_exception_handler(MissingIssueDataError, _missing_issue_data)
    app.add_exception_handler(IssueSummaryOutdatedError, _summary_outdated)
    app.add_exception_handler(PhaseNotAvailableError, _phase_not_available)

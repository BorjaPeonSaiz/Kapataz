"""Problemas de facturas con miembros de extensión (RFC 9457, ``docs/08`` §2).

Aparte de ``errors.py``, porque el de la emisión lleva un resumen entero y sus
esquemas dependen de ese módulo.
"""

from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from kapataz.api.errors import Problem, domain_problem, problem_response
from kapataz.api.schemas.invoice_mapping import issue_summary_out
from kapataz.api.schemas.invoices import (
    IssueSummaryOut,
    MissingIssueFieldValue,
    PhaseUnavailableValue,
)
from kapataz.application.use_cases.invoices.issue_summary import IssueSummaryOutdatedError
from kapataz.domain.billing.errors import MissingIssueDataError, PhaseNotAvailableError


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


def install_invoice_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(MissingIssueDataError, _missing_issue_data)
    app.add_exception_handler(IssueSummaryOutdatedError, _summary_outdated)
    app.add_exception_handler(PhaseNotAvailableError, _phase_not_available)

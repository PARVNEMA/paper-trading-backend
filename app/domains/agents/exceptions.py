"""Domain-specific exceptions for the agents domain."""

from __future__ import annotations

from app.core.exceptions import AppException, NotFoundException


class AgentRunNotFoundException(NotFoundException):
    """Raised when an ``AgentRun`` UUID does not exist."""

    def __init__(self, run_id: str) -> None:
        super().__init__(
            detail=f"Agent run '{run_id}' not found",
            error_code="AGENT_RUN_NOT_FOUND",
        )


class AgentBudgetExceededException(AppException):
    """Raised when an agent run exceeds configured LLM call or token budgets."""

    def __init__(self, detail: str) -> None:
        super().__init__(
            status_code=429,
            detail=detail,
            error_code="AGENT_BUDGET_EXCEEDED",
        )


class NoAvailableLLMProviderException(AppException):
    """Raised when no LLM provider is configured or all providers fail."""

    def __init__(self, detail: str = "No LLM provider available") -> None:
        super().__init__(
            status_code=503,
            detail=detail,
            error_code="NO_LLM_PROVIDER",
        )

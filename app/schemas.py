"""The forms used to validate requests and describe responses."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints


MAX_QUESTION_LENGTH = 2000

QuestionText = Annotated[
    str,
    StringConstraints(
        strict=True,
        strip_whitespace=True,
        min_length=1,
        max_length=MAX_QUESTION_LENGTH,
    ),
]


class QuestionRequest(BaseModel):
    # Reject misspelled or unsupported fields instead of silently ignoring them.
    model_config = ConfigDict(extra="forbid")
    question: QuestionText
    # Optional assertion, never an authority to choose another tenant's data.
    tenant_id: UUID | None = None


class PublicQuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: QuestionText


class CompanyComparisonRequest(BaseModel):
    """The server chooses both public samples; callers cannot select tenant IDs."""
    model_config = ConfigDict(extra="forbid")


class PublicCompanyQuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company: Literal["northstar", "harbor"]
    question: QuestionText


class HealthResponse(BaseModel):
    status: str


class TokenUsage(BaseModel):
    """Actual generation usage reported by the provider, never an estimate."""
    input_tokens: int
    output_tokens: int
    total_tokens: int


class AnswerResponse(BaseModel):
    answer: str
    model: str
    request_id: str
    elapsed_ms: float
    cache_status: Literal["exact_hit", "semantic_hit", "miss", "bypass"] = "bypass"
    cache_reason: str = "unscoped_request"
    semantic_reason: str = "not_attempted"
    usage: TokenUsage | None = None
    response_origin: Literal["cache", "llm", "policy", "demo", "sample"] | None = None
    llm_calls: int | None = None
    llm_calls_saved: int | None = None
    estimated_tokens_saved: int | None = None
    savings_basis: Literal["prior_provider_usage", "character_estimate"] | None = None


class ErrorResponse(BaseModel):
    detail: str

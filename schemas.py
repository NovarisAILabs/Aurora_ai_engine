"""Pydantic JSON contracts for AURORA Creation Engine requests and blueprints."""

import json
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, model_validator

EngineType = Literal["spreadsheet", "presentation", "document", "design", "image", "video", "code"]


class ChartSpec(BaseModel):
    """A chart blueprint shared by spreadsheet and design engines."""

    type: Literal["bar", "line", "pie", "doughnut"] = "bar"
    title: Optional[str] = None
    labels: List[str] = Field(default_factory=list)
    series: List[float] = Field(default_factory=list)


class StatSummary(BaseModel):
    """Deterministic aggregate produced by the math engine."""

    count: int = 0
    sum: float = 0.0
    mean: float = 0.0
    min: float = 0.0
    max: float = 0.0
    median: float = 0.0
    std_dev: float = 0.0


class CreationRequest(BaseModel):
    """Payload accepted by POST /api/v1/create."""

    engine_type: EngineType
    title: str = Field(min_length=1, max_length=200)
    data: Dict[str, Any] = Field(default_factory=dict)
    theme: Optional[Dict[str, Any]] = None
    allow_paid_inference: bool = False

    @model_validator(mode="after")
    def enforce_payload_limit(self):
        size = len(json.dumps(self.model_dump(mode="json"), ensure_ascii=False).encode("utf-8"))
        if size > 1_800_000:
            raise ValueError("Creation payload exceeds the 1.8 MB limit.")
        return self


class CreationMetadata(BaseModel):
    """Post-build report attached to every artifact."""

    engine: EngineType
    rows_processed: int = 0
    calculations_performed: List[str] = Field(default_factory=list)
    validation_passed: bool = True
    file_size_bytes: int = 0
    duration_ms: int = 0



class WorkflowTask(BaseModel):
    """One bounded task in a multi-artifact creation workflow."""

    engine_type: EngineType
    title: str = Field(min_length=1, max_length=200)
    data: Dict[str, Any] = Field(default_factory=dict)
    theme: Optional[Dict[str, Any]] = None
    allow_paid_inference: bool = False


class WorkflowCreationRequest(BaseModel):
    """A small sequential workflow that returns all artifacts in one ZIP."""

    title: str = Field(default="AURORA creation bundle", min_length=1, max_length=200)
    tasks: List[WorkflowTask] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def enforce_workflow_limits(self):
        size = len(json.dumps(self.model_dump(mode="json"), ensure_ascii=False).encode("utf-8"))
        if size > 1_800_000:
            raise ValueError("Workflow payload exceeds the 1.8 MB limit.")
        return self


class AsyncCreationRequest(BaseModel):
    """Submit a single smart/structured artifact or a bounded multi-engine workflow."""

    job_type: Literal["artifact", "workflow"] = "artifact"
    mode: Literal["smart", "structured"] = "smart"
    engine_type: Optional[EngineType] = None
    title: str = Field(default="AURORA creation job", min_length=1, max_length=200)
    prompt: Optional[str] = Field(default=None, max_length=2000)
    data: Dict[str, Any] = Field(default_factory=dict)
    theme: Optional[Dict[str, Any]] = None
    allow_paid_inference: bool = False
    require_ai_video: bool = False
    tasks: Optional[List[WorkflowTask]] = None

    @model_validator(mode="after")
    def validate_job_shape(self):
        if self.job_type == "workflow":
            if not self.tasks or not 1 <= len(self.tasks) <= 6:
                raise ValueError("Workflow jobs require between 1 and 6 tasks.")
        else:
            if not self.engine_type:
                raise ValueError("Artifact jobs require engine_type.")
            if self.mode == "smart" and not (self.prompt or "").strip():
                raise ValueError("Smart artifact jobs require a prompt.")
            if self.mode == "structured" and not self.data:
                raise ValueError("Structured artifact jobs require data.")
        size = len(json.dumps(self.model_dump(mode="json"), ensure_ascii=False).encode("utf-8"))
        if size > 1_800_000:
            raise ValueError("Job payload exceeds the 1.8 MB limit.")
        return self


class ResearchSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    max_results: int = Field(default=10, ge=1, le=20)


class ResearchPackRequest(BaseModel):
    """Build a source-grounded report, slide deck and workbook from one search."""

    query: str = Field(min_length=1, max_length=500)
    max_results: int = Field(default=8, ge=1, le=10)
    document_format: Literal["docx", "pdf"] = "pdf"
    include_presentation: bool = True
    include_spreadsheet: bool = True


class TranslationRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    target_language: str = Field(min_length=2, max_length=12)
    source_language: str = Field(default="auto", min_length=2, max_length=12)


class TranslationBatchRequest(BaseModel):
    texts: List[str] = Field(min_length=1, max_length=50)
    target_language: str = Field(min_length=2, max_length=12)
    source_language: str = Field(default="auto", min_length=2, max_length=12)


class LanguageDetectionRequest(BaseModel):
    text: str = Field(min_length=3, max_length=20000)


class LessonRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=240)
    level: Literal["beginner", "intermediate", "advanced"] = "beginner"
    objectives: List[str] = Field(default_factory=list, max_length=8)
    source_material: str = Field(default="", max_length=12000)


class QuizRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=240)
    source_material: str = Field(default="", max_length=12000)
    question_count: int = Field(default=5, ge=1, le=20)


class SupportAnswerRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    knowledge: List[Dict[str, Any]] = Field(min_length=1, max_length=200)
    max_sources: int = Field(default=3, ge=1, le=5)


class BusinessMetricsRequest(BaseModel):
    metrics: List[Dict[str, Any]] = Field(min_length=1, max_length=500)


class AgentPlanRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=1000)
    actions: List[str] = Field(min_length=1, max_length=12)


class SpeechRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    voice: str = Field(default="en-US-AriaNeural", min_length=3, max_length=80)
    rate: str = Field(default="+0%", pattern=r"^[+-]?(?:[0-9]|[1-9][0-9]|100)%$")


class TranslationDocumentRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    target_language: str = Field(min_length=2, max_length=12)
    source_language: str = Field(default="auto", min_length=2, max_length=12)
    title: str = Field(default="Translated document", min_length=1, max_length=160)
    document_format: Literal["docx", "pdf"] = "docx"
    include_original: bool = False


AGENT_WORKFLOW_ACTIONS = Literal[
    "aurora.math.evaluate", "aurora.math.summarize",
    "aurora.education.lesson", "aurora.education.quiz",
    "aurora.business.metrics", "aurora.support.answer",
]


class AgentWorkflowStepRequest(BaseModel):
    """One allowlisted, side-effect-free internal operation in an agent workflow."""
    action: AGENT_WORKFLOW_ACTIONS
    input: Dict[str, Any] = Field(default_factory=dict)
    requires_approval: bool = False

    @model_validator(mode="after")
    def limit_input_size(self):
        size = len(json.dumps(self.input, ensure_ascii=False).encode("utf-8"))
        if size > 100_000:
            raise ValueError("Agent step input exceeds the 100 KB limit.")
        return self


class AgentWorkflowSubmissionRequest(BaseModel):
    """A durable sequence of bounded internal tool calls."""
    goal: str = Field(min_length=1, max_length=1000)
    steps: List[AgentWorkflowStepRequest] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def limit_workflow_size(self):
        size = len(json.dumps(self.model_dump(mode="json"), ensure_ascii=False).encode("utf-8"))
        if size > 500_000:
            raise ValueError("Agent workflow exceeds the 500 KB limit.")
        return self


class AgentTaskSubmissionRequest(BaseModel):
    """A bounded creation job that cannot start until its tenant approves it."""
    goal: str = Field(min_length=1, max_length=1000)
    request: AsyncCreationRequest

    @model_validator(mode="after")
    def block_paid_inference(self):
        if self.request.allow_paid_inference:
            raise ValueError("Agent approval workflows do not accept paid-inference requests.")
        if self.request.tasks and any(task.allow_paid_inference for task in self.request.tasks):
            raise ValueError("Agent approval workflows do not accept paid-inference tasks.")
        return self


class WebhookSubscriptionRequest(BaseModel):
    """HTTPS endpoint for signed job lifecycle notifications."""
    url: str = Field(min_length=12, max_length=2048)


class AgentWorkflowPlanRequest(BaseModel):
    """Natural-language goal and caller-supplied facts for deterministic planning."""
    goal: str = Field(min_length=1, max_length=1000)
    inputs: Dict[str, Any] = Field(default_factory=dict)
    approval_checkpoints: bool = False

    @model_validator(mode="after")
    def limit_planner_inputs(self):
        size = len(json.dumps(self.inputs, ensure_ascii=False).encode("utf-8"))
        if size > 100_000:
            raise ValueError("Planner inputs exceed the 100 KB limit.")
        return self

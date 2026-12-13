"""Small Python client for the standalone AURORA Creation Engine HTTP API."""
from __future__ import annotations

import time
from dataclasses import dataclass
from email.message import Message
from typing import Any
from urllib.parse import urljoin

import requests


class AuroraAPIError(RuntimeError):
    def __init__(self, status_code: int, message: str, request_id: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.request_id = request_id


@dataclass
class Artifact:
    content: bytes
    filename: str
    media_type: str
    headers: dict[str, str]


class AuroraClient:
    def __init__(self, base_url: str, api_key: str | None = None, timeout: float = 120.0,
                 session: requests.Session | None = None):
        self.base_url = base_url.rstrip("/") + "/"
        self.timeout = timeout
        self.session = session or requests.Session()
        self._owns_session = session is None
        self.headers = {"X-API-Key": api_key} if api_key else {}

    def close(self) -> None:
        if self._owns_session:
            self.session.close()

    def __enter__(self) -> "AuroraClient":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def _url(self, path: str) -> str:
        return urljoin(self.base_url, path.lstrip("/"))

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        headers = {**self.headers, **kwargs.pop("headers", {})}
        response = self.session.request(
            method, self._url(path), headers=headers, timeout=kwargs.pop("timeout", self.timeout), **kwargs
        )
        if not response.ok:
            try:
                body = response.json()
                message = str(body.get("detail") or body.get("message") or response.reason)
            except (ValueError, AttributeError):
                message = response.reason or "AURORA request failed"
            raise AuroraAPIError(response.status_code, message, response.headers.get("X-Request-ID"))
        return response

    @staticmethod
    def _artifact(response: requests.Response) -> Artifact:
        message = Message()
        message["Content-Disposition"] = response.headers.get("Content-Disposition", "")
        filename = message.get_filename() or "aurora-artifact"
        return Artifact(
            content=response.content,
            filename=filename,
            media_type=response.headers.get("Content-Type", "application/octet-stream"),
            headers={key: value for key, value in response.headers.items() if key.lower().startswith("x-aurora-") or key.lower() == "x-request-id"},
        )

    def capabilities(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/capabilities").json()

    def engines(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/engines").json()

    def providers(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/providers").json()

    def usage(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/usage").json()

    def create(self, payload: dict[str, Any]) -> Artifact:
        return self._artifact(self._request("POST", "/api/v1/create", json=payload))

    def smart_create(self, engine_type: str, prompt: str, **options: Any) -> Artifact:
        payload = {"engine_type": engine_type, "prompt": prompt, **options}
        return self._artifact(self._request("POST", "/api/v1/smart-create", json=payload))

    def submit_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/v1/jobs", json=payload).json()

    def get_job(self, job_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/v1/jobs/{job_id}").json()

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/api/v1/jobs/{job_id}").json()

    def download_job(self, job_id: str) -> Artifact:
        return self._artifact(self._request("GET", f"/api/v1/jobs/{job_id}/download"))

    def translate(self, text: str, target_language: str, source_language: str = "auto") -> dict[str, Any]:
        return self._request("POST", "/api/v1/translate", json={
            "text": text, "target_language": target_language, "source_language": source_language,
        }).json()

    def translate_document(self, text: str, target_language: str, source_language: str = "auto", **options: Any) -> Artifact:
        payload = {"text": text, "target_language": target_language, "source_language": source_language, **options}
        return self._artifact(self._request("POST", "/api/v1/translate/document", json=payload))

    def translate_file(self, file_path: str, target_language: str, source_language: str = "auto", output_format: str = "docx", include_original: bool = False) -> Artifact:
        with open(file_path, "rb") as handle:
            response = self._request("POST", "/api/v1/translate/file", files={"file": (file_path.rsplit("/", 1)[-1], handle)}, data={"target_language": target_language, "source_language": source_language, "output_format": output_format, "include_original": str(include_original).lower()})
        return self._artifact(response)

    def translate_batch(self, texts: list[str], target_language: str, source_language: str = "auto") -> dict[str, Any]:
        return self._request("POST", "/api/v1/translate/batch", json={
            "texts": texts, "target_language": target_language, "source_language": source_language,
        }).json()

    def detect_language(self, text: str) -> dict[str, Any]:
        return self._request("POST", "/api/v1/translate/detect", json={"text": text}).json()

    def translation_languages(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/translate/languages").json()

    def education_lesson(self, topic: str, level: str = "beginner", **options: Any) -> dict[str, Any]:
        return self._request("POST", "/api/v1/education/lesson", json={"topic": topic, "level": level, **options}).json()

    def education_quiz(self, topic: str, **options: Any) -> dict[str, Any]:
        return self._request("POST", "/api/v1/education/quiz", json={"topic": topic, **options}).json()

    def support_answer(self, question: str, knowledge: list[dict[str, Any]], max_sources: int = 3) -> dict[str, Any]:
        return self._request("POST", "/api/v1/support/answer", json={"question": question, "knowledge": knowledge, "max_sources": max_sources}).json()

    def analyze_business_metrics(self, metrics: list[dict[str, Any]]) -> dict[str, Any]:
        return self._request("POST", "/api/v1/business/metrics", json={"metrics": metrics}).json()

    def plan_agent_task(self, goal: str, actions: list[str]) -> dict[str, Any]:
        return self._request("POST", "/api/v1/agents/plan", json={"goal": goal, "actions": actions}).json()

    def synthesize_speech(self, text: str, voice: str = "en-US-AriaNeural", rate: str = "+0%") -> Artifact:
        return self._artifact(self._request("POST", "/api/v1/audio/speech", json={
            "text": text, "voice": voice, "rate": rate,
        }))

    def transcribe_audio(self, media_ref: str, allow_paid_inference: bool = False) -> dict[str, Any]:
        return self._request("POST", "/api/v1/audio/transcribe", data={
            "media_ref": media_ref, "allow_paid_inference": str(allow_paid_inference).lower(),
        }).json()

    def research_pack(self, query: str, **options: Any) -> Artifact:
        return self._artifact(self._request("POST", "/api/v1/research/pack", json={"query": query, **options}))

    def research(self, query: str, max_results: int = 10) -> dict[str, Any]:
        return self._request(
            "POST", "/api/v1/research/search",
            json={"query": query, "max_results": max_results},
        ).json()

    def wait_for_job(self, job_id: str, timeout: float = 600.0, poll_interval: float = 1.0) -> Artifact:
        deadline = time.monotonic() + max(1.0, timeout)
        while time.monotonic() < deadline:
            status = self.get_job(job_id)
            if status["state"] == "completed":
                return self.download_job(job_id)
            if status["state"] in {"failed", "cancelled"}:
                raise AuroraAPIError(500, status.get("error") or f"Job ended as {status['state']}")
            time.sleep(max(0.2, poll_interval))
        raise TimeoutError(f"AURORA job {job_id} did not finish before the client timeout.")

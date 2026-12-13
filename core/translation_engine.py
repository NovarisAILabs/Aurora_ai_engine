"""Provider-backed multilingual translation and local language identification.

Translation text is sent only to providers explicitly configured by the operator.
The service reports provider coverage and never claims universal language support.
"""
from __future__ import annotations

import concurrent.futures
import os
import re
from typing import Any

import requests

MAX_TEXT_CHARS = 20_000
TIMEOUT_SECONDS = 20


class TranslationUnavailable(RuntimeError):
    pass


class TranslationProviderError(RuntimeError):
    pass


def configured_translation_providers() -> list[str]:
    providers = []
    if os.getenv("DEEPL_API_KEY"):
        providers.append("deepl")
    if os.getenv("GOOGLE_TRANSLATE_API_KEY"):
        providers.append("google")
    if os.getenv("LIBRETRANSLATE_URL"):
        providers.append("libretranslate")
    if os.getenv("AZURE_TRANSLATOR_KEY"):
        providers.append("azure")
    return providers


def _detect_google(text: str) -> dict[str, Any]:
    response = requests.post(
        "https://translation.googleapis.com/language/translate/v2/detect",
        params={"key": os.environ["GOOGLE_TRANSLATE_API_KEY"]},
        json={"q": text[:5000]}, timeout=TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    item = response.json()["data"]["detections"][0][0]
    return {"language": str(item["language"]).lower(), "confidence": float(item.get("confidence", 0.0)), "method": "google-translation-detect"}


def _detect_libre(text: str) -> dict[str, Any]:
    payload: dict[str, Any] = {"q": text[:5000]}
    key = os.getenv("LIBRETRANSLATE_API_KEY")
    if key:
        payload["api_key"] = key
    response = requests.post(f"{os.environ['LIBRETRANSLATE_URL'].rstrip('/')}/detect", json=payload, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    items = response.json()
    if not items:
        raise ValueError("LibreTranslate could not identify the language.")
    item = max(items, key=lambda x: float(x.get("confidence", 0.0)))
    return {"language": str(item["language"]).lower(), "confidence": float(item.get("confidence", 0.0)), "method": "libretranslate-detect"}


def _detect_with_providers(text: str) -> dict[str, Any] | None:
    detectors = {"google": _detect_google, "libretranslate": _detect_libre}
    for provider in configured_translation_providers():
        detector = detectors.get(provider)
        if detector is None:
            continue
        try:
            return detector(text)
        except Exception:
            continue
    return None


def detect_language(text: str, prefer_provider: bool = False) -> dict[str, Any]:
    cleaned = str(text or "").strip()
    if len(cleaned) < 3:
        raise ValueError("Provide at least three characters for language detection.")
    if prefer_provider:
        remote = _detect_with_providers(cleaned[:5000])
        if remote is not None:
            return remote
    local_result: dict[str, Any] | None = None
    try:
        from langdetect import DetectorFactory, detect_langs
        DetectorFactory.seed = 0
        guesses = detect_langs(cleaned[:5000])
        if guesses:
            best = guesses[0]
            local_result = {"language": str(best.lang), "confidence": round(float(best.prob), 4), "method": "langdetect"}
            if local_result["confidence"] >= 0.70:
                return local_result
    except ImportError:
        pass
    except Exception:
        pass
    remote = _detect_with_providers(cleaned[:5000])
    if remote is not None:
        return remote
    if local_result is not None:
        return local_result
    if not configured_translation_providers():
        raise TranslationUnavailable("Local language detection is unavailable and no translation provider is configured for fallback detection.")
    raise ValueError("Language could not be identified reliably. Provide source_language explicitly or configure another detection provider.")

def _validate_text(text: str) -> str:
    value = str(text or "").strip()
    if not value:
        raise ValueError("Translation text is required.")
    if len(value) > MAX_TEXT_CHARS:
        raise ValueError(f"Translation text is limited to {MAX_TEXT_CHARS} characters per item.")
    return value


def _validate_code(code: str, field: str) -> str:
    value = str(code or "").strip()
    if not re.fullmatch(r"[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})?", value):
        raise ValueError(f"{field} must be a language code such as en, fr, pt-BR or zh-CN.")
    return value.replace("_", "-")


def _deepl_code(code: str) -> str:
    normalized = code.replace("-", "-").upper()
    return {"EN": "EN-US", "PT": "PT-PT", "ZH": "ZH"}.get(normalized, normalized)


def _translate_deepl(text: str, source: str, target: str) -> dict[str, Any]:
    key = os.environ["DEEPL_API_KEY"]
    base = os.getenv("DEEPL_API_BASE", "https://api-free.deepl.com").rstrip("/")
    data: dict[str, Any] = {"text": text, "target_lang": _deepl_code(target)}
    if source != "auto":
        data["source_lang"] = _deepl_code(source)
    response = requests.post(f"{base}/v2/translate", headers={"Authorization": f"DeepL-Auth-Key {key}"}, data=data, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    body = response.json()
    item = (body.get("translations") or [])[0]
    return {"text": item["text"], "detected_source_language": str(item.get("detected_source_language") or "").lower() or None}


def _translate_google(text: str, source: str, target: str) -> dict[str, Any]:
    response = requests.post(
        "https://translation.googleapis.com/language/translate/v2",
        params={"key": os.environ["GOOGLE_TRANSLATE_API_KEY"]},
        json={"q": text, "target": target, **({"source": source} if source != "auto" else {})},
        timeout=TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    item = response.json()["data"]["translations"][0]
    return {"text": item["translatedText"], "detected_source_language": item.get("detectedSourceLanguage")}


def _translate_azure(text: str, source: str, target: str) -> dict[str, Any]:
    base = os.getenv("AZURE_TRANSLATOR_ENDPOINT", "https://api.cognitive.microsofttranslator.com").rstrip("/")
    params = {"api-version": "3.0", "to": target}
    if source != "auto":
        params["from"] = source
    headers = {
        "Ocp-Apim-Subscription-Key": os.environ["AZURE_TRANSLATOR_KEY"],
        "Content-Type": "application/json",
    }
    region = os.getenv("AZURE_TRANSLATOR_REGION")
    if region:
        headers["Ocp-Apim-Subscription-Region"] = region
    response = requests.post(f"{base}/translate", params=params, headers=headers, json=[{"text": text}], timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    item = response.json()[0]
    detected = (item.get("detectedLanguage") or {}).get("language")
    return {"text": item["translations"][0]["text"], "detected_source_language": detected}


def _translate_libre(text: str, source: str, target: str) -> dict[str, Any]:
    base = os.environ["LIBRETRANSLATE_URL"].rstrip("/")
    payload: dict[str, Any] = {"q": text, "source": source, "target": target, "format": "text"}
    key = os.getenv("LIBRETRANSLATE_API_KEY")
    if key:
        payload["api_key"] = key
    response = requests.post(f"{base}/translate", json=payload, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    item = response.json()
    detected = item.get("detectedLanguage") or {}
    return {"text": item["translatedText"], "detected_source_language": detected.get("language") if isinstance(detected, dict) else None}


def translate_text(text: str, target_language: str, source_language: str = "auto") -> dict[str, Any]:
    value = _validate_text(text)
    target = _validate_code(target_language, "target_language")
    source = "auto" if str(source_language).strip().lower() == "auto" else _validate_code(source_language, "source_language")
    if source == "auto":
        try:
            detected = detect_language(value)
        except ValueError:
            detected = {"language": "und", "confidence": 0.0, "method": "provider-fallback"}
    else:
        detected = {"language": source.lower(), "confidence": 1.0, "method": "provided"}
    providers = configured_translation_providers()
    if not providers:
        raise TranslationUnavailable("No translation provider is configured. Set DEEPL_API_KEY, GOOGLE_TRANSLATE_API_KEY, AZURE_TRANSLATOR_KEY or LIBRETRANSLATE_URL.")
    calls = {"deepl": _translate_deepl, "google": _translate_google, "libretranslate": _translate_libre, "azure": _translate_azure}
    errors: dict[str, str] = {}
    for provider in providers:
        try:
            result = calls[provider](value, source, target)
            provider_detected = (result.get("detected_source_language") or "").lower() or None
            actual_source = source.lower() if source != "auto" else (provider_detected or detected["language"])
            detection_report = detected
            if source == "auto" and provider_detected and provider_detected != detected["language"]:
                detection_report = {
                    "language": provider_detected,
                    "confidence": None,
                    "method": f"{provider}-translation-provider",
                    "local_guess": detected,
                }
            return {
                "translated_text": str(result["text"]),
                "source_language": actual_source,
                "target_language": target,
                "source_language_detection": detection_report,
                "provider": provider,
                "fallback_providers_tried": list(errors),
            }
        except Exception as exc:
            errors[provider] = type(exc).__name__
    raise TranslationProviderError("All configured translation providers failed. Check credentials, quotas and supported language pairs.")


def list_languages() -> dict[str, Any]:
    providers = configured_translation_providers()
    if not providers:
        raise TranslationUnavailable("No translation provider is configured.")
    languages: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}
    for provider in providers:
        try:
            if provider == "deepl":
                base = os.getenv("DEEPL_API_BASE", "https://api-free.deepl.com").rstrip("/")
                response = requests.get(f"{base}/v2/languages", headers={"Authorization": f"DeepL-Auth-Key {os.environ['DEEPL_API_KEY']}"}, params={"type": "target"}, timeout=TIMEOUT_SECONDS)
                response.raise_for_status()
                items = response.json()
                parsed = [{"code": x["language"].lower(), "name": x["name"]} for x in items]
            elif provider == "google":
                response = requests.get("https://translation.googleapis.com/language/translate/v2/languages", params={"key": os.environ["GOOGLE_TRANSLATE_API_KEY"], "target": "en"}, timeout=TIMEOUT_SECONDS)
                response.raise_for_status()
                parsed = [{"code": x["language"].lower(), "name": x.get("name", x["language"])} for x in response.json()["data"]["languages"]]
            elif provider == "azure":
                base = os.getenv("AZURE_TRANSLATOR_ENDPOINT", "https://api.cognitive.microsofttranslator.com").rstrip("/")
                response = requests.get(f"{base}/languages", params={"api-version": "3.0", "scope": "translation"}, timeout=TIMEOUT_SECONDS)
                response.raise_for_status()
                body = response.json().get("translation", {})
                parsed = [{"code": code.lower(), "name": item.get("name", code)} for code, item in body.items()]
            else:
                base = os.environ["LIBRETRANSLATE_URL"].rstrip("/")
                response = requests.get(f"{base}/languages", timeout=TIMEOUT_SECONDS)
                response.raise_for_status()
                parsed = [{"code": x["code"].lower(), "name": x["name"]} for x in response.json()]
            for item in parsed:
                entry = languages.setdefault(item["code"], {"code": item["code"], "name": item["name"], "providers": []})
                entry["providers"].append(provider)
        except Exception as exc:
            errors[provider] = type(exc).__name__
    if not languages and errors:
        raise TranslationProviderError("Configured translation providers could not return their language catalogues.")
    return {"languages": sorted(languages.values(), key=lambda x: x["name"].casefold()), "provider_errors": errors, "coverage_note": "Language availability varies by provider and language pair; this list is the union of successfully queried provider catalogues."}


def translate_batch(texts: list[str], target_language: str, source_language: str = "auto") -> dict[str, Any]:
    """Translate a bounded batch independently, preserving input order and partial success."""
    if not texts or len(texts) > 50:
        raise ValueError("Batch translation requires between 1 and 50 text items.")
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(5, len(texts))) as pool:
        futures = [pool.submit(translate_text, text, target_language, source_language) for text in texts]
        results: list[dict[str, Any]] = []
        for index, future in enumerate(futures):
            try:
                results.append({"index": index, "status": "completed", **future.result()})
            except (ValueError, TranslationUnavailable, TranslationProviderError) as exc:
                results.append({
                    "index": index,
                    "status": "failed",
                    "error": str(exc)[:240] or "Translation failed for this item.",
                })
            except Exception:
                results.append({
                    "index": index,
                    "status": "failed",
                    "error": "Translation failed unexpectedly for this item.",
                })
    succeeded = sum(item["status"] == "completed" for item in results)
    return {
        "count": len(results),
        "succeeded": succeeded,
        "failed": len(results) - succeeded,
        "results": results,
    }



def extract_document_text(filename: str, content: bytes) -> str:
    """Extract bounded plain text from TXT, DOCX or PDF input for translation."""
    from io import BytesIO

    name = str(filename or "").lower()
    if not content or len(content) > 8 * 1024 * 1024:
        raise ValueError("Upload a non-empty document no larger than 8 MB.")
    if name.endswith(".txt"):
        try:
            extracted = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("Text uploads must use UTF-8 encoding.") from exc
    elif name.endswith(".docx"):
        try:
            from docx import Document
            document = Document(BytesIO(content))
            parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
            for table in document.tables:
                for row in table.rows:
                    parts.append(" | ".join(cell.text.strip() for cell in row.cells if cell.text.strip()))
            extracted = "\n".join(parts)
        except Exception as exc:
            raise ValueError("The uploaded DOCX file could not be read.") from exc
    elif name.endswith(".pdf"):
        try:
            from pypdf import PdfReader
            reader = PdfReader(BytesIO(content), strict=False)
            if len(reader.pages) > 100:
                raise ValueError("PDF translation is limited to 100 pages.")
            extracted = "\n".join((page.extract_text() or "") for page in reader.pages)
        except ImportError as exc:
            raise TranslationUnavailable("PDF text extraction is not installed on this server.") from exc
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("The uploaded PDF file could not be read.") from exc
    else:
        raise ValueError("Supported translation uploads are .txt, .docx and text-based .pdf files.")
    extracted = extracted.strip()
    if not extracted:
        raise ValueError("No selectable text was found. Scanned PDFs and image-only documents need OCR before translation.")
    if len(extracted) > MAX_TEXT_CHARS:
        raise ValueError(f"Extracted text exceeds the {MAX_TEXT_CHARS}-character translation limit.")
    return extracted

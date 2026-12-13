import pytest

from core import translation_engine as engine


def test_auto_detection_identifies_spanish():
    result = engine.detect_language("Hola, ¿cómo estás? Me alegra mucho verte hoy.")
    assert result["language"] == "es"
    assert result["method"] == "langdetect"
    assert 0 <= result["confidence"] <= 1


def test_translate_uses_configured_provider_and_auto_detection(monkeypatch):
    monkeypatch.delenv("AZURE_TRANSLATOR_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_TRANSLATE_API_KEY", "test-key")
    monkeypatch.delenv("DEEPL_API_KEY", raising=False)
    monkeypatch.delenv("LIBRETRANSLATE_URL", raising=False)
    monkeypatch.setattr(engine, "_translate_google", lambda text, source, target: {
        "text": "Bonjour tout le monde", "detected_source_language": "en"
    })
    result = engine.translate_text("Hello everyone, welcome to our meeting.", "fr", "auto")
    assert result["translated_text"] == "Bonjour tout le monde"
    assert result["source_language"] == "en"
    assert result["target_language"] == "fr"
    assert result["provider"] == "google"
    assert result["source_language_detection"]["method"] == "langdetect"


def test_translate_falls_back_to_next_configured_provider(monkeypatch):
    monkeypatch.delenv("AZURE_TRANSLATOR_KEY", raising=False)
    monkeypatch.setenv("DEEPL_API_KEY", "bad-key")
    monkeypatch.setenv("GOOGLE_TRANSLATE_API_KEY", "good-key")
    monkeypatch.delenv("LIBRETRANSLATE_URL", raising=False)
    monkeypatch.setattr(engine, "_translate_deepl", lambda *args: (_ for _ in ()).throw(RuntimeError("provider down")))
    monkeypatch.setattr(engine, "_translate_google", lambda *args: {"text": "Hola", "detected_source_language": "en"})
    result = engine.translate_text("Hello there, this is a longer sentence.", "es")
    assert result["provider"] == "google"
    assert result["fallback_providers_tried"] == ["deepl"]


def test_translate_reports_unconfigured_provider(monkeypatch):
    for key in ("DEEPL_API_KEY", "GOOGLE_TRANSLATE_API_KEY", "LIBRETRANSLATE_URL"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(engine.TranslationUnavailable):
        engine.translate_text("A sufficiently long sentence for language detection.", "fr")


def test_translation_rejects_invalid_language_code():
    with pytest.raises(ValueError):
        engine.translate_text("Hello world, this is a test.", "French language")


def test_language_catalogue_merges_provider_coverage(monkeypatch):
    monkeypatch.delenv("AZURE_TRANSLATOR_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_TRANSLATE_API_KEY", "test-key")
    monkeypatch.setenv("LIBRETRANSLATE_URL", "https://translate.example")
    monkeypatch.delenv("DEEPL_API_KEY", raising=False)
    class Response:
        def __init__(self, payload): self.payload = payload
        def raise_for_status(self): pass
        def json(self): return self.payload
    def fake_get(url, **kwargs):
        if "googleapis" in url:
            return Response({"data": {"languages": [{"language": "en", "name": "English"}, {"language": "fr", "name": "French"}]}})
        return Response([{"code": "fr", "name": "French"}, {"code": "yo", "name": "Yoruba"}])
    monkeypatch.setattr(engine.requests, "get", fake_get)
    result = engine.list_languages()
    assert {item["code"] for item in result["languages"]} == {"en", "fr", "yo"}
    yoruba = next(item for item in result["languages"] if item["code"] == "yo")
    assert yoruba["providers"] == ["libretranslate"]


def test_auto_detection_fallback_allows_provider_to_detect_short_text(monkeypatch):
    monkeypatch.setenv("GOOGLE_TRANSLATE_API_KEY", "test-key")
    monkeypatch.delenv("DEEPL_API_KEY", raising=False)
    monkeypatch.delenv("LIBRETRANSLATE_URL", raising=False)
    monkeypatch.delenv("AZURE_TRANSLATOR_KEY", raising=False)
    monkeypatch.setattr(engine, "_translate_google", lambda text, source, target: {
        "text": "Hola", "detected_source_language": "en"
    })
    result = engine.translate_text("Hi", "es", "auto")
    assert result["translated_text"] == "Hola"
    assert result["source_language_detection"]["method"] == "provider-fallback"


def test_azure_translator_adapter_uses_target_and_region(monkeypatch):
    monkeypatch.setenv("AZURE_TRANSLATOR_KEY", "azure-key")
    monkeypatch.setenv("AZURE_TRANSLATOR_REGION", "westeurope")
    captured = {}
    class Response:
        def raise_for_status(self): pass
        def json(self):
            return [{"detectedLanguage": {"language": "en"}, "translations": [{"text": "Bawo"}]}]
    def fake_post(url, **kwargs):
        captured.update(kwargs)
        return Response()
    monkeypatch.setattr(engine.requests, "post", fake_post)
    result = engine._translate_azure("Hello", "auto", "yo")
    assert result["text"] == "Bawo"
    assert captured["params"]["to"] == "yo"
    assert captured["headers"]["Ocp-Apim-Subscription-Region"] == "westeurope"


def test_groq_translation_adapter_uses_existing_planner_key(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "groq-test")
    captured = {}
    class Response:
        def raise_for_status(self): pass
        def json(self):
            return {"choices": [{"message": {"content": "Hola"}}]}
    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return Response()
    monkeypatch.setattr(engine.requests, "post", fake_post)
    result = engine._translate_groq("Hello", "en", "es")
    assert result["text"] == "Hola"
    assert captured["headers"]["Authorization"] == "Bearer groq-test"
    assert "Translate the supplied text" in captured["json"]["messages"][1]["content"]


def test_gemini_only_provider_has_no_fabricated_language_catalogue(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test")
    for key in ("DEEPL_API_KEY", "GOOGLE_TRANSLATE_API_KEY", "LIBRETRANSLATE_URL", "AZURE_TRANSLATOR_KEY"):
        monkeypatch.delenv(key, raising=False)
    result = engine.list_languages()
    assert result["languages"] == []
    assert result["providers_without_public_catalogue"] == ["gemini"]


def test_language_detection_is_repeatable_for_same_input():
    text = "Bonjour, je m'appelle Marie. Je suis heureuse de vous rencontrer aujourd'hui."
    first = engine.detect_language(text)
    second = engine.detect_language(text)
    assert first == second

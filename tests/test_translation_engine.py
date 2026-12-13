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
    assert result["source_language_detection"]["method"] == "google-translation-provider"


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



def test_low_confidence_local_detection_uses_google_provider(monkeypatch):
    monkeypatch.setenv("GOOGLE_TRANSLATE_API_KEY", "test-key")
    monkeypatch.delenv("LIBRETRANSLATE_URL", raising=False)
    monkeypatch.delenv("DEEPL_API_KEY", raising=False)
    monkeypatch.delenv("AZURE_TRANSLATOR_KEY", raising=False)
    import langdetect
    monkeypatch.setattr(langdetect, "detect_langs", lambda text: [type("Guess", (), {"lang": "en", "prob": 0.42})()])
    class Response:
        def raise_for_status(self): pass
        def json(self):
            return {"data": {"detections": [[{"language": "yo", "confidence": 0.97, "isReliable": True}]]}}
    monkeypatch.setattr(engine.requests, "post", lambda *args, **kwargs: Response())
    result = engine.detect_language("E kaaro, bawo ni gbogbo yin se wa loni?")
    assert result["language"] == "yo"
    assert result["method"] == "google-translation-detect"


def test_provider_detection_fallback_when_local_detector_missing(monkeypatch):
    monkeypatch.setenv("LIBRETRANSLATE_URL", "https://translate.example")
    monkeypatch.delenv("GOOGLE_TRANSLATE_API_KEY", raising=False)
    monkeypatch.delenv("DEEPL_API_KEY", raising=False)
    monkeypatch.delenv("AZURE_TRANSLATOR_KEY", raising=False)
    import builtins
    original_import = builtins.__import__
    def import_without_langdetect(name, *args, **kwargs):
        if name == "langdetect":
            raise ImportError("not installed")
        return original_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", import_without_langdetect)
    class Response:
        def raise_for_status(self): pass
        def json(self): return [{"language": "ig", "confidence": 0.91}]
    monkeypatch.setattr(engine.requests, "post", lambda *args, **kwargs: Response())
    result = engine.detect_language("Ndewo, kedu ka i mere taa?")
    assert result["language"] == "ig"
    assert result["method"] == "libretranslate-detect"


def test_explicit_detection_prefers_configured_provider_over_local_guess(monkeypatch):
    monkeypatch.setenv("GOOGLE_TRANSLATE_API_KEY", "test-key")
    monkeypatch.delenv("LIBRETRANSLATE_URL", raising=False)
    monkeypatch.delenv("DEEPL_API_KEY", raising=False)
    monkeypatch.delenv("AZURE_TRANSLATOR_KEY", raising=False)
    import langdetect
    monkeypatch.setattr(langdetect, "detect_langs", lambda text: [type("Guess", (), {"lang": "en", "prob": 0.99})()])
    class Response:
        def raise_for_status(self): pass
        def json(self): return {"data": {"detections": [[{"language": "yo", "confidence": 0.98}]]}}
    monkeypatch.setattr(engine.requests, "post", lambda *args, **kwargs: Response())
    result = engine.detect_language("E kaaro, bawo ni gbogbo yin se wa loni?", prefer_provider=True)
    assert result["language"] == "yo"
    assert result["method"] == "google-translation-detect"

def test_translation_reports_provider_detection_when_it_overrides_local_guess(monkeypatch):
    monkeypatch.setenv("GOOGLE_TRANSLATE_API_KEY", "test-key")
    monkeypatch.delenv("DEEPL_API_KEY", raising=False)
    monkeypatch.delenv("LIBRETRANSLATE_URL", raising=False)
    monkeypatch.delenv("AZURE_TRANSLATOR_KEY", raising=False)
    monkeypatch.setattr(engine, "detect_language", lambda text: {"language": "en", "confidence": 0.91, "method": "langdetect"})
    monkeypatch.setattr(engine, "_translate_google", lambda *args: {"text": "Hello", "detected_source_language": "es"})
    result = engine.translate_text("Hola, buenos días", "fr", "auto")
    assert result["source_language"] == "es"
    assert result["source_language_detection"]["method"] == "google-translation-provider"
    assert result["source_language_detection"]["local_guess"]["language"] == "en"


def test_explicit_source_language_is_not_overridden_by_provider_detection(monkeypatch):
    monkeypatch.setenv("GOOGLE_TRANSLATE_API_KEY", "test-key")
    monkeypatch.delenv("DEEPL_API_KEY", raising=False)
    monkeypatch.delenv("LIBRETRANSLATE_URL", raising=False)
    monkeypatch.delenv("AZURE_TRANSLATOR_KEY", raising=False)
    monkeypatch.setattr(engine, "_translate_google", lambda *args: {"text": "Bonjour", "detected_source_language": "en"})
    result = engine.translate_text("Bonjour", "en", "fr")
    assert result["source_language"] == "fr"
    assert result["source_language_detection"]["method"] == "provided"


def test_language_detection_is_repeatable_for_same_input():
    text = "Bonjour, je m'appelle Marie. Je suis heureuse de vous rencontrer aujourd'hui."
    first = engine.detect_language(text)
    second = engine.detect_language(text)
    assert first == second


def test_batch_translation_preserves_order_and_reports_partial_failures(monkeypatch):
    def fake_translate(text, target, source):
        if text == "bad item":
            raise engine.TranslationProviderError("Provider rejected this item.")
        return {
            "translated_text": f"{target}:{text}",
            "source_language": "en",
            "target_language": target,
            "source_language_detection": {"language": "en", "confidence": 1.0, "method": "provided"},
            "provider": "test",
            "fallback_providers_tried": [],
        }

    monkeypatch.setattr(engine, "translate_text", fake_translate)
    result = engine.translate_batch(["first", "bad item", "third"], "yo", "en")
    assert result["count"] == 3
    assert result["succeeded"] == 2
    assert result["failed"] == 1
    assert [item["index"] for item in result["results"]] == [0, 1, 2]
    assert [item["status"] for item in result["results"]] == ["completed", "failed", "completed"]
    assert result["results"][2]["translated_text"] == "yo:third"


def test_batch_translation_rejects_empty_or_oversized_batches():
    with pytest.raises(ValueError):
        engine.translate_batch([], "fr")
    with pytest.raises(ValueError):
        engine.translate_batch(["hello"] * 51, "fr")

from core.blueprint_validator import blueprint_issue
from core.router import route_creation


def test_router_builds_valid_fallback_for_every_supported_engine():
    prompts = {
        "spreadsheet": "Create a monthly user spreadsheet for Aurora",
        "presentation": "Create an Aurora project launch presentation",
        "document": "Create a professional PDF document about Aurora",
        "design": "Create a monthly user chart of Aurora users",
        "video": "Create a 10 second welcome video for Aurora",
        "code": "Build a responsive portfolio for Aurora",
    }
    for engine_type, prompt in prompts.items():
        blueprint = route_creation(engine_type, prompt)
        assert blueprint is not None
        assert blueprint["engine_type"] == engine_type
        assert blueprint["planning_provider"] == "local-router"
        assert blueprint["planning_fallback"] is True
        assert blueprint_issue(engine_type, blueprint["data"]) is None


def test_chart_fallback_discloses_illustrative_data():
    blueprint = route_creation("design", "Create a monthly user chart")
    assert "zero values" in blueprint["data_notice"]
    assert "not actual analytics" in blueprint["data_notice"]
    assert len(blueprint["data"]["rows"]) >= 3


def test_code_fallback_is_a_responsive_web_starter():
    blueprint = route_creation("code", "Build a responsive portfolio for Aurora")
    source = blueprint["data"]["files"][0]["content"]
    assert "viewport" in source
    assert "@media" not in source or "grid-template-columns" in source


def test_image_is_not_fabricated_by_the_local_planner():
    assert route_creation("image", "Create a beautiful command center") is None


def test_unknown_engine_returns_none():
    assert route_creation("unknown", "Do something") is None


def test_aurora_launch_deck_has_product_specific_story_and_requested_visuals():
    blueprint = route_creation(
        "presentation",
        "Create an AURORA project launch presentation with good pictures and transitions",
    )
    slides = blueprint["data"]["slides"]
    assert len(slides) >= 6
    assert any("Independent API platform" in slide["title"] for slide in slides)
    assert any(slide.get("images") for slide in slides)
    assert blueprint["data"]["transition"] == "fade"


def test_presentation_engine_writes_native_transition_xml(tmp_path):
    import zipfile
    from engines.presentation import PresentationEngine
    path = PresentationEngine().build(
        "Transition test",
        {"transition": "fade", "slides": [{"title": "Hello", "bullets": ["One point"]}]},
        None,
    )
    try:
        with zipfile.ZipFile(path) as archive:
            slide_xml = archive.read("ppt/slides/slide1.xml").decode("utf-8")
            assert "<p:transition" in slide_xml
            assert "<p:fade" in slide_xml
    finally:
        import os
        os.unlink(path)


def test_video_fallback_respects_requested_total_duration():
    blueprint = route_creation("video", "Create a 10 second welcome video for AURORA")
    durations = [scene["duration"] for scene in blueprint["data"]["scenes"]]
    assert sum(durations) == 10
    assert all(2 <= duration <= 30 for duration in durations)


def test_short_video_fallback_uses_supported_scene_count():
    blueprint = route_creation("video", "Create a 5 second logo intro")
    durations = [scene["duration"] for scene in blueprint["data"]["scenes"]]
    assert sum(durations) == 5
    assert len(durations) == 2

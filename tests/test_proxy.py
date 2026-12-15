"""The camera web proxy only forwards configured devices."""

from __future__ import annotations

from custom_components.hanwha_vision.proxy import rewrite_text, safe_proxy_path


def test_proxy_rejects_off_host_paths() -> None:
    """A path cannot be turned into a request to some other host."""
    assert safe_proxy_path("setup/wiseai") == "/setup/wiseai"
    assert safe_proxy_path("/index.html") == "/index.html"
    assert safe_proxy_path("http://evil.example/") is None
    assert safe_proxy_path("//evil.example/admin") is None
    assert safe_proxy_path("/../../etc/passwd") is None


def test_proxy_rewrites_camera_links_onto_home_assistant() -> None:
    """Absolute camera URLs become proxy URLs and do not contain a password."""
    body = (
        '<a href="http://192.0.2.10/setup">WiseAI</a>'
        "<script src='/js/app.js'></script>"
    )
    rewritten = rewrite_text(body, "cam-1", "http://192.0.2.10:80")
    assert "http://192.0.2.10" not in rewritten
    assert "/api/hanwha_vision/proxy/cam-1/setup" in rewritten
    assert "/api/hanwha_vision/proxy/cam-1/js/app.js" in rewritten
    assert "password" not in rewritten

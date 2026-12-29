from __future__ import annotations

import ipaddress
import socket

import pytest
from fastapi.testclient import TestClient

import camoufox_renderer
import main
from renderer import RenderResult, env_flag, is_public_address


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("93.184.216.34", True),
        ("2606:2800:220:1:248:1893:25c8:1946", True),
        ("10.0.0.1", False),
        ("127.0.0.1", False),
        ("100.64.0.1", False),
        ("169.254.169.254", False),
        ("224.0.0.1", False),
        ("::1", False),
        ("::ffff:10.0.0.1", False),
        ("64:ff9b::a00:1", False),
        ("2002:a00:1::", False),
    ],
)
def test_is_public_address(address: str, public: bool) -> None:
    assert is_public_address(ipaddress.ip_address(address)) is public


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(v, True) for v in ("true", "TRUE", "1", "yes", "On")]
    + [(v, False) for v in ("", "false", "0", "No", "OFF")],
)
def test_env_flag_values(monkeypatch, raw, expected) -> None:
    monkeypatch.setenv("X_FLAG", raw)
    assert env_flag("X_FLAG") is expected


def test_env_flag_unset_and_invalid(monkeypatch) -> None:
    monkeypatch.delenv("X_FLAG", raising=False)
    assert env_flag("X_FLAG") is False
    monkeypatch.setenv("X_FLAG", "maybe")
    with pytest.raises(ValueError, match="X_FLAG"):
        env_flag("X_FLAG")


def test_filter_and_proxy_url_together_fail_at_startup(monkeypatch) -> None:
    monkeypatch.setenv("RENDER_EGRESS_FILTER", "true")
    monkeypatch.setenv("RENDER_PROXY_URL", "http://proxy:8888")
    with pytest.raises(ValueError, match="cannot both be set"):
        main.create_app()


def test_filter_off_by_default_and_invalid_value_rejected(monkeypatch) -> None:
    monkeypatch.delenv("RENDER_EGRESS_FILTER", raising=False)
    monkeypatch.delenv("RENDER_PROXY_URL", raising=False)
    monkeypatch.setattr(main, "_default_renderer", lambda *a, **k: object())
    assert main.create_app().state.renderer is not None
    monkeypatch.setenv("RENDER_EGRESS_FILTER", "sure")
    with pytest.raises(ValueError):
        main.create_app()


def test_lifespan_starts_filter_and_builds_renderer_with_its_url(monkeypatch) -> None:
    monkeypatch.setenv("RENDER_EGRESS_FILTER", "true")
    monkeypatch.delenv("RENDER_PROXY_URL", raising=False)
    built: dict = {}

    class Stub:
        def __init__(self, proxy_url=None, filtered=False) -> None:
            built.update(proxy_url=proxy_url, filtered=filtered)

    monkeypatch.setattr(camoufox_renderer, "CamoufoxRenderer", Stub)
    with TestClient(main.create_app()) as client:
        assert client.get("/health/live").status_code == 200
    assert built["filtered"] is True
    assert built["proxy_url"].startswith("http://127.0.0.1:")


class _Browser:
    async def __aenter__(self):
        raise RuntimeError("launch recorded")

    async def __aexit__(self, *args):
        return None


async def _launch_kwargs(monkeypatch, **renderer_args) -> dict:
    captured: dict = {}

    def launcher(**kwargs):
        captured.update(kwargs)
        return _Browser()

    monkeypatch.setattr(camoufox_renderer, "AsyncCamoucat", launcher)
    renderer = camoufox_renderer.CamoufoxRenderer(**renderer_args)
    result, _ = await renderer._render_once("https://example.com/a", False, 1)
    assert isinstance(result, RenderResult)
    return captured


async def test_renderer_default_launch_is_headful_without_proxy(monkeypatch) -> None:
    monkeypatch.delenv("RENDER_HEADLESS", raising=False)
    monkeypatch.delenv("RENDER_PROXY_URL", raising=False)
    kwargs = await _launch_kwargs(monkeypatch)
    assert kwargs == {"headless": False, "proxy": None, "telemetry": False, "geoip": False}


async def test_renderer_passes_headless_proxy_and_block_webrtc(monkeypatch) -> None:
    monkeypatch.setenv("RENDER_HEADLESS", "true")
    kwargs = await _launch_kwargs(
        monkeypatch, proxy_url="http://127.0.0.1:5555", filtered=True
    )
    assert kwargs == {
        "headless": True,
        "proxy": {"server": "http://127.0.0.1:5555"},
        "telemetry": False,
        "geoip": False,
        "block_webrtc": True,
        "firefox_user_prefs": {
            "network.proxy.allow_hijacking_localhost": True,
            "network.proxy.failover_direct": False,
            "network.proxy.no_proxies_on": "",
        },
    }


async def test_renderer_env_proxy_still_works_unfiltered(monkeypatch) -> None:
    monkeypatch.delenv("RENDER_HEADLESS", raising=False)
    monkeypatch.setenv("RENDER_PROXY_URL", "http://render-egress:8888")
    kwargs = await _launch_kwargs(monkeypatch)
    assert kwargs["proxy"] == {"server": "http://render-egress:8888"}
    assert "block_webrtc" not in kwargs and "firefox_user_prefs" not in kwargs


def test_invalid_headless_value_fails_at_construction(monkeypatch) -> None:
    monkeypatch.setenv("RENDER_HEADLESS", "sometimes")
    with pytest.raises(ValueError, match="RENDER_HEADLESS"):
        camoufox_renderer.CamoufoxRenderer()


async def test_filtered_renderer_fails_closed_on_dns_failure(monkeypatch) -> None:
    def no_dns(*args, **kwargs):
        raise socket.gaierror("no dns")

    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    renderer = camoufox_renderer.CamoufoxRenderer(proxy_url="http://127.0.0.1:1", filtered=True)
    assert (await renderer.render("https://nx.invalid/a", False)).status == "error"

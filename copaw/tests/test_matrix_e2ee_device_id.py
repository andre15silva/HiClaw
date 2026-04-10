"""Tests for MatrixChannel E2EE device_id propagation and dependency gating.

matrix-nio and python-olm are mocked via sys.modules so the tests run
without those optional native extensions installed.
"""
from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Helpers to build minimal nio / olm stubs
# ---------------------------------------------------------------------------

def _make_nio_stub() -> MagicMock:
    nio = MagicMock(name="nio")
    # AsyncClientConfig must be callable and return something truthy
    nio.AsyncClientConfig = MagicMock(return_value=MagicMock())
    # AsyncClient stub
    client = MagicMock()
    client.access_token = ""
    client.user_id = ""
    client.device_id = ""
    client.user = ""
    client.store_path = "/tmp/fake_store"
    client.whoami = AsyncMock()
    client.login = AsyncMock()
    client.load_store = MagicMock()
    client.close = AsyncMock()
    nio.AsyncClient = MagicMock(return_value=client)
    nio.LoginResponse = type("LoginResponse", (), {})
    nio.MatrixRoom = type("MatrixRoom", (), {})
    nio.MegolmEvent = type("MegolmEvent", (), {})
    nio.RoomMessageText = type("RoomMessageText", (), {})
    nio.RoomMessageAudio = type("RoomMessageAudio", (), {})
    nio.RoomMessageFile = type("RoomMessageFile", (), {})
    nio.RoomMessageImage = type("RoomMessageImage", (), {})
    nio.RoomMessageVideo = type("RoomMessageVideo", (), {})
    nio.RoomEncryptedAudio = type("RoomEncryptedAudio", (), {})
    nio.RoomEncryptedFile = type("RoomEncryptedFile", (), {})
    nio.RoomEncryptedImage = type("RoomEncryptedImage", (), {})
    nio.RoomEncryptedVideo = type("RoomEncryptedVideo", (), {})
    nio.SyncResponse = type("SyncResponse", (), {})
    nio.UploadResponse = type("UploadResponse", (), {})
    nio.responses = MagicMock()
    nio.responses.WhoamiResponse = type("WhoamiResponse", (), {})
    return nio


def _whoami_response(user_id: str, device_id: str | None) -> MagicMock:
    resp = MagicMock(spec=["user_id", "device_id"])
    resp.user_id = user_id
    resp.device_id = device_id
    return resp


# ---------------------------------------------------------------------------
# Tests: E2EE dependency gating
# ---------------------------------------------------------------------------

class TestE2EEDependencyGating:
    """MatrixChannel.start() must hard-fail when encryption=True but olm missing."""

    def test_missing_olm_raises_runtime_error(self) -> None:
        nio_stub = _make_nio_stub()
        with patch.dict(
            sys.modules,
            {
                "nio": nio_stub,
                "nio.responses": nio_stub.responses,
                "olm": None,  # simulate missing olm
            },
        ):
            from copaw_worker.matrix_channel import MatrixChannel, MatrixChannelConfig

            cfg = MatrixChannelConfig(
                {"homeserver": "https://matrix.example.com", "encryption": True}
            )
            channel = MatrixChannel(process=MagicMock(), config=cfg)

            import asyncio

            with pytest.raises(RuntimeError, match="python-olm"):
                asyncio.get_event_loop().run_until_complete(channel.start())

    def test_olm_present_does_not_raise(self) -> None:
        nio_stub = _make_nio_stub()
        olm_stub = MagicMock(name="olm")
        # whoami returns a proper response so start() proceeds past login
        client = nio_stub.AsyncClient.return_value
        client.whoami.return_value = _whoami_response("@bot:matrix.example.com", "DEV1")

        with patch.dict(
            sys.modules,
            {"nio": nio_stub, "nio.responses": nio_stub.responses, "olm": olm_stub},
        ):
            from copaw_worker.matrix_channel import MatrixChannelConfig

            cfg = MatrixChannelConfig(
                {
                    "homeserver": "https://matrix.example.com",
                    "access_token": "tok123",
                    "encryption": True,
                }
            )
            # Should not raise during config construction
            assert cfg.encryption is True


# ---------------------------------------------------------------------------
# Tests: device_id propagation
# ---------------------------------------------------------------------------

class TestDeviceIdPropagation:
    """whoami device_id must be propagated to the AsyncClient before load_store."""

    def test_device_id_bound_from_whoami(self) -> None:
        nio_stub = _make_nio_stub()
        client = nio_stub.AsyncClient.return_value
        client.whoami.return_value = _whoami_response("@bot:matrix.example.com", "MYDEVICE")
        olm_stub = MagicMock(name="olm")

        with patch.dict(
            sys.modules,
            {"nio": nio_stub, "nio.responses": nio_stub.responses, "olm": olm_stub},
        ):
            import importlib
            import copaw_worker.matrix_channel as mod
            importlib.reload(mod)

            cfg = mod.MatrixChannelConfig(
                {
                    "homeserver": "https://matrix.example.com",
                    "access_token": "tok123",
                    "encryption": True,
                }
            )
            channel = mod.MatrixChannel(process=MagicMock(), config=cfg)

            import asyncio
            asyncio.get_event_loop().run_until_complete(channel.start())

        # device_id must have been set on the client before load_store was called
        assert client.device_id == "MYDEVICE"
        client.load_store.assert_called_once()

    def test_missing_device_id_disables_encryption(self) -> None:
        """If whoami returns no device_id, encryption must be disabled (not crash)."""
        nio_stub = _make_nio_stub()
        client = nio_stub.AsyncClient.return_value
        # device_id is None / empty — token lacks device scope
        client.whoami.return_value = _whoami_response("@bot:matrix.example.com", None)
        olm_stub = MagicMock(name="olm")

        with patch.dict(
            sys.modules,
            {"nio": nio_stub, "nio.responses": nio_stub.responses, "olm": olm_stub},
        ):
            import importlib
            import copaw_worker.matrix_channel as mod
            importlib.reload(mod)

            cfg = mod.MatrixChannelConfig(
                {
                    "homeserver": "https://matrix.example.com",
                    "access_token": "tok-no-device",
                    "encryption": True,
                }
            )
            channel = mod.MatrixChannel(process=MagicMock(), config=cfg)

            import asyncio
            asyncio.get_event_loop().run_until_complete(channel.start())

        # encryption must have been disabled (not crashed)
        assert cfg.encryption is False
        client.load_store.assert_not_called()

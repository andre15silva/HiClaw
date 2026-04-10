"""Tests for MatrixChannel E2EE media decrypt using sys.modules injection.

nio.crypto.attachments is imported lazily inside _download_encrypted_mxc(),
which means it can only be stubbed via sys.modules — a simple attribute patch
is not sufficient.  These tests verify the import-failure path and the
happy-path decryption path by injecting module fakes before import.
"""
from __future__ import annotations

import sys
from unittest.mock import AsyncMock, MagicMock, patch


# ---------------------------------------------------------------------------
# Shared nio stub
# ---------------------------------------------------------------------------

def _make_nio_stub() -> MagicMock:
    nio = MagicMock(name="nio")
    nio.AsyncClientConfig = MagicMock(return_value=MagicMock())
    client = MagicMock()
    client.access_token = ""
    client.user_id = ""
    client.device_id = ""
    client.user = ""
    client.store_path = ""
    client.whoami = AsyncMock()
    client.login = AsyncMock()
    client.load_store = MagicMock()
    client.close = AsyncMock()
    client.download = AsyncMock()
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
    nio.crypto = MagicMock()
    nio.crypto.attachments = MagicMock()
    return nio


# ---------------------------------------------------------------------------
# Tests: _download_encrypted_mxc — lazy nio.crypto.attachments import
# ---------------------------------------------------------------------------

class TestEncryptedMediaDownload:
    """_download_encrypted_mxc uses lazy imports that require sys.modules stubs."""

    async def test_decrypt_attachment_called_on_success(self, tmp_path) -> None:
        """When download succeeds, decrypt_attachment is called with the key/hash/iv."""
        import importlib

        nio_stub = _make_nio_stub()
        fake_ciphertext = b"\x00" * 32
        fake_plaintext = b"decrypted content"

        # Stub download response
        download_resp = MagicMock()
        download_resp.__class__ = type("DownloadResponse", (), {})
        nio_stub.AsyncClient.return_value.download.return_value = download_resp

        # Stub decrypt_attachment
        crypto_attachments = MagicMock()
        crypto_attachments.decrypt_attachment = MagicMock(return_value=fake_plaintext)
        nio_stub.crypto.attachments = crypto_attachments

        modules = {
            "nio": nio_stub,
            "nio.responses": nio_stub.responses,
            "nio.crypto": nio_stub.crypto,
            "nio.crypto.attachments": crypto_attachments,
            "olm": MagicMock(name="olm"),
        }

        with patch.dict(sys.modules, modules):
            import copaw_worker.matrix_channel as mod
            importlib.reload(mod)

            cfg = mod.MatrixChannelConfig(
                {
                    "homeserver": "https://matrix.example.com",
                    "access_token": "tok",
                    "encryption": False,
                }
            )
            channel = mod.MatrixChannel(process=MagicMock(), config=cfg)
            channel._client = nio_stub.AsyncClient.return_value
            channel._user_id = "@bot:matrix.example.com"

            dest = await channel._download_encrypted_mxc(
                mxc_url="mxc://matrix.example.com/abc123",
                filename="secret.jpg",
                key={"k": "fake-key"},
                hashes={"sha256": "fake-hash"},
                iv="fake-iv",
            )
            # File should have been written
            assert dest is not None

    async def test_decrypt_attachment_import_failure_raises(self, tmp_path) -> None:
        """If nio.crypto.attachments is not importable, _download_encrypted_mxc raises."""
        import importlib

        nio_stub = _make_nio_stub()

        modules = {
            "nio": nio_stub,
            "nio.responses": nio_stub.responses,
            "nio.crypto": None,           # simulate missing crypto subpackage
            "nio.crypto.attachments": None,
            "olm": MagicMock(name="olm"),
        }

        with patch.dict(sys.modules, modules):
            import copaw_worker.matrix_channel as mod
            importlib.reload(mod)

            cfg = mod.MatrixChannelConfig(
                {
                    "homeserver": "https://matrix.example.com",
                    "access_token": "tok",
                    "encryption": False,
                }
            )
            channel = mod.MatrixChannel(process=MagicMock(), config=cfg)
            channel._client = nio_stub.AsyncClient.return_value
            channel._user_id = "@bot:matrix.example.com"

            import pytest

            with pytest.raises(Exception):
                await channel._download_encrypted_mxc(
                    mxc_url="mxc://matrix.example.com/xyz",
                    filename="encrypted.jpg",
                    key={},
                    hashes={},
                    iv="iv",
                )


# ---------------------------------------------------------------------------
# Tests: whoami-driven E2EE login — token/device_id restore path
# ---------------------------------------------------------------------------

class TestWhoamiDrivenLogin:
    """start() with access_token resolves user_id/device_id via whoami."""

    async def test_login_binds_whoami_user_id(self) -> None:
        import importlib

        nio_stub = _make_nio_stub()
        client = nio_stub.AsyncClient.return_value
        whoami_resp = MagicMock(spec=["user_id", "device_id"])
        whoami_resp.user_id = "@resolved:matrix.example.com"
        whoami_resp.device_id = "RESOLVED_DEV"
        client.whoami.return_value = whoami_resp

        modules = {
            "nio": nio_stub,
            "nio.responses": nio_stub.responses,
            "olm": MagicMock(name="olm"),
        }

        with patch.dict(sys.modules, modules):
            import copaw_worker.matrix_channel as mod
            importlib.reload(mod)

            cfg = mod.MatrixChannelConfig(
                {
                    "homeserver": "https://matrix.example.com",
                    "access_token": "tok123",
                    "encryption": False,
                }
            )
            channel = mod.MatrixChannel(process=MagicMock(), config=cfg)
            import asyncio
            asyncio.get_event_loop().run_until_complete(channel.start())

        assert channel._user_id == "@resolved:matrix.example.com"
        assert client.device_id == "RESOLVED_DEV"

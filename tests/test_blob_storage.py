"""Blob upload: skipped without settings, uploads with a fake Azure client, never raises."""
import sys
import types

from etl import blob_storage as B


def _fake_azure(monkeypatch, uploads, fail=False):
    class Exists(Exception):
        pass

    class Container:
        def create_container(self):
            raise Exists()

        def upload_blob(self, name, data, overwrite=False):
            if fail:
                raise RuntimeError("network down")
            uploads.append((name, data.read(), overwrite))

    class Svc:
        @staticmethod
        def from_connection_string(conn):
            return types.SimpleNamespace(get_container_client=lambda c: Container())

    core = types.ModuleType("azure.core.exceptions"); core.ResourceExistsError = Exists
    blob = types.ModuleType("azure.storage.blob"); blob.BlobServiceClient = Svc
    for n, m in {"azure": types.ModuleType("azure"), "azure.core": types.ModuleType("azure.core"),
                 "azure.core.exceptions": core, "azure.storage": types.ModuleType("azure.storage"),
                 "azure.storage.blob": blob}.items():
        monkeypatch.setitem(sys.modules, n, m)


def test_skipped_without_connection_string(monkeypatch, tmp_path):
    monkeypatch.delenv("AZURE_STORAGE_CONNECTION_STRING", raising=False)
    f = tmp_path / "products_2026-12-09.json"; f.write_text("[]")
    assert B.upload_raw(str(f)) is None


def test_uploads_with_day_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", "UseDevelopmentStorage=true")
    uploads = []
    _fake_azure(monkeypatch, uploads)
    f = tmp_path / "products_s4_2026-12-09.json"; f.write_text('[{"a": 1}]')
    assert B.upload_raw(str(f), day="2026-12-09") == "2026-12-09/products_s4_2026-12-09.json"
    assert uploads == [("2026-12-09/products_s4_2026-12-09.json", b'[{"a": 1}]', True)]


def test_failure_never_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", "x")
    _fake_azure(monkeypatch, [], fail=True)
    f = tmp_path / "p.json"; f.write_text("[]")
    assert B.upload_raw(str(f)) is None

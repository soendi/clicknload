"""Tests für Downloads-Ordner (Known Folder), Watcher-Typen und /dlc?type."""

import base64
import os
import threading
import time
import urllib.request

import pytest

import main


class FakeJDownloader:
    """Merkt sich add_container-Aufrufe, ohne MyJDownloader zu kontaktieren."""

    def __init__(self):
        self.calls = []

    def add_container(self, container_type, content, autostart=False):
        self.calls.append((container_type, content, autostart))
        return {}, []

    def types(self):
        return [typ for typ, _inhalt, _autostart in self.calls]


@pytest.fixture
def fake_jd(monkeypatch):
    client = FakeJDownloader()
    monkeypatch.setattr(main, "myjd", client)
    monkeypatch.setattr(main, "config", {"autostart_downloads": False})
    return client


class TestDownloadsOrdner:
    def test_known_folder_wird_verwendet(self, monkeypatch, tmp_path):
        monkeypatch.setattr(main, "_known_folder_path", lambda guid: str(tmp_path))
        assert main.get_downloads_folder() == str(tmp_path)

    def test_fallback_wenn_abfrage_scheitert(self, monkeypatch):
        def kaputt(guid):
            raise OSError("SHGetKnownFolderPath fehlgeschlagen")

        monkeypatch.setattr(main, "_known_folder_path", kaputt)
        assert main.get_downloads_folder() == os.path.join(
            os.path.expanduser("~"), "Downloads")

    def test_fallback_bei_leerem_ergebnis(self, monkeypatch):
        monkeypatch.setattr(main, "_known_folder_path", lambda guid: "")
        assert main.get_downloads_folder() == os.path.join(
            os.path.expanduser("~"), "Downloads")

    def test_guid_ist_downloads_known_folder(self):
        assert main.FOLDERID_DOWNLOADS.upper() == "{374DE290-123F-4565-9164-39C4925E467B}"

    def test_echter_aufruf_liefert_immer_einen_pfad(self):
        # Auf Windows der Known Folder, sonst der Rückfallwert - nie ein Fehler.
        assert main.get_downloads_folder()


class TestContainerWatcher:
    def test_verarbeitet_dlc_ccf_und_rsdf(self, monkeypatch, tmp_path, fake_jd):
        monkeypatch.setattr(main, "WATCH_INTERVAL", 0.05)
        main.start_container_watcher(str(tmp_path))
        dateien = {
            "links.dlc": b"\x00DLC\xff",
            "links.ccf": b"\x00CCF\xfe",
            "links.rsdf": b"\x00RSDF\xfd",
        }
        try:
            for name, inhalt in dateien.items():
                (tmp_path / name).write_bytes(inhalt)
            (tmp_path / "archiv.zip").write_bytes(b"PK\x03\x04")
            (tmp_path / "notiz.txt").write_text("kein Container")

            frist = time.time() + 15
            while len(fake_jd.calls) < len(dateien) and time.time() < frist:
                time.sleep(0.05)
        finally:
            main.stop_container_watcher()

        assert sorted(fake_jd.types()) == ["ccf", "dlc", "rsdf"]
        gesendet = {typ: inhalt for typ, inhalt, _autostart in fake_jd.calls}
        for name, inhalt in dateien.items():
            assert gesendet[os.path.splitext(name)[1][1:]] == inhalt, name
        for name in dateien:
            assert not (tmp_path / name).exists(), f"{name} wurde nicht aufgeräumt"
        assert (tmp_path / "archiv.zip").exists()
        assert (tmp_path / "notiz.txt").exists()


@pytest.fixture
def bridge_url(fake_jd):
    server = main.ThreadedHTTPServer(("127.0.0.1", 0), main.CNLHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _post(url, body):
    anfrage = urllib.request.Request(url, data=body.encode("utf-8"), method="POST")
    with urllib.request.urlopen(anfrage, timeout=5) as antwort:
        return antwort.status, antwort.read()


class TestDlcEndpunkt:
    @pytest.mark.parametrize("typ", ["dlc", "ccf", "rsdf"])
    def test_typ_wird_uebergeben(self, bridge_url, fake_jd, typ):
        inhalt = b"\x00\xff" + typ.encode("ascii") + b"\x00\x80"
        status, _ = _post(f"{bridge_url}/dlc?type={typ}",
                          "b64=" + base64.b64encode(inhalt).decode("ascii"))
        assert status == 200
        assert fake_jd.calls == [(typ, inhalt, False)]

    def test_ohne_parameter_ist_dlc(self, bridge_url, fake_jd):
        inhalt = b"\x00DLC\x00"
        _post(f"{bridge_url}/dlc", "b64=" + base64.b64encode(inhalt).decode("ascii"))
        assert fake_jd.calls == [("dlc", inhalt, False)]

    def test_grossschreibung_wird_akzeptiert(self, bridge_url, fake_jd):
        inhalt = b"\x00CCF\x00"
        _post(f"{bridge_url}/dlc?type=CCF",
              "b64=" + base64.b64encode(inhalt).decode("ascii"))
        assert fake_jd.calls == [("ccf", inhalt, False)]

    def test_unbekannter_typ_faellt_auf_dlc_zurueck(self, bridge_url, fake_jd):
        inhalt = b"\x00X\x00"
        _post(f"{bridge_url}/dlc?type=zip",
              "b64=" + base64.b64encode(inhalt).decode("ascii"))
        assert fake_jd.calls == [("dlc", inhalt, False)]

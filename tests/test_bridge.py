"""Tests für Downloads-Ordner (Known Folder), Watcher-Typen und /dlc?type."""

import base64
import os
import socket
import threading
import time
import urllib.parse
import urllib.request

import pytest

import main


class FakeJDownloader:
    """Merkt sich add_container-Aufrufe, ohne MyJDownloader zu kontaktieren."""

    def __init__(self):
        self.calls = []
        self.links = []

    def add_container(self, container_type, content, autostart=False):
        self.calls.append((container_type, content, autostart))
        return {}, []

    def add_links(self, urls, package_name=None, passwords=None, autostart=False):
        self.links.append((urls, package_name, passwords, autostart))
        return {"id": "job"}

    def check_package_status(self, package_name, wait_seconds=2):
        return {"found": False}

    def types(self):
        return [typ for typ, _inhalt, _autostart in self.calls]


@pytest.fixture(autouse=True)
def frischer_bridge_zustand(monkeypatch):
    """Jeder Test startet mit leerem Server-/Watcher-Zustand."""
    monkeypatch.setattr(main, "_servers", [])
    monkeypatch.setattr(main, "_port80_server", None)
    monkeypatch.setattr(main, "_watcher_stop", None)
    monkeypatch.setattr(main, "_watcher_thread", None)
    monkeypatch.setattr(main, "myjd", None)
    monkeypatch.setattr(main, "config", None)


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


def _options(url, headers):
    anfrage = urllib.request.Request(url, method="OPTIONS")
    for name, value in headers.items():
        anfrage.add_header(name, value)
    with urllib.request.urlopen(anfrage, timeout=5) as antwort:
        return antwort.status, antwort.headers


class TestCorsPreflight:
    def test_preflight_erlaubt_angefragte_header(self, bridge_url):
        status, kopf = _options(f"{bridge_url}/flash/add", {
            "Origin": "https://example.org",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type, x-referer",
        })

        assert status == 200
        assert kopf["Access-Control-Allow-Origin"] == "*"
        assert "POST" in kopf["Access-Control-Allow-Methods"]
        assert kopf["Access-Control-Allow-Headers"] == "content-type, x-referer"
        assert kopf["Access-Control-Allow-Private-Network"] == "true"

    def test_preflight_ohne_angefragte_header_bleibt_nuetzlich(self, bridge_url):
        _, kopf = _options(f"{bridge_url}/flash/add", {"Origin": "https://example.org"})

        assert "Content-Type" in kopf["Access-Control-Allow-Headers"]


class TestFlashEndpunkt:
    def test_flash_add_uebergibt_linkliste(self, bridge_url, fake_jd):
        # Aufbau wie bei hide.cx: form-encoded mit source/package/urls/submit.
        links = "http://example.org/a\r\nhttp://example.org/b"
        body = urllib.parse.urlencode({
            "source": "https://example.org/container/1",
            "package": "Ein.Paket.German.1080p",
            "urls": links,
            "passwords": "",
            "submit": "true",
        })
        status, _ = _post(f"{bridge_url}/flash/add", body)

        assert status == 200
        assert fake_jd.links == [(["http://example.org/a", "http://example.org/b"],
                                  "Ein.Paket.German.1080p", None, False)]

    def test_flash_add_verschluesselt_geht_an_addcrypted(self, bridge_url, monkeypatch):
        aufrufe = []

        def fake_addcrypted(handler, raw):
            aufrufe.append(raw)
            handler.send_response(200)
            handler.end_headers()

        monkeypatch.setattr(main.CNLHandler, "handle_addcrypted2", fake_addcrypted)
        _post(f"{bridge_url}/flash/add", "crypted=abc&jk=def")

        assert aufrufe == ["crypted=abc&jk=def"]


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


class FakeMyJDownloader:
    """Steht für MyJDownloader, damit start_bridge_components keinen Login braucht."""

    def __init__(self, *args, **kwargs):
        pass

    def connect(self):
        pass

    def list_devices(self):
        return []


@pytest.fixture
def startbare_bridge(monkeypatch):
    """Macht start_bridge_components ohne Netz, GUI und Logdatei startbar."""
    import myjd

    monkeypatch.setattr(myjd, "MyJDownloader", FakeMyJDownloader)
    monkeypatch.setattr(main, "setup_logging", lambda: None)


def _cfg(port):
    return {"myjd_email": "a", "myjd_password": "b", "myjd_device_name": "c",
            "cnl_port": port, "autostart_downloads": False}


class TestStoppPfad:
    def test_stopp_ohne_laufenden_server_blockiert_nicht(self):
        server = main.ThreadedHTTPServer(("127.0.0.1", 0), main.CNLHandler)
        port = server.server_address[1]
        main._servers.append(server)

        start = time.monotonic()
        main.stop_bridge_components()
        dauer = time.monotonic() - start

        assert dauer < 2.0, "Stopp wartet auf einen Server, der nie lief"
        assert main._servers == []
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))  # Port ist wieder frei

    def test_stopp_beendet_laufenden_server(self):
        server = main.ThreadedHTTPServer(("127.0.0.1", 0), main.CNLHandler)
        main._servers.append(server)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        frist = time.time() + 5
        while not server.serving and time.time() < frist:
            time.sleep(0.01)
        assert server.serving

        main.stop_bridge_components()
        thread.join(timeout=5)

        assert not thread.is_alive()
        assert server.serving is False

    def test_fehlgeschlagener_start_raeumt_auf(self, startbare_bridge, monkeypatch):
        def watcher_kaputt(*args, **kwargs):
            raise RuntimeError("Watcher-Start fehlgeschlagen")

        monkeypatch.setattr(main, "start_container_watcher", watcher_kaputt)
        with pytest.raises(RuntimeError, match="Watcher-Start fehlgeschlagen"):
            main.start_bridge_components(_cfg(0))

        assert main._servers == []
        assert main._port80_server is None


class TestPortBelegt:
    def test_9666_nennt_jdownloader_und_loesung(self):
        fehler = main._port_busy_error(9666, OSError("[WinError 10048] ..."))

        assert isinstance(fehler, main.BridgeStartError)
        assert "Port 9666" in str(fehler)
        assert "JDownloader" in str(fehler)
        assert len(str(fehler)) <= 70, "Meldung passt sonst nicht in die Statuszeile"
        for hinweis in ("JDownloader beenden", "Erweiterungen", "anderen Port"):
            assert hinweis in fehler.details

    def test_anderer_port_nennt_port_und_loesung(self):
        fehler = main._port_busy_error(12345, OSError("belegt"))

        assert str(fehler) == "Port 12345 ist bereits belegt"
        assert "freien Port" in fehler.details

    def test_belegter_port_wird_als_bridgefehler_gemeldet(self, startbare_bridge):
        blocker = socket.socket()
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        port = blocker.getsockname()[1]
        try:
            with pytest.raises(main.BridgeStartError) as fehler:
                main.start_bridge_components(_cfg(port))
        finally:
            blocker.close()

        assert "belegt" in str(fehler.value)
        assert isinstance(fehler.value.__cause__, OSError)
        assert main._servers == []
        assert main._port80_server is None

import http.server
import json
import base64
import os
import sys
import socketserver
import logging
import signal
import threading
import time
import urllib.parse
import re
import queue

from myjd import DlcAcceptedError, CONTAINER_TYPES

log = logging.getLogger("cnl")

# Queue für GUI-Operationen (toast, etc.) vom Server-Thread zum Haupt-Thread
_toast_queue = queue.Queue()

def process_toast_queue(root):
    """Wird periodisch vom Haupt-Thread aufgerufen, verarbeitet Toast-Queue."""
    try:
        while True:
            item = _toast_queue.get_nowait()
            method = item.get("method")
            if method == "show_toast":
                args = item.get("args", {})
                root.after(0, lambda a=args: ToastManager.show_toast(root=root, **a))
            elif method == "show_transfer_toast":
                args = item.get("args", {})
                root.after(0, lambda a=args: root._mainwin.show_toast(**a))
    except queue.Empty:
        pass

# Global reference to GUI window for toast notifications
gui_window = None

def set_gui_window(window):
    """Set the GUI window reference for toast notifications."""
    global gui_window
    gui_window = window

def show_transfer_toast(package_name, link_count, autostart_enabled=True):
    """Show a toast notification for a transferred package."""
    global gui_window
    log.info(f"show_transfer_toast: name='{package_name}', links={link_count}, gui_window={'ja' if gui_window else 'NEIN'}")
    if gui_window:
        # Schedule via queue instead of direct root.after() to avoid deadlocks
        try:
            _toast_queue.put({
                "method": "show_transfer_toast",
                "args": {
                    "package_name": package_name,
                    "link_count": link_count,
                    "autostart_enabled": autostart_enabled
                }
            })
        except Exception as e:
            log.debug(f"Toast anzeigen fehlgeschlagen: {e}")

def show_offline_toast(package_name, online_count, total_count):
    """Show a toast notification for a package with offline links."""
    global gui_window
    if gui_window:
        try:
            from gui import ToastManager
            _toast_queue.put({
                "method": "show_toast",
                "args": {
                    "title": "ClickNLoad Bridge",
                    "line1": f"Paket: {package_name}",
                    "line2": f"{online_count} von {total_count} Links online",
                    "line3": "Paket wurde entfernt (offline Links erkannt)",
                    "duration": 10,
                    "accent_color": "#e74c3c",
                    "bg_color": "#193D43",
                    "fg_color": "#DDF1F6"
                }
            })
        except Exception as e:
            log.debug(f"Offline-Toast anzeigen fehlgeschlagen: {e}")

def check_package_and_notify(package_name, link_count, autostart_enabled=True):
    """Check package status for offline links and show appropriate toast."""
    global myjd
    if not myjd:
        log.debug(f"check_package_and_notify: myjd nicht verfügbar für '{package_name}'")
        return

    log.info(f"Starte Paket-Status-Prüfung für '{package_name}' ({link_count} Links)")

    def _check():
        try:
            status = myjd.check_package_status(package_name, wait_seconds=2)

            if not status["found"]:
                log.info(f"Paket '{package_name}' nicht im Linkgrabber (evtl. bereits in Downloads)")
                return

            online = status["online"]
            offline = status["offline"]
            total = status["total"]
            uuid = status["uuid"]

            if offline > 0:
                # Has offline links - delete package
                log.warning(f"Paket '{package_name}' hat {offline} offline Link(s) von {total} – wird gelöscht")
                myjd.delete_package(uuid)
                show_offline_toast(package_name, online, total)
            else:
                # All links online - show success toast
                log.info(f"Paket '{package_name}' erfolgreich: {online}/{total} Links online")
                show_transfer_toast(package_name, link_count, autostart_enabled)

        except Exception as e:
            log.error(f"Fehler beim Prüfen des Paket-Status: {e}")

    t = threading.Thread(target=_check, daemon=True)
    t.start()
    log.debug(f"Paket-Prüf-Thread gestartet für '{package_name}'")

# Container-Dateien, die der Downloads-Watcher automatisch verarbeitet
CONTAINER_EXTS = {f".{container_type}": container_type for container_type in CONTAINER_TYPES}

# Poll-Intervall des Container-Watchers in Sekunden (Tests verkürzen es).
WATCH_INTERVAL = 5

# Wartezeit bis zum erneuten Versuch einer fehlgeschlagenen .dlc (verdoppelt sich je Fehlversuch)
DLC_RETRY_DELAY = 5 * 60
DLC_RETRY_MAX_DELAY = 60 * 60
# Nachbereitung, wenn der Container angenommen wurde, aber Pakete/Autostart noch fehlen
DLC_FOLLOWUP_DELAY = 15
DLC_FOLLOWUP_ATTEMPTS = 8


def _retry_delay(attempts):
    """Wartezeit nach dem n-ten Fehlversuch (verdoppelt sich, gedeckelt)."""
    return min(DLC_RETRY_DELAY * 2 ** (attempts - 1), DLC_RETRY_MAX_DELAY)


def _finish_dlc_later(before, autostart, label):
    """Holt Verschieben/Starten nach angenommenem Container nach – ohne erneuten Upload."""
    delay = DLC_FOLLOWUP_DELAY
    for attempt in range(1, DLC_FOLLOWUP_ATTEMPTS + 1):
        time.sleep(delay)
        if not myjd:
            return
        try:
            packages = myjd.finish_dlc(before, autostart)
        except Exception as e:
            log.warning(f"DLC-Nachbereitung '{label}' ({attempt}/{DLC_FOLLOWUP_ATTEMPTS}) fehlgeschlagen: {e}")
            delay = _retry_delay(attempt)
            continue
        if packages:
            log.info(f"DLC-Nachbereitung '{label}' erledigt: {len(packages)} Paket(e)")
            for pkg in packages:
                show_transfer_toast(pkg.get("name", label), pkg.get("link_count", 0), autostart)
            return
        delay = min(delay * 2, DLC_RETRY_MAX_DELAY)
    log.error(f"DLC-Nachbereitung '{label}' aufgegeben – Pakete bitte im Linkgrabber prüfen")


def _start_dlc_followup(before, autostart, label):
    """Startet die Nachbereitung im Hintergrund."""
    threading.Thread(target=_finish_dlc_later, args=(before, autostart, label),
                     daemon=True, name="dlc-followup").start()

def _dlc_file_is_stable(full, pending):
    """Prüft, ob eine Container-Datei fertig geschrieben ist (Größe unverändert)."""
    try:
        size = os.stat(full).st_size
    except OSError:
        return False
    if not size:
        return False  # gerade erst angelegt
    if pending.get(full) != size:
        # Erster Fund oder Datei wird noch geschrieben -> nächsten Durchlauf abwarten
        pending[full] = size
        log.info(f"Container-Watcher: '{os.path.basename(full)}' wird noch geschrieben "
                 f"({size} Bytes) – warte")
        return False
    pending.pop(full, None)
    return True

# Laufende Watcher-/Server-Threads, damit "Bridge stoppen" sie wirklich beendet.
_watcher_stop = None
_watcher_thread = None
_servers = []
_port80_server = None


def stop_container_watcher():
    """Haelt den Container-Watcher an (laufender Upload darf noch fertig werden)."""
    stop_event = _watcher_stop
    if stop_event is not None:
        stop_event.set()
    thread = _watcher_thread
    if thread is not None and thread.is_alive():
        thread.join(timeout=3)
    log.info("Container-Watcher angehalten")
    return True


# FOLDERID_Downloads: der vom Benutzer eingestellte Downloads-Ordner, auch bei
# OneDrive-Umleitung. %USERPROFILE%\Downloads ist nur der Rückfallwert.
FOLDERID_DOWNLOADS = "{374DE290-123F-4565-9164-39C4925E467B}"


def _known_folder_path(guid):
    """Pfad einer Windows-Known-Folder-GUID (SHGetKnownFolderPath)."""
    import ctypes
    import ctypes.wintypes
    import uuid

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.wintypes.DWORD),
                    ("Data2", ctypes.wintypes.WORD),
                    ("Data3", ctypes.wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

    folder_id = GUID.from_buffer_copy(uuid.UUID(guid).bytes_le)
    path = ctypes.c_wchar_p()
    result = ctypes.windll.shell32.SHGetKnownFolderPath(
        ctypes.byref(folder_id), 0, None, ctypes.byref(path))
    if result != 0 or not path.value:
        raise OSError(f"SHGetKnownFolderPath fehlgeschlagen (0x{result & 0xFFFFFFFF:08X})")
    try:
        return path.value
    finally:
        ctypes.windll.ole32.CoTaskMemFree(path)


def get_downloads_folder():
    r"""Downloads-Ordner des Benutzers über den Windows-Known-Folder.

    Fällt auf %USERPROFILE%\Downloads zurück, wenn die Abfrage scheitert.
    """
    try:
        folder = _known_folder_path(FOLDERID_DOWNLOADS)
        if folder:
            return folder
    except Exception as e:
        log.debug(f"Downloads-Ordner per Known Folder nicht ermittelbar: {e}")
    return os.path.join(os.path.expanduser("~"), "Downloads")


def start_container_watcher(download_folder=None):
    """Überwacht einen Ordner auf neue Container-Dateien (.dlc/.ccf/.rsdf)."""
    global myjd, config, _watcher_stop, _watcher_thread

    if _watcher_thread is not None and _watcher_thread.is_alive():
        # Nach einem Stopp laeuft evtl. noch ein Upload im alten Thread aus.
        # Kurz warten, damit nach dem Neustart nicht zwei Watcher parallel laufen.
        log.info("Vorheriger Container-Watcher laeuft noch aus – warte auf Ende")
        _watcher_thread.join(timeout=60)
        if _watcher_thread.is_alive():
            log.warning("Vorheriger Container-Watcher laeuft weiter – starte trotzdem neu")
    _watcher_stop = threading.Event()
    stop_event = _watcher_stop
    
    if download_folder is None:
        download_folder = get_downloads_folder()
    
    # Stelle sicher dass der Ordner existiert
    if not os.path.isdir(download_folder):
        log.warning(f"Container-Watcher: Ordner '{download_folder}' existiert nicht")
        return
    
    # Merke bereits gesehene Dateien (Set von Dateinamen oder Timestamps)
    seen_files = set()
    # Pfad -> zuletzt gesehene Dateigröße
    pending = {}
    # Pfad -> (Fehlversuche, Zeitpunkt des nächsten Versuchs) für fehlgeschlagene Dateien
    retries = {}
    # Initial-Scan: merke existierende Container-Dateien
    try:
        for f in os.listdir(download_folder):
            if os.path.splitext(f)[1].lower() in CONTAINER_EXTS:
                full = os.path.join(download_folder, f)
                seen_files.add(full)
    except Exception:
        pass
    
    log.info(f"Container-Watcher gestartet auf '{download_folder}'")
    log.info(f"Beobachtete Endungen: {', '.join(sorted(CONTAINER_EXTS))}")
    
    def _watch():
        while not stop_event.is_set():
            try:
                if stop_event.wait(WATCH_INTERVAL):
                    break
                # Einträge für inzwischen verschwundene Dateien verwerfen
                for path in {*pending, *retries}:
                    if not os.path.exists(path):
                        pending.pop(path, None)
                        retries.pop(path, None)
                if not myjd:
                    continue
                
                for f in os.listdir(download_folder):
                    container_type = CONTAINER_EXTS.get(os.path.splitext(f)[1].lower())
                    if not container_type:
                        continue
                    full = os.path.join(download_folder, f)
                    if full in seen_files:
                        continue
                    
                    attempts, retry_at = retries.get(full, (0, 0))
                    if time.time() < retry_at:
                        # Fehlversuch: erst nach Ablauf der Wartezeit erneut
                        continue

                    if not _dlc_file_is_stable(full, pending):
                        continue

                    try:
                        with open(full, 'rb') as fh:
                            dlc_content = fh.read()
                        try:
                            _, packages = myjd.add_container(
                                container_type, dlc_content,
                                autostart=config.get("autostart_downloads", True))
                        except DlcAcceptedError as e:
                            # Container liegt bereits bei JDownloader: nicht erneut hochladen,
                            # aber Verschieben/Starten im Hintergrund nachholen.
                            log.warning(f"Container-Watcher: '{f}' angenommen, danach Fehler: {e} – "
                                        f"Nachbereitung läuft im Hintergrund")
                            _start_dlc_followup(e.before, e.autostart, f)
                        else:
                            log.info(f"Container-Watcher: '{f}' ({container_type.upper()}) "
                                     f"verarbeitet ({len(packages)} Paket(e))")
                            for pkg in packages:
                                show_transfer_toast(pkg.get("name", f), pkg.get("link_count", 0),
                                                    config.get("autostart_downloads", True))
                    except Exception as e:
                        # Upload nicht angenommen: nach der Wartezeit erneut versuchen
                        attempts += 1
                        delay = _retry_delay(attempts)
                        retries[full] = (attempts, time.time() + delay)
                        log.error(f"Container-Watcher: Fehler bei '{f}' "
                                  f"({container_type.upper()}, Versuch {attempts}): {e} – "
                                  f"nächster Versuch in {max(1, delay // 60)} min")
                        continue

                    # Übertragen: Datei entfernen und als erledigt merken
                    try:
                        os.remove(full)
                        log.info(f"Container-Watcher: '{f}' gelöscht")
                    except Exception as e:
                        log.warning(f"Container-Watcher: '{f}' konnte nicht gelöscht werden: {e}")
                    seen_files.add(full)
                    retries.pop(full, None)
            
            except Exception as e:
                log.error(f"Container-Watcher-Fehler: {e}")
                stop_event.wait(10)
        log.info("Container-Watcher beendet")

    _watcher_thread = threading.Thread(target=_watch, daemon=True, name="container-watcher")
    _watcher_thread.start()

GREEN_TRAY_ICON = None

def load_tray_icon():
        # Fallback: gruener Kreis
    global GREEN_TRAY_ICON
    try:
        from PIL import Image
        base = os.path.dirname(sys.argv[0]) if getattr(sys, 'frozen', False) else os.path.dirname(__file__)
        ico_path = os.path.join(base, "icon.ico")
        if os.path.exists(ico_path):
            img = Image.open(ico_path)
            # Konvertiere zu RGBA falls noetig
            if img.mode != 'RGBA':
                img = img.convert('RGBA')
            # Resize auf 64x64 fuer Systray
            img = img.resize((64, 64), Image.LANCZOS)
            return img
    except Exception as e:
        log.debug(f"icon.ico laden fehlgeschlagen: {e}")
    # Fallback: gruener Kreis
    try:
        from PIL import Image, ImageDraw
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.ellipse((8, 8, 56, 56), fill=(0, 200, 0, 255))
        draw.ellipse((16, 16, 48, 48), fill=(0, 100, 0, 255))
        return img
    except Exception:
        return None

GREEN_TRAY_ICON = load_tray_icon()

config = None
myjd = None

def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
        handlers=[
            logging.FileHandler(os.path.join(os.path.dirname(__file__), "bridge.log"), encoding="utf-8"),
            logging.StreamHandler()
        ]
    )

class BridgeStartError(Exception):
    """Startfehler mit kurzer Meldung für die Statuszeile und Details für den Dialog."""

    def __init__(self, message, details=""):
        super().__init__(message)
        self.details = details


def _port_busy_error(port, error):
    """Verständliche Meldung samt Lösung, wenn der Port schon belegt ist."""
    if port == 9666:
        message = "Port 9666 belegt – dort läuft wahrscheinlich JDownloader"
        details = (
            "Auf Port 9666 nimmt bereits ein Click'n'Load-Server Links entgegen – "
            "in der Regel der von JDownloader.\n\n"
            "Lösung:\n"
            "• JDownloader beenden und die Bridge erneut starten.\n"
            "• Oder in JDownloader Click'n'Load ausschalten:\n"
            "  Einstellungen → Erweiterungen → Click'n'Load (Häkchen entfernen),\n"
            "  danach die Bridge erneut starten.\n"
            "• Alternativ in den Einstellungen der Bridge einen anderen Port eintragen.\n\n"
            "Die Bridge braucht diesen Port, damit Links aus dem Browser ankommen.\n\n"
            f"Technisch: {error}"
        )
    else:
        message = f"Port {port} ist bereits belegt"
        details = (
            f"Ein anderes Programm nutzt bereits Port {port}.\n\n"
            "Lösung: das Programm beenden oder in den Einstellungen der Bridge "
            "einen freien Port eintragen.\n\n"
            f"Technisch: {error}"
        )
    return BridgeStartError(message, details)


def start_bridge_components(cfg):
    global config, myjd, _port80_server
    setup_logging()
    config = cfg
    from myjd import MyJDownloader
    myjd = MyJDownloader(cfg["myjd_email"], cfg["myjd_password"], cfg["myjd_device_name"])
    
    # Retry initial connect (API kann kurzzeitig nicht erreichbar sein)
    for attempt in range(5):
        try:
            myjd.connect()
            myjd.list_devices()
            log.info("MyJDownloader verbunden")
            break
        except Exception as e:
            log.warning(f"Verbindung {attempt+1}/5 fehlgeschlagen: {e}")
            time.sleep(3)
    else:
        log.error("MyJDownloader konnte nicht verbunden werden")
        raise Exception("MyJDownloader nicht erreichbar")

    host = cfg.get("listen_host", "127.0.0.1")
    port = cfg.get("cnl_port", 9666)

    try:
        try:
            server = ThreadedHTTPServer((host, port), CNLHandler)
        except OSError as e:
            log.error(f"Port {host}:{port} nicht verfuegbar: {e}")
            raise _port_busy_error(port, e) from e
        _servers.append(server)
        log.info(f"HTTP-Server auf {host}:{port}")

        try:
            _port80_server = ThreadedHTTPServer(("127.0.0.1", 80), CNLHandler)
            threading.Thread(target=_port80_server.serve_forever, daemon=True,
                             name="port80-listener").start()
            log.info("Zusaetzlicher Listener auf 127.0.0.1:80")
        except Exception as e:
            _port80_server = None
            log.debug(f"Port 80 nicht verfuegbar: {e}")

        # Starte Container-Ordner-Watcher (Downloads-Verzeichnis)
        start_container_watcher()

        return server
    except Exception:
        # Ein fehlgeschlagener Start darf keine halb gestartete Bridge hinterlassen.
        log.error("Bridge-Start fehlgeschlagen – bereits gestartete Komponenten "
                  "werden wieder abgebaut", exc_info=True)
        try:
            stop_bridge_components()
        except Exception as e:
            log.warning(f"Abbau nach fehlgeschlagenem Start fehlgeschlagen: {e}")
        raise


def _shutdown_server(server, timeout=5.0):
    """Beendet einen HTTP-Server, ohne den Aufrufer blockieren zu koennen.

    shutdown() wartet, bis serve_forever() beendet ist. Wurde serve_forever()
    nie gestartet (Start scheiterte vorher), blockiert es endlos - deshalb wird
    hier nur bei laufendem Server heruntergefahren und zusaetzlich mit Timeout.
    Der Socket wird danach in jedem Fall mit server_close() freigegeben.
    """
    stopped = False
    if getattr(server, "serving", False):
        finished = threading.Event()

        def _do_shutdown():
            try:
                server.shutdown()
            except Exception as e:
                log.warning(f"HTTP-Server shutdown fehlgeschlagen: {e}")
            finally:
                finished.set()

        threading.Thread(target=_do_shutdown, daemon=True,
                         name="server-shutdown").start()
        if finished.wait(timeout):
            stopped = True
        else:
            log.warning("HTTP-Server reagiert nicht auf shutdown – "
                        "schliesse Socket direkt")
    try:
        server.server_close()
    except Exception as e:
        log.debug(f"server_close fehlgeschlagen: {e}")
    return stopped


def stop_bridge_components():
    """Beendet HTTP-Server (inkl. Port 80) und Container-Watcher."""
    global _port80_server
    stopped = 0
    for server in list(_servers):
        if _shutdown_server(server):
            stopped += 1
    _servers.clear()

    if _port80_server is not None:
        _shutdown_server(_port80_server)
        _port80_server = None

    stop_container_watcher()
    log.info(f"Bridge gestoppt ({stopped} HTTP-Server)")
    return stopped > 0

class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    # True, solange serve_forever() laeuft. Ist es nie gestartet worden,
    # blockiert shutdown() - siehe _shutdown_server().
    serving = False

    def serve_forever(self, poll_interval=0.5):
        self.serving = True
        try:
            super().serve_forever(poll_interval)
        finally:
            self.serving = False

CNL2_PAGE = b"""<!DOCTYPE html>
<html><head><title>ClickNLoad</title></head>
<body>
<script>
window.addEventListener('message', function(e) {
    try {
        var data = typeof e.data === 'string' ? JSON.parse(e.data) : e.data;
        if (data && data.urls) {
            var xhr = new XMLHttpRequest();
            xhr.open('POST', '/cnl2', true);
            xhr.setRequestHeader('Content-Type', 'application/x-www-form-urlencoded');
            var urls = Array.isArray(data.urls) ? data.urls.join('\\n') : data.urls;
            xhr.send('urls=' + encodeURIComponent(urls));
        }
    } catch(ex) {}
});
if (window CNLJS) CNLJS.sendLinks = function(urls) {
    var xhr = new XMLHttpRequest();
    xhr.open('POST', '/cnl2', true);
    xhr.setRequestHeader('Content-Type', 'application/x-www-form-urlencoded');
    xhr.send('urls=' + encodeURIComponent(urls.join ? urls.join('\\n') : urls));
};
</script>
</body></html>"""

class CNLHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log.info(f"HTTP: {fmt % args}")

    def _cors_headers(self):
        # Der Browser schickt im Preflight, welche Header die Seite setzen will.
        # Erlaubt man einen davon nicht, blockiert er den eigentlichen POST -
        # im Log steht dann nur noch die OPTIONS-Zeile.
        requested = self.headers.get('Access-Control-Request-Headers')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers',
                         requested or 'Content-Type, X-Requested-With')
        self.send_header('Access-Control-Max-Age', '86400')
        # Private-Network-Access-Preflight (aeltere Chromium-Versionen).
        self.send_header('Access-Control-Allow-Private-Network', 'true')

    def do_OPTIONS(self):
        log.info(f"OPTIONS {self.path} origin={self.headers.get('Origin')} "
                 f"headers={self.headers.get('Access-Control-Request-Headers')} "
                 f"pna={self.headers.get('Access-Control-Request-Private-Network')}")
        self.send_response(200)
        self._cors_headers()
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        raw = self.rfile.read(length).decode('utf-8', errors='ignore')
        log.info(f"POST {self.path} len={length}")
        log.info(f"POST body: {raw[:800]}")

        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)
            cnl_paths = ('/cnl2', '/cnl', '/addurl', '/')
            if path in cnl_paths:
                self.handle_cnl2(raw)
            elif path in ('/flash/add', '/flash/addcrypted', '/flash/addcrypted2'):
                # Click'n'Load 1 schickt ihre Daten direkt an /flash/add - je nach
                # Seite als Linkliste oder als verschluesselten Block.
                if 'crypted=' in raw and 'jk=' in raw:
                    self.handle_addcrypted2(raw)
                else:
                    self.handle_cnl2(raw)
            elif path == '/dlc':
                # ?type=dlc|ccf|rsdf, Standard ist dlc (alte Erweiterungen)
                self.handle_dlc(raw, query.get('type', ['dlc'])[0].lower())
            elif path == '/api/links':
                self.handle_api_links(raw)
            else:
                log.info(f"Unbekannter POST-Pfad: {self.path} data={raw[:200]}")
                self.send_response(200)
                self._cors_headers()
                self.send_header('Content-Type', 'text/html')
                self.end_headers()
                self.wfile.write(b'OK')
        except (BrokenPipeError, ConnectionResetError) as e:
            log.warning(f"Verbindung getrennt: {e}")
        except Exception as e:
            log.error(f"Handler-Fehler: {e}")
            try:
                self.send_response(200)
                self._cors_headers()
                self.send_header('Content-Type', 'text/html')
                self.end_headers()
                self.wfile.write(b'OK')
            except Exception:
                pass

    def do_GET(self):
        try:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if 'url' in qs or 'urls' in qs:
                log.info(f"GET mit URL-Parametern: {self.path}")
                raw = urllib.parse.urlencode(
                    {k: v[0] if len(v) == 1 else v
                     for k, v in qs.items()},
                    doseq=True)
                self.handle_cnl2(raw)
                return
            if self.path == '/health':
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self._cors_headers()
                self.end_headers()
                self.wfile.write(b'{"status":"ok"}')
            elif self.path == '/jdcheck.js':
                log.info("JD-Check: JDownloader erreichbar")
                self.send_response(200)
                self.send_header('Content-Type', 'application/javascript')
                self._cors_headers()
                self.end_headers()
                self.wfile.write(b'window.jdownloader = true;')
            elif self.path == '/flash/add':
                log.info("Flash-CNL: sende OK")
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self._cors_headers()
                self.end_headers()
                self.wfile.write(b'<html><body>OK</body></html>')
            else:
                log.info(f"GET {self.path} — sende CNL2-Seite")
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self._cors_headers()
                self.end_headers()
                self.wfile.write(CNL2_PAGE)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            log.warning(f"GET-Fehler: {e}")

    def handle_cnl2(self, raw):
        urls = []
        for part in raw.split('&'):
            if part.startswith('urls='):
                decoded = urllib.parse.unquote(part[5:])
                for u in decoded.split('\n'):
                    u = u.strip()
                    if u:
                        urls.append(u)
            elif part.startswith('url='):
                url = urllib.parse.unquote(part[4:])
                if url:
                    urls.append(url)
            elif part.startswith('addurl='):
                url = urllib.parse.unquote(part[7:])
                if url:
                    urls.append(url)
        if not urls:
            self.send_response(200)
            self._cors_headers()
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(b'OK')
            return

        log.info(f"CNL2: {len(urls)} URLs")
        params = urllib.parse.parse_qs(raw)
        passwords = (params.get('passwords') or [''])[0] or None
        # CNL1 schickt den Paketnamen mit ('package='), sonst aus dem ersten Link.
        package = (params.get('package') or [''])[0].strip()
        if not package:
            package = urls[0].split('/')[-1].rsplit('.', 1)[0] if '/' in urls[0] else urls[0]
        result = myjd.add_links(urls, package_name=package, passwords=passwords,
                                autostart=config.get("autostart_downloads", True))
        log.info(f"Linkgrabber Job: {result.get('id')}")

        # Zeige Toast mit erzeugtem Paketnamen
        show_transfer_toast(package, len(urls), config.get("autostart_downloads", True))

        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self._cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps({"status": "ok", "count": len(urls)}).encode())

    def handle_addcrypted2(self, raw):
        data = urllib.parse.parse_qs(raw, keep_blank_values=True)
        crypted = data.get('crypted', [''])[0]
        jk = data.get('jk', [''])[0]
        package = data.get('package', [''])[0]
        passwords = data.get('passwords', [''])[0]

        log.info(f"addcrypted2: crypted len={len(crypted)}")

        if not crypted or not jk:
            log.warning("addcrypted2: crypted oder jk fehlt")
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._cors_headers()
            self.end_headers()
            self.wfile.write(b'{"status":"error","msg":"missing crypted or jk"}')
            return

        try:
            import re as _re

            # Fix base64 padding
            crypted_padded = crypted + '=' * (-len(crypted) % 4)
            encrypted = base64.b64decode(crypted_padded)
            log.info(f"addcrypted2: crypted_raw={crypted[:60]}... len={len(crypted)} b64len={len(encrypted)}")

            m = _re.search(r"return\s+'([0-9a-fA-F]+)'", jk)
            if not m:
                log.warning(f"addcrypted2: Key nicht gefunden in jk: {jk[:100]}")
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self._cors_headers()
                self.end_headers()
                self.wfile.write(b'{"status":"error","msg":"key not found in jk"}')
                return

            key_hex = m.group(1)
            key = bytes.fromhex(key_hex)
            log.info(f"addcrypted2: Key-Laenge={len(key)} Bytes, Package={package}")

            # CNL2: AES-CBC, IV = key, NoPadding
            from Crypto.Cipher import AES
            # Pad to block boundary with null bytes for NoPadding
            padded_len = ((len(encrypted) + 15) // 16) * 16
            encrypted_padded = encrypted + b'\x00' * (padded_len - len(encrypted))
            cipher = AES.new(key, AES.MODE_CBC, iv=key)
            decrypted = cipher.decrypt(encrypted_padded)

            # Strip to original ciphertext length (remove null-padded block artifacts)
            decrypted = decrypted[:len(encrypted)]
            # Strip PKCS#7 padding first
            if decrypted:
                pad_len = decrypted[-1]
                if 1 <= pad_len <= 16 and decrypted[-pad_len:] == bytes([pad_len] * pad_len):
                    decrypted = decrypted[:-pad_len]
            # Strip trailing null bytes
            while decrypted and decrypted[-1] == 0:
                decrypted = decrypted[:-1]

            urls_text = decrypted.decode('utf-8', errors='replace')
            # Split on <br> tags, \r\n, or \n
            import re as _re2
            urls = _re2.split(r'\s*(?:<\s*br\s*/?\s*>\s*|[\r\n]+)\s*', urls_text)
            urls = [u.strip() for u in urls if u.strip()]
            log.info(f"addcrypted2: {len(urls)} URLs entschluesselt aus '{package}'")
            for i, u in enumerate(urls):
                log.info(f"  URL {i+1}: {u[:150]}")

        except Exception as e:
            log.error(f"addcrypted2 Fehler: {e}")
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"status": "error", "msg": str(e)}).encode())
            return

        result = myjd.add_links(urls, package_name=package, passwords=passwords if passwords else None, autostart=config.get("autostart_downloads", True))
        
        # Toast sofort anzeigen (erfolgreich übertragen)
        pkg_name = package if package else f"filecrypt.cc Paket ({len(urls)} Links)"
        show_transfer_toast(pkg_name, len(urls), config.get("autostart_downloads", True))
        
        # Hintergrund: Paket-Status prüfen (offline-Erkennung)
        check_package_and_notify(pkg_name, len(urls), config.get("autostart_downloads", True))

        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self._cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps({"status": "ok", "count": len(urls)}).encode())

    def handle_dlc(self, raw, container_type='dlc'):
        if container_type not in CONTAINER_TYPES:
            container_type = 'dlc'
        dlc_content = raw
        if raw.startswith('b64='):
            # Binaersicherer Weg: Base64 im Body (App-interne Uebergabe)
            try:
                dlc_content = base64.b64decode(urllib.parse.unquote(raw[4:]))
            except Exception as e:
                log.warning(f"b64-Dekodierung fehlgeschlagen: {e}")
                dlc_content = b""
        elif raw.startswith('dlc='):
            dlc_content = urllib.parse.unquote(raw[4:])
        log.info(f"{container_type.upper()} empfangen ({len(dlc_content)} Bytes)")

        hint = None
        try:
            _, packages = myjd.add_container(container_type, dlc_content,
                                             autostart=config.get("autostart_downloads", True))
        except DlcAcceptedError as e:
            # Container liegt bereits bei JDownloader – ein erneuter Upload des
            # Clients würde doppelte Pakete anlegen, also Erfolg mit Hinweis melden.
            log.warning(f"DLC angenommen, Paketabfrage fehlgeschlagen: {e} – Nachbereitung läuft im Hintergrund")
            packages = []
            hint = ("Container wurde von JDownloader angenommen, die Paketabfrage schlug aber fehl. "
                    "Bitte nicht erneut senden – Verschieben/Starten wird nachgeholt.")
            _start_dlc_followup(e.before, e.autostart, container_type.upper())

        # Check each package status and show toast
        for pkg in packages:
            pkg_name = pkg.get("name", f"{container_type.upper()} Paket")
            link_count = pkg.get("link_count", 0)
            show_transfer_toast(pkg_name, link_count, config.get("autostart_downloads", True))
            check_package_and_notify(pkg_name, link_count, config.get("autostart_downloads", True))

        response = {"status": "ok", "packages": packages}
        if hint:
            response["accepted"] = True
            response["warning"] = hint

        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self._cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps(response).encode())

    def handle_api_links(self, raw):
        try:
            data = json.loads(raw)
            urls = data.get("links", [])
            if not urls:
                self.send_response(200)
                self._cors_headers()
                self.end_headers()
                return
        except Exception:
            self.send_response(200)
            self._cors_headers()
            self.end_headers()
            return

        result = myjd.add_links(urls, autostart=config.get("autostart_downloads", True))
        
        show_transfer_toast("API Übertragung", len(urls), config.get("autostart_downloads", True))
        
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self._cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps({"status": "ok", "job_id": result.get("id")}).encode())

    def log_message(self, format, *args):
        log.debug("%s - %s" % (self.address_string(), format % args))

def main():
    global config
    from run import load_config
    config = load_config()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
        force=True,
        handlers=[
            logging.FileHandler(os.path.join(os.getcwd(), "bridge.log"), encoding="utf-8"),
            logging.StreamHandler()
        ]
    )

    log.info("=== ClickNLoad Bridge ===")
    log.info("Starte Komponenten...")

    server = start_bridge_components(config)
    log.info("Bridge bereit")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("Beende...")
    finally:
        server.shutdown()

if __name__ == "__main__":
    main()
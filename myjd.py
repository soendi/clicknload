import myjdapi
import logging
import time
import base64
import requests
import threading

log = logging.getLogger("cnl")

# Globaler Request-Timeout (connect=5s, read=30s)
requests.adapters.DEFAULT_RETRIES = 3


# Container-Formate, die JDownloader per /linkgrabberv2/addContainer versteht.
CONTAINER_TYPES = ("dlc", "ccf", "rsdf")


def _container_data_url(dlc_content, container_type="dlc"):
    """Verpackt Container-Inhalt als Data-URL.

    JDownloader liest den 'content'-Parameter von /linkgrabberv2/addContainer
    per getInputStreamFromBase64DataURL() ein und verlangt dort die Form
    '...;base64,<base64>'. Reines Base64 wird mit 'Invalid DataURL'
    abgewiesen und die API antwortet mit INTERNAL_SERVER_ERROR. Den Typ wertet
    JDownloader als Dateiendung aus (dlc/ccf/rsdf).
    """
    if isinstance(dlc_content, str):
        dlc_bytes = dlc_content.encode("utf-8")
    else:
        dlc_bytes = dlc_content
    container_type = (container_type or "dlc").lower()
    if container_type not in CONTAINER_TYPES:
        raise ValueError(f"Unbekannter Container-Typ: {container_type}")
    return (f"data:application/{container_type};base64,"
            + base64.b64encode(dlc_bytes).decode())

# Fehlerarten, bei denen eine Neuverbindung helfen kann (Session/Verbindung).
_RECONNECT_ERRORS = tuple(
    getattr(myjdapi, name) for name in (
        "MYJDConnectionException",
        "MYJDSessionException",
        "MYJDTokenInvalidException",
        "MYJDDecodeException",
    ) if hasattr(myjdapi, name)
) + (
    requests.exceptions.RequestException,
    ConnectionError,
    TimeoutError,
)

# Kurzhinweise zu Fehlerarten, die JDownloader bzw. der Connection-Server meldet
_ERROR_HINTS = {
    "INTERNAL_SERVER_ERROR": "JDownloader konnte den Aufruf nicht verarbeiten",
    "BAD_PARAMETERS": "Parameter wurden abgelehnt",
    "AUTH_FAILED": "Anmeldung am Gerät fehlgeschlagen (Zugangsdaten prüfen)",
    "FILE_NOT_FOUND": "Datei auf dem Gerät nicht gefunden",
    "API_COMMAND_NOT_FOUND": "Befehl wird von dieser JDownloader-Version nicht unterstützt",
    "API_INTERFACE_NOT_FOUND": "Schnittstelle wird von dieser JDownloader-Version nicht unterstützt",
    "OVERLOAD": "Gerät ist überlastet",
    "TOO_MANY_REQUESTS": "zu viele Anfragen",
    "MAINTENANCE": "MyJDownloader ist in Wartung",
    "OUTDATED": "veraltete API-Version",
}


def _describe_error(exc):
    """Kurze Fehlerbeschreibung (Quelle/Typ + Hinweis) ohne den Request-Dump von myjdapi."""
    source = getattr(exc, "source", None)
    err_type = None
    for line in str(exc).splitlines():
        line = line.strip()
        if line.startswith("TYPE:"):
            err_type = line.split(":", 1)[1].strip()
            break
    if not err_type:
        err_type = exc.__class__.__name__
    label = f"{source}/{err_type}" if source else err_type
    hint = _ERROR_HINTS.get(err_type.upper())
    return f"{label} – {hint}" if hint else label


def _needs_reconnect(exc):
    """Nur echte Session-/Verbindungsfehler rechtfertigen eine Neuverbindung."""
    return isinstance(exc, _RECONNECT_ERRORS)


class DlcAcceptedError(Exception):
    """Container wurde von JDownloader angenommen, die Nachbereitung fehlt noch.

    Ein erneutes Hochladen würde doppelte Pakete erzeugen. `before` ist der
    Linkgrabber-Bestand vor dem Upload, damit finish_dlc() die neuen Pakete
    später ohne erneuten Upload findet.
    """

    def __init__(self, message, before=None, autostart=False):
        super().__init__(message)
        self.before = before or {}
        self.autostart = autostart


class MyJDownloader:
    def __init__(self, email, password, device_name):
        self.email = email
        self.password = password
        self.device_name = device_name
        self._api = myjdapi.Myjdapi()
        self._api.set_app_key("clicknload_bridge")
        self._lock = threading.Lock()
        # Timeout fÃƒÂ¼r alle API-Calls erhÃƒÂ¶hen
        if hasattr(self._api, '_session') and isinstance(self._api._session, requests.Session):
            self._api._session.request = self._request_with_timeout(self._api._session.request)
        self._device = None

    def _request_with_timeout(self, original_request):
        def wrapper(*args, **kwargs):
            kwargs['timeout'] = (10, 30)  # connect=10s, read=30s (erzwingen)
            return original_request(*args, **kwargs)
        return wrapper

    def connect(self):
        log.info("Verbinde mit MyJDownloader...")
        self._api.connect(self.email, self.password)
        log.info("Verbunden")
        self._start_keepalive()

    def _start_keepalive(self):
        import threading

        def ping():
            while True:
                time.sleep(4 * 3600)
                try:
                    if self._api.is_connected():
                        self._api.list_devices()
                        log.debug("Keepalive: Session aktiv")
                except Exception:
                    log.warning("Keepalive: Session abgelaufen, wird bei nächstem Aufruf erneuert")

        t = threading.Thread(target=ping, daemon=True, name="myjd-keepalive")
        t.start()

    def list_devices(self):
        devices = self._api.list_devices()
        if not devices:
            raise Exception("Geräteliste leer – API-Verbindung prüfen")
        for dev in devices:
            if dev.get("name") == self.device_name:
                self._device = self._api.get_device(self.device_name)
                log.info(f"Device '{self.device_name}' gefunden")
                return devices
        names = [d.get("name", "?") for d in devices]
        raise Exception(f"Device '{self.device_name}' nicht gefunden. Verfügbar: {names}")

    def _ensure_connected(self):
        now = time.time()
        if now - getattr(self, "_last_call", 0) > 1200:
            log.info("Token altert (20min), erneuere vorbeugend ...")
            try:
                self._api.connect(self.email, self.password)
            except Exception:
                pass
            self._device = None
        if not self._api.is_connected():
            log.info("Token abgelaufen, verbinde neu...")
            self._api.connect(self.email, self.password)
            self._device = None
        if not self._device:
            self.list_devices()

    def _call(self, func, *args, **kwargs):
        with self._lock:
            self._ensure_connected()
            last_error = None
            for attempt in range(4):
                try:
                    result = func(*args, **kwargs)
                    self._last_call = time.time()
                    return result
                except Exception as e:
                    last_error = e
                    if not _needs_reconnect(e):
                        # Fehler von JDownloader bzw. der API: die Verbindung steht,
                        # eine Neuverbindung würde daran nichts ändern.
                        message = _describe_error(e)
                        log.error(f"JDownloader-Fehler: {message}")
                        raise RuntimeError(f"JDownloader-Fehler: {message}") from e
                    if attempt == 3:
                        break
                    log.warning(f"Verbindungs-/Sessionfehler ({_describe_error(e)}), versuche Neuverbindung")
                    time.sleep(2)
                    self._api.connect(self.email, self.password)
                    self._device = None
                    self.list_devices()
            log.error("MyJDownloader-Verbindung verloren – beim nächsten Aufruf wird neu verbunden")
            raise last_error

    def add_links(self, urls, package_name=None, passwords=None, autostart=False):
        if isinstance(urls, str):
            urls = [urls]

        params = {
            "links": "\n".join(urls),
            "autostart": autostart,
            "packageName": package_name or "",
            "extractPassword": "",
            "downloadPassword": "",
            "destinationFolder": "",
            "priority": "DEFAULT",
            "overwritePackagizerRules": False
        }

        if passwords:
            if isinstance(passwords, str):
                passwords = [passwords]
            params["extractPassword"] = passwords[0] if passwords else ""
            params["downloadPassword"] = passwords[0] if passwords else ""

        log.info(f"Sende {len(urls)} Links an '{self.device_name}'")
        log.info(f"Params: links={len(urls)} chars, pkg='{params.get('packageName','')}', autostart={autostart}")
        self._ensure_connected()
        result = self._call(self._device.linkgrabber.add_links, [params])
        log.info(f"Linkgrabber Result: {result}")
        return result

    def check_package_status(self, package_name, wait_seconds=2):
        """Check if a package has any offline links. Einmaliger Versuch, kein Lock."""
        self._ensure_connected()
        lg = self._device.linkgrabber
        
        time.sleep(wait_seconds)
        
        # Linkgrabber durchsuchen (ohne _call, um Lock-Konflikte zu vermeiden)
        try:
            pkgs = lg.query_packages()
            found = self._find_package_in_list(pkgs, package_name)
            if found:
                return found
        except Exception:
            pass
        
        # Downloads durchsuchen
        for endpoint_name in ['downloads_v2', 'downloadcontroller']:
            try:
                ep = getattr(self._device, endpoint_name, None)
                if ep and hasattr(ep, 'query_packages'):
                    pkgs = ep.query_packages()
                    found = self._find_package_in_list(pkgs, package_name)
                    if found:
                        return found
            except Exception:
                pass
        
        return {"found": False, "online": 0, "offline": 0, "total": 0, "uuid": None}

    def _find_package_in_list(self, pkgs, package_name):
        """Suchenach einem Paket in einer Liste (exakt, prefix, case-insensitiv)."""
        if not pkgs:
            return None
        
        # Exakte Übereinstimmung
        for p in pkgs:
            if p.get("name") == package_name:
                return self._extract_package_status(p)
        
        # Prefix (z.B. " (2)" Suffix von MyJDownloader)
        for p in pkgs:
            name = p.get("name", "")
            if name.startswith(package_name):
                log.info(f"Paket '{package_name}' gefunden als '{name}'")
                return self._extract_package_status(p)
        
        # Case-insensitiv
        lower_name = package_name.lower()
        for p in pkgs:
            name = p.get("name", "")
            if lower_name in name.lower():
                log.info(f"Paket '{package_name}' gefunden als '{name}' (case-insensitiv)")
                return self._extract_package_status(p)
        
        return None

    def _extract_package_status(self, p):
        """Extrahiere Status aus einem Paket-Dict."""
        name = p.get("name", "?")
        online = p.get("onlineCount", 0)
        offline = p.get("offlineCount", 0)
        unknown = p.get("unknownCount", 0)
        temp_unk = p.get("tempUnknownCount", 0)
        total = p.get("childCount", 1)
        uuid = p.get("uuid")
        
        log.info(f"Paket-Status '{name}': online={online}, offline={offline}, unknown={unknown}, temp_unk={temp_unk}, total={total}")
        
        return {
            "found": True,
            "online": online,
            "offline": offline,
            "unknown": unknown,
            "temp_unk": temp_unk,
            "total": total,
            "uuid": uuid
        }

    def delete_package(self, package_uuid):
        """Delete a package from the linkgrabber by UUID."""
        if not package_uuid:
            return False
        self._ensure_connected()
        lg = self._device.linkgrabber
        try:
            self._call(lg.remove_packages, [package_uuid])
            log.info(f"Paket gelöscht (UUID: {package_uuid})")
            return True
        except Exception as e:
            log.error(f"Fehler beim Löschen des Pakets: {e}")
            return False

    def add_dlc(self, dlc_content, autostart=False):
        """DLC-Container hinzufuegen (Abkuerzung fuer add_container)."""
        return self.add_container("dlc", dlc_content, autostart=autostart)

    def add_container(self, container_type, dlc_content, autostart=False):
        self._ensure_connected()
        lg = self._device.linkgrabber

        # Bestand vor dem Upload merken (UUID -> Linkanzahl): nur Pakete, die dieser
        # Container neu anlegt oder erweitert, dürfen verschoben/gestartet werden.
        before = {p.get("uuid"): p.get("childCount", 0)
                  for p in (self._call(lg.query_packages) or [])}

        content = _container_data_url(dlc_content, container_type)
        log.info(f"Sende {container_type.upper()} ({len(content)} Bytes Data-URL) "
                 f"an '{self.device_name}'")
        result = self._call(lg.add_container, container_type, content)
        log.info(f"{container_type.upper()} Job-ID: "
                 f"{result.get('id') if isinstance(result, dict) else None}")

        for attempt in range(10 if autostart else 1):
            time.sleep(3)
            try:
                package_info = self.finish_dlc(before, autostart)
            except Exception as e:
                # Container ist angenommen – Nachbereitung kann später nachgeholt werden.
                raise DlcAcceptedError(str(e), before, autostart) from e
            if package_info:
                total_links = sum(p["link_count"] for p in package_info)
                log.info(f"Neue Pakete nach {(attempt+1)*3}s: {len(package_info)} Paket(e), {total_links} Link(s)")
                return result, package_info
            log.info(f"Warte auf Pakete... ({attempt+1}/10)")

        log.warning("Keine neuen Pakete nach DLC-Zugabe gefunden")
        return result, []

    def finish_dlc(self, before, autostart):
        """Ermittelt die durch den Container neuen Pakete und startet sie ggf.

        `before` ist der Linkgrabber-Bestand vor dem Upload. Ohne erneuten Upload,
        daher auch später als Nachbereitung aufrufbar. Gibt die Paketliste zurück;
        leer, solange der Crawl noch nichts angelegt hat.
        """
        self._ensure_connected()
        lg = self._device.linkgrabber

        pkgs = self._call(lg.query_packages) or []
        # Unbekannte UUID (-1) = neues Paket; bekannte nur, wenn Links dazugekommen sind
        new_pkgs = [p for p in pkgs if p.get("childCount", 0) > before.get(p.get("uuid"), -1)]
        if not new_pkgs:
            return []

        for p in new_pkgs:
            log.info(f"  - {p.get('name', '?')}: {p.get('childCount', 0)} Link(s)")

        if autostart:
            try:
                self._call(lg.move_to_downloadlist, [], [p["uuid"] for p in new_pkgs])
                log.info("Neue Paket(e) in Download-Liste verschoben")
            except Exception as e:
                log.error(f"move_to_downloadlist fehlgeschlagen: {e}")
            try:
                self._call(self._device.downloadcontroller.start_downloads)
                log.info("Downloads gestartet (autostart)")
            except Exception as e:
                log.error(f"start_downloads fehlgeschlagen: {e}")

        return [{"name": p.get("name", "?"), "link_count": p.get("childCount", 0)}
                for p in new_pkgs]

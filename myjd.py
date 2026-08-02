import myjdapi
import logging
import time
import requests
import threading

log = logging.getLogger("cnl")

# Globaler Request-Timeout (connect=5s, read=30s)
requests.adapters.DEFAULT_RETRIES = 3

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
            try:
                result = func(*args, **kwargs)
                self._last_call = time.time()
                return result
            except Exception as e:
                err_str = str(e).lower()
                log.info(f"API-Fehler, versuche Neuverbindung: {e}")
                for attempt in range(3):
                    try:
                        self._api.connect(self.email, self.password)
                        self._device = None
                        self.list_devices()
                        return func(*args, **kwargs)
                    except Exception as e2:
                        log.warning(f"Neuverbindung {attempt+1}/3 fehlgeschlagen: {e2}")
                        time.sleep(2)
                log.error(f"MyJDownloader-Verbindung verloren – wechsle auf rotes Icon")
                try:
                    from main import set_tray_icon_red
                    set_tray_icon_red()
                except Exception:
                    pass
                raise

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

    def remove_offline_packages(self, package_name=None):
        self._ensure_connected()
        lg = self._device.linkgrabber
        pkgs = self._call(lg.query_packages)
        if not pkgs:
            log.debug("remove_offline: keine Pakete im Linkgrabber")
            return []
        removed = []
        log.debug(f"remove_offline: {len(pkgs)} Pakete gefunden")
        for p in pkgs:
            name = p.get("name", "?")
            online = p.get("onlineCount", 0)
            offline = p.get("offlineCount", 0)
            unknown = p.get("unknownCount", 0)
            temp_unk = p.get("tempUnknownCount", 0)
            total = p.get("childCount", 1)
            log.debug(f"  Paket '{name}': online={online} offline={offline} unknown={unknown} temp_unk={temp_unk} total={total}")
            if temp_unk == 0 and offline > 0 and online + offline + unknown == total:
                log.info(f"Offline erkannt: {offline}/{total} offline – Paket '{name}'")
                removed.append({"name": name, "offline": offline, "total": total, "uuid": p.get("uuid")})
        return removed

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
        self._ensure_connected()
        import base64
        import time
        lg = self._device.linkgrabber

        # DLC-Content als Bytes verarbeiten
        if isinstance(dlc_content, str):
            dlc_bytes = dlc_content.encode("utf-8")
        else:
            dlc_bytes = dlc_content
        
        content_b64 = base64.b64encode(dlc_bytes).decode()
        log.info(f"Sende DLC ({len(dlc_bytes)} Bytes) an '{self.device_name}'")
        result = self._call(lg.add_container, "dlc", content_b64)
        log.info(f"DLC Job-ID: {result.get('id')}")

        pkgs = None
        for attempt in range(10 if autostart else 1):
            time.sleep(3)
            pkgs = self._call(lg.query_packages)
            if pkgs:
                total_links = sum(p.get("childCount", 0) for p in pkgs)
                log.info(f"Paket(e) gefunden nach {(attempt+1)*3}s: {len(pkgs)} Paket(e), {total_links} Link(s)")
                for p in pkgs:
                    log.info(f"  - {p.get('name', '?')}: {p.get('childCount', 0)} Link(s)")
                break
            log.info(f"Warte auf Pakete... ({attempt+1}/10)")

        package_info = []
        if pkgs:
            for p in pkgs:
                package_info.append({
                    "name": p.get("name", "?"),
                    "link_count": p.get("childCount", 0),
                })
            if autostart:
                try:
                    puids = [p["uuid"] for p in pkgs]
                    self._call(lg.move_to_downloadlist, [], puids)
                    log.info("Paket(e) in Download-Liste verschoben")
                except Exception as e:
                    log.error(f"move_to_downloadlist fehlgeschlagen: {e}")
                try:
                    self._call(self._device.downloadcontroller.start_downloads)
                    log.info("Downloads gestartet (autostart)")
                except Exception as e:
                    log.error(f"start_downloads fehlgeschlagen: {e}")
        else:
            log.warning("Keine Pakete nach DLC-Zugabe gefunden")

        return result, package_info

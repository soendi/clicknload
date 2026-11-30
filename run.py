import sys
import os
import json
import logging
import shutil
import subprocess

log = logging.getLogger("bridge")

try:
    exe_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
    desktop = os.path.join(exe_dir, "cnlb_fehler.txt")
    efh = logging.FileHandler(desktop, encoding="utf-8", mode="w")
    efh.setLevel(logging.ERROR)
    efh.setFormatter(logging.Formatter("%(asctime)s\n%(message)s", datefmt="%H:%M:%S"))
    log.addHandler(efh)
except Exception:
    pass

APP_NAME = "ClickNLoad Bridge"
APP_KEY = "ClickNLoadBridge"
PUBLISHER = "Lukas Sonderegger"
# Installation pro Benutzer (ohne Adminrechte) - passend zu PrivilegesRequired=lowest
# im Installer. Der alte Pfad in Program Files bleibt als Fallback bekannt, damit
# bestehende Installationen weiter gefunden und deinstalliert werden.
INSTALL_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", "ClickNLoad Bridge"
)
LEGACY_INSTALL_DIR = r"C:\Program Files\ClickNLoad Bridge"
INSTALL_DIRS = (INSTALL_DIR, LEGACY_INSTALL_DIR)
UNINSTALL_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\ClickNLoadBridge"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE = APP_KEY
# Container-Zuordnung pro Benutzer (HKCU\Software\Classes), ohne Adminrechte
CONTAINER_TYPES = {".dlc": "dlc", ".ccf": "ccf", ".rsdf": "rsdf"}


def _container_progid(container_type):
    return f"ClickNLoadBridge.{container_type}"


def find_installed_exe():
    for directory in INSTALL_DIRS:
        exe = os.path.join(directory, "ClickNLoadBridge.exe")
        if os.path.exists(exe):
            return exe
    return None

if getattr(sys, 'frozen', False):
    EXE_PATH = sys.executable
    EXE_DIR = os.path.dirname(EXE_PATH)
else:
    EXE_PATH = os.path.abspath(__file__)
    EXE_DIR = os.path.dirname(EXE_PATH)

CONFIG_DIR = os.path.join(os.environ.get("APPDATA", EXE_DIR), "ClickNLoad Bridge")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
STARTUP_DIR = os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs")
STARTUP_LNK = os.path.join(STARTUP_DIR, "ClickNLoad Bridge.lnk")
REGISTRY_KEY = r"Software\ClickNLoadBridge"


def registry_read(name, default=""):
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY_KEY, 0, winreg.KEY_READ)
        try:
            val, _ = winreg.QueryValueEx(key, name)
            return val
        except FileNotFoundError:
            return default
        finally:
            winreg.CloseKey(key)
    except OSError:
        return default


def registry_delete_all():
    try:
        import winreg
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REGISTRY_KEY)
    except OSError:
        pass


def ensure_config_dir():
    os.makedirs(CONFIG_DIR, exist_ok=True)


def config_exists():
    email = registry_read("myjd_email")
    pw = registry_read("myjd_password")
    device = registry_read("myjd_device_name")
    return bool(email and pw and device)


def load_config():
    email = registry_read("myjd_email")
    pw = registry_read("myjd_password")
    device = registry_read("myjd_device_name")
    port = registry_read("cnl_port", "9666")
    return {
        "myjd_email": email,
        "myjd_password": pw,
        "myjd_device_name": device,
        "cnl_port": int(port) if port.isdigit() else 9666,
        "listen_host": "127.0.0.1",
        "autostart_downloads": registry_read("autostart_downloads", "1") == "1",
        "show_toast": registry_read("show_toast", "1") == "1",
        "show_console": registry_read("show_console", "0") == "1",
        "toast_duration": int(registry_read("toast_duration", "10")),
    }


def is_installed():
    return find_installed_exe() is not None


def handle_uninstall(from_gui=False):
    if from_gui:
        import tkinter as tk
        from tkinter import messagebox
        from tkinter.simpledialog import Dialog

        result = messagebox.askyesno(
            "Deinstallieren",
            "Soll Click'n'Load Bridge wirklich vollständig entfernt werden?\n\n"
            "1. Laufende Bridge beenden\n"
            "2. Autostart-Aufgabe entfernen\n"
            "3. Startmenü-Verknüpfung löschen\n"
            "4. Programmdateien löschen\n"
            "5. Konfiguration löschen\n"
            "6. .dlc-Dateizuordnung entfernen\n"
            "7. Registry-Eintrag entfernen"
        )
        if not result:
            return

    log.info("Deinstalliere ...")

    # 1. Autostart entfernen (Registry-Wert und Task aus alten Versionen)
    subprocess.run(["schtasks", "/delete", "/tn", APP_NAME, "/f"], capture_output=True, timeout=10)
    run_value_delete()
    startup_dir = os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs", "Startup")
    for name in ("ClickNLoad Bridge.lnk", "Click'n'Load Bridge.lnk"):
        path = os.path.join(startup_dir, name)
        if os.path.exists(path):
            os.remove(path)
    log.info("Autostart entfernt")

    # 1b. Startmenü-Verknüpfung entfernen
    try:
        if os.path.exists(STARTUP_LNK):
            os.remove(STARTUP_LNK)
            log.info("Startmenü-Verknüpfung entfernt")
    except Exception:
        pass

    # 1c. .dlc-Dateizuordnung entfernen (HKCU, pro Benutzer)
    remove_dlc_association()

    # 2. Registry-Eintrag entfernen (HKCU = pro Benutzer, HKLM = alte Installationen)
    for root in ("HKCU", "HKLM"):
        subprocess.run(["reg", "delete", f"{root}\\{UNINSTALL_KEY}", "/f"],
                       capture_output=True, timeout=10)
    log.info("Registry-Eintrag entfernt")

    # 3. Config-Ordner löschen
    appdata = os.environ.get("APPDATA", EXE_DIR)
    shutil.rmtree(os.path.join(appdata, "ClickNLoad Bridge"), ignore_errors=True)
    log.info("Konfiguration gelöscht")

    # 3b. Registry-Einträge löschen
    registry_delete_all()
    log.info("Registry-Einträge gelöscht")

    # 4. Installationsordner per PowerShell im Hintergrund löschen
    #    (muss ausgelagert werden, da wir die eigene EXE nicht selbst löschen können)
    ps_remove = "; ".join(
        f"Remove-Item -LiteralPath '{directory}' -Recurse -Force -ErrorAction SilentlyContinue"
        for directory in INSTALL_DIRS
    )
    ps_code = (
        f"Start-Sleep 2; "
        f"taskkill /f /im ClickNLoadBridge.exe 2>$null; "
        f"Start-Sleep 1; "
        f"{ps_remove}"
    )
    subprocess.Popen([
        "powershell", "-NoProfile", "-WindowStyle", "Hidden",
        "-Command", ps_code
    ])
    log.info("Deinstallation im Hintergrund gestartet")

    if from_gui:
        messagebox.showinfo("Deinstallation", "Click'n'Load Bridge wird entfernt.\nDas Fenster schließt sich.")
    log.info("Deinstallation abgeschlossen")
    sys.exit(0)


def install():
    log.info(f"Installiere nach {INSTALL_DIR} ...")
    os.makedirs(INSTALL_DIR, exist_ok=True)
    dest_exe = os.path.join(INSTALL_DIR, "ClickNLoadBridge.exe")
    try:
        shutil.copy2(EXE_PATH, dest_exe)
    except PermissionError:
        log.error("Keine Admin-Rechte, versuche Elevation...")
        try:
            import ctypes
            ctypes.windll.shell32.ShellExecuteW(
                None, "runas",
                "powershell", f"-NoProfile -Command Copy-Item '{EXE_PATH}' '{dest_exe}' -Force",
                None, 0
            )
            log.info("Elevierter Kopiervorgang gestartet")
        except Exception as e:
            log.error(f"Elevation fehlgeschlagen: {e}")
            return False

    try:
        import winreg, json
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
        # Aktuelle Version aus version.json lesen
        try:
            with open(os.path.join(EXE_DIR, "version.json"), "r") as vf:
                app_version = json.load(vf).get("version", "1.0.0")
        except Exception:
            app_version = "1.0.0"
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, app_version)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, PUBLISHER)
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, INSTALL_DIR)
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, dest_exe)
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, f'"{dest_exe}" /uninstall')
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
        winreg.CloseKey(key)
        log.info("Deinstallations-Eintrag erstellt")
    except Exception as e:
        log.warning(f"Registry-Eintrag fehlgeschlagen: {e}")

    return True


def run_value_write(cmd):
    import winreg
    key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE)
    try:
        winreg.SetValueEx(key, AUTOSTART_VALUE, 0, winreg.REG_SZ, cmd)
    finally:
        winreg.CloseKey(key)


def run_value_delete():
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE)
        try:
            winreg.DeleteValue(key, AUTOSTART_VALUE)
        finally:
            winreg.CloseKey(key)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def run_value_exists():
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ)
        try:
            winreg.QueryValueEx(key, AUTOSTART_VALUE)
            return True
        except FileNotFoundError:
            return False
        finally:
            winreg.CloseKey(key)
    except OSError:
        return False


def remove_autostart_task():
    """Entfernt den Autostart-Task aus Versionen bis 2.2.2.3."""
    script = f"Unregister-ScheduledTask -TaskName '{APP_NAME}' -Confirm:$false -ErrorAction SilentlyContinue"
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", script],
                       capture_output=True, timeout=10)
        return True
    except Exception as e:
        log.warning(f"Alten Autostart-Task entfernen fehlgeschlagen: {e}")
        return False


def setup_autostart():
    """Autostart ueber die Registry (HKCU Run) - ohne Aufgabenplanung, ohne Adminrechte."""
    target = find_installed_exe() or EXE_PATH
    try:
        run_value_write(f'"{target}" /start')
        log.info("Autostart via Registry aktiviert")
        ok = True
    except Exception as e:
        log.warning(f"Autostart-Registry fehlgeschlagen: {e}")
        ok = False
    remove_autostart_task()
    return ok


def remove_autostart():
    run_value_delete()
    remove_autostart_task()
    log.info("Autostart entfernt (Registry-Wert und alter Task)")
    return True


def is_autostart_enabled():
    if run_value_exists():
        return True
    # Fallback fuer Installationen bis 2.2.2.3 (Aufgabenplanung)
    script = f"Get-ScheduledTask -TaskName '{APP_NAME}' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty State"
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                                capture_output=True, timeout=10, text=True)
        return result.stdout.strip() in ("Ready", "Running", "Queued")
    except Exception:
        return False


def remove_dlc_association():
    """Container-Zuordnungen (.dlc/.ccf/.rsdf, HKCU) entfernen - ohne Adminrechte."""
    import winreg
    cleared = []
    for ext, container_type in CONTAINER_TYPES.items():
        progid = _container_progid(container_type)
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"Software\\Classes\\{ext}", 0,
                                 winreg.KEY_READ | winreg.KEY_SET_VALUE)
            try:
                try:
                    value, _ = winreg.QueryValueEx(key, "")
                except FileNotFoundError:
                    value = None
                # Nur unsere eigene Zuordnung freigeben, fremde Eintraege bleiben stehen.
                if value == progid:
                    winreg.DeleteValue(key, "")
                    cleared.append(ext)
            finally:
                winreg.CloseKey(key)
        except OSError:
            pass

        subprocess.run(["reg", "delete", f"HKCU\\Software\\Classes\\{progid}", "/f"],
                       capture_output=True, timeout=10)
    try:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
    except Exception:
        pass
    log.info("Container-Zuordnung entfernt: %s" % (", ".join(cleared) if cleared else "keine gesetzt"))
    return True


DLC_HTTP_TIMEOUT = 5


def _bridge_port():
    port = str(registry_read("cnl_port", "9666"))
    return int(port) if port.isdigit() else 9666


def _bridge_is_running():
    """Prueft, ob die Bridge selbst auf dem Port antwortet (nicht JDownloader)."""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{_bridge_port()}/health",
                                    timeout=DLC_HTTP_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
        return isinstance(data, dict) and data.get("status") == "ok"
    except Exception:
        return False


def _send_dlc_to_bridge(dlc_content, container_type="dlc"):
    """Uebergibt den Container an die laufende Bridge (gleicher Weg wie der Watcher)."""
    import base64
    import urllib.parse
    import urllib.request
    # Base64 im Body: funktioniert auch fuer binaere Container (CCF/RSDF).
    body = "b64=" + urllib.parse.quote(base64.b64encode(dlc_content).decode())
    request = urllib.request.Request(
        f"http://127.0.0.1:{_bridge_port()}/dlc?type={container_type}",
        data=body.encode("utf-8"), method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    # Grosszuegig: bei aktivem Autostart wartet die Bridge auf die neuen Pakete.
    with urllib.request.urlopen(request, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore") or "{}")


def _send_dlc_direct(dlc_content, cfg, container_type="dlc"):
    """Sendet die Datei ohne laufende Bridge direkt an MyJDownloader."""
    from myjd import MyJDownloader, DlcAcceptedError
    client = MyJDownloader(cfg["myjd_email"], cfg["myjd_password"], cfg["myjd_device_name"])
    client.connect()
    client.list_devices()
    try:
        _, packages = client.add_container(container_type, dlc_content,
                                           autostart=cfg.get("autostart_downloads", True))
        return packages, None
    except DlcAcceptedError as e:
        log.warning(f"Container angenommen, Nachbereitung fehlgeschlagen: {e}")
        return [], ("Container wurde von JDownloader angenommen, die Paketabfrage schlug "
                    "aber fehl. Bitte im Linkgrabber pruefen.")


def _delete_processed_download(path):
    """Loescht die .dlc nach erfolgreicher Uebergabe, wenn sie im Downloads-Ordner
    liegt - wie der Downloads-Watcher, damit sie nicht doppelt gesendet wird."""
    downloads_dirs = {
        os.path.abspath(os.path.join(os.path.expanduser("~"), "Downloads")).lower()
    }
    try:
        # Gleicher Ordner wie der Watcher (Windows-Known-Folder, z. B. OneDrive).
        from main import get_downloads_folder
        downloads_dirs.add(os.path.abspath(get_downloads_folder()).lower())
    except Exception as e:
        log.debug(f"Downloads-Ordner nicht ermittelbar: {e}")
    try:
        if os.path.dirname(os.path.abspath(path)).lower() not in downloads_dirs:
            return
        os.remove(path)
        log.info(f".dlc nach Uebergabe geloescht: {path}")
    except OSError as e:
        log.warning(f".dlc konnte nicht geloescht werden: {e}")


def _dlc_message(title, text):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception:
        log.error(f"{title}: {text}")


def _show_dlc_toast(packages, warning=None):
    """Zeigt das Ergebnis als Toast - auch ohne laufende GUI (Doppelklick-Start)."""
    if registry_read("show_toast", "1") != "1":
        return
    try:
        import tkinter as tk
        from gui import ToastManager
    except Exception as e:
        log.debug(f"Toast nicht verfuegbar: {e}")
        return

    if packages:
        name = packages[0].get("name", "Container-Paket")
        if len(packages) > 1:
            name = f"{name} (+{len(packages) - 1} weitere)"
        line1 = name[:65]
        line2 = f"{sum(p.get('link_count', 0) for p in packages)} Link(s) wurden uebermittelt"
        line3 = ("Die Downloads starten automatisch."
                 if registry_read("autostart_downloads", "1") == "1"
                 else "Die Downloads wurden dem Linkgrabber hinzugefuegt.")
    else:
        line1 = "Container an MyJDownloader uebergeben"
        line2 = warning or "Bitte im Linkgrabber pruefen"
        line3 = ""

    try:
        duration = int(registry_read("toast_duration", "10"))
    except (TypeError, ValueError):
        duration = 10

    try:
        root = tk.Tk()
        root.withdraw()
    except Exception as e:
        log.debug(f"Toast-Fenster nicht moeglich: {e}")
        return
    try:
        ToastManager.show_toast(root, "ClickNLoad Bridge", line1, line2, line3,
                                duration=duration, accent_color="#E6B002",
                                bg_color="#193D43", fg_color="#DDF1F6")
        root.after(int(duration * 1000) + 800, root.destroy)
        root.mainloop()
    except Exception as e:
        log.debug(f"Toast-Fehler: {e}")
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def handle_container_file(path):
    """Verarbeitet eine per Doppelklick geoeffnete Container-Datei.

    Unterstuetzt .dlc, .ccf und .rsdf. Laeuft die Bridge bereits, wird die Datei
    an deren /dlc-Endpunkt uebergeben (gleicher Weg wie der Downloads-Watcher,
    inklusive Toast). Sonst wird sie direkt an MyJDownloader geschickt.
    """
    path = (path or "").strip().strip('"')
    if not path:
        _dlc_message("ClickNLoad Bridge", "Es wurde keine Container-Datei uebergeben.")
        return

    container_type = CONTAINER_TYPES.get(os.path.splitext(path)[1].lower())
    if not container_type:
        _dlc_message("ClickNLoad Bridge",
                     f"Nicht unterstuetzter Container-Typ:\n\n{path}\n\n"
                     "Unterstuetzt werden .dlc, .ccf und .rsdf.")
        return

    if not os.path.isfile(path):
        _dlc_message("ClickNLoad Bridge",
                     f"Die Datei wurde nicht gefunden:\n\n{path}\n\n"
                     "Moeglicherweise hat der Downloads-Watcher sie bereits verarbeitet.")
        return

    try:
        with open(path, "rb") as fh:
            dlc_content = fh.read()
    except OSError as e:
        _dlc_message("ClickNLoad Bridge", f"Die Datei konnte nicht gelesen werden:\n\n{e}")
        return

    log.info(f"{container_type.upper()} per Doppelklick: {path} ({len(dlc_content)} Bytes)")

    if _bridge_is_running():
        try:
            _send_dlc_to_bridge(dlc_content, container_type)
        except Exception as e:
            # Kein zweiter Sendeversuch: der Container kann trotz Fehlermeldung
            # schon angenommen sein, ein erneuter Upload erzeugt Duplikate.
            log.warning(f"Uebergabe an laufende Bridge fehlgeschlagen: {e}")
            _dlc_message("ClickNLoad Bridge",
                         "Die .dlc konnte nicht an die laufende Bridge uebergeben werden:\n\n"
                         f"{e}\n\nBitte im Linkgrabber pruefen, bevor du es erneut versuchst.")
            return
        _delete_processed_download(path)
        return

    cfg = load_config()
    if not (cfg["myjd_email"] and cfg["myjd_password"] and cfg["myjd_device_name"]):
        _dlc_message("ClickNLoad Bridge",
                     "ClickNLoad Bridge ist noch nicht eingerichtet.\n\n"
                     "Bitte starte das Programm und trage E-Mail, Passwort und Geraet ein.")
        return

    try:
        packages, warning = _send_dlc_direct(dlc_content, cfg, container_type)
    except Exception as e:
        _dlc_message("Uebertragung fehlgeschlagen",
                     f"Die .dlc konnte nicht an MyJDownloader uebergeben werden:\n\n{e}")
        return

    _delete_processed_download(path)
    _show_dlc_toast(packages, warning)


def setup_startup_shortcut():
    target = find_installed_exe() or EXE_PATH
    script = (
        f"$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{STARTUP_LNK}'); "
        f"$s.TargetPath = '{target}'; "
        f"$s.Arguments = '/start'; "
        f"$s.WorkingDirectory = '{os.path.dirname(target)}'; "
        f"$s.Description = 'ClickNLoad Bridge'; "
        f"$s.Save()"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", script],
                       capture_output=True, timeout=15, check=True)
        log.info(f"Startmenü-Verknüpfung angelegt: {STARTUP_LNK}")
        return True
    except Exception as e:
        log.warning(f"Startmenü-Verknüpfung fehlgeschlagen: {e}")
        return False


def show_setup_wizard(prefill=None):
    if not prefill:
        prefill = {
            "myjd_email": registry_read("myjd_email"),
            "myjd_password": registry_read("myjd_password"),
            "myjd_device_name": registry_read("myjd_device_name", "JDownloader@SYNOLOGY"),
            "cnl_port": int(registry_read("cnl_port", "9666")),
        }

    import tkinter as tk
    from tkinter import ttk, messagebox

    root = tk.Tk()
    root.title(f"{APP_NAME} - Einrichtung")
    root.resizable(False, False)
    root.minsize(620, 0)
    frame = ttk.Frame(root, padding=24)
    frame.grid()
    frame.grid_columnconfigure(1, weight=1)

    ttk.Label(frame, text=APP_NAME, font=("Segoe UI", 16, "bold")).grid(
        row=0, column=0, columnspan=6, pady=(0, 20)
    )

    field_defaults = {
        "MyJDownloader Email": "",
        "Passwort": "",
        "Gerätename": "JDownloader@SYNOLOGY",
        "Port": "9666",
    }

    if prefill:
        field_defaults["MyJDownloader Email"] = prefill.get("myjd_email", "")
        field_defaults["Passwort"] = prefill.get("myjd_password", "")
        field_defaults["Gerätename"] = prefill.get("myjd_device_name", field_defaults["Gerätename"])
        field_defaults["Port"] = str(prefill.get("cnl_port", 9666))

    entries = {}
    for idx, label in enumerate(["MyJDownloader Email", "Passwort", "Gerätename", "Port"]):
        row = idx + 1
        ttk.Label(frame, text=label, font=("Segoe UI", 10)).grid(
            row=row, column=0, sticky="w", pady=6
        )
        if label == "Gerätename":
            entry = ttk.Combobox(frame, font=("Segoe UI", 10), values=[field_defaults[label]])
            entry.configure(state="normal")
            def on_cb_select(*_):
                status_var.set("")
                if entry.get():
                    device_val = entry.get()
                    if device_val not in entry.cget("values"):
                        entry.configure(values=list(entry.cget("values")) + [device_val])
            entry.bind("<<ComboboxSelected>>", on_cb_select)
            entry.bind("<KeyRelease>", on_cb_select)
        else:
            entry = ttk.Entry(frame, font=("Segoe UI", 10))
        entry.grid(row=row, column=1, columnspan=5, sticky="ew", padx=(12, 8), pady=6)
        entry.insert(0, field_defaults[label])
        if label == "Passwort":
            entry.config(show="*")
        entries[label] = entry

    install_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(
        frame, text=f"Installieren nach {INSTALL_DIR}",
        variable=install_var
    ).grid(row=5, column=0, columnspan=6, sticky="w", pady=(8, 0))

    autostart_var = tk.BooleanVar(value=not prefill or prefill.get("autostart_enabled", True))
    autostart_cb = ttk.Checkbutton(
        frame, text="Autostart (startet bei Windows-Login mit)",
        variable=autostart_var
    )
    autostart_cb.grid(row=6, column=0, sticky="w", pady=2, padx=(20, 0))

    startup_lnk_var = tk.BooleanVar(value=not prefill or prefill.get("startup_shortcut", True))
    startup_lnk_cb = ttk.Checkbutton(
        frame, text="Verkn\u00fcpfung im Startmen\u00fc anlegen",
        variable=startup_lnk_var
    )
    startup_lnk_cb.grid(row=7, column=0, columnspan=6, sticky="w", pady=2, padx=(20, 0))

    autostart_dl_var = tk.BooleanVar(value=prefill.get("autostart_downloads", True) if prefill else True)
    ttk.Checkbutton(
        frame, text="Downloads direkt starten (nach Linkgrabber)",
        variable=autostart_dl_var
    ).grid(row=8, column=0, columnspan=6, sticky="w", pady=2)

    toast_var = tk.BooleanVar(value=prefill.get("show_toast", True) if prefill else True)
    toast_frame = ttk.Frame(frame)
    toast_frame.grid(row=9, column=0, columnspan=6, sticky="w", pady=2)
    ttk.Checkbutton(
        toast_frame, text="Toast anzeigen bei erfolgreicher \u00dcbertragung",
        variable=toast_var
    ).pack(side="left")

    dur_default = prefill.get("toast_duration", 10) if prefill else 10
    dur_var = tk.StringVar(value=str(dur_default).zfill(2))
    dur_entry = ttk.Entry(toast_frame, textvariable=dur_var, width=3,
                          validate="key",
                          validatecommand=(root.register(lambda P: len(P) <= 2 and P.isdigit() or P == ""), "%P"))
    dur_entry.pack(side="left", padx=(6, 2))
    ttk.Label(toast_frame, text="Sekunden", font=("Segoe UI", 10)).pack(side="left")

    color_rows = []

    def make_color_row(row_idx, label_key, default_hex):
        var = tk.StringVar(value=prefill.get(label_key, default_hex) if prefill else default_hex)
        hex_var = tk.StringVar(value=var.get().lstrip("#").upper())
        color_rows.append((var, hex_var, label_key))

        row_frame = tk.Frame(frame)
        row_frame.grid(row=10 + row_idx, column=0, columnspan=6, sticky="w", pady=1, padx=(20, 0))

        tk.Label(row_frame, text=label_key + ":", font=("Segoe UI", 10),
                 anchor="w", width=12).pack(side="left")

        rb_frame = ttk.Frame(row_frame)
        rb_frame.pack(side="left")

        defaults = {
            "Schrift": "#DDF1F6", "Hintergrund": "#193D43", "Akzent": "#E6B002"
        }
        jd2 = defaults.get(label_key, "#DDF1F6")
        for rlabel, code in [
            ("JD2", jd2), ("Rot", "#FF0000"), ("Gr\u00fcn", "#00FF00"),
            ("Gelb", "#FFFF00"), ("Blau", "#0000FF"), ("Schwarz", "#000000"),
            ("Weiss", "#FFFFFF"),
        ]:
            tk.Radiobutton(rb_frame, text=rlabel, variable=var, value=code,
                           indicatoron=1, selectcolor="white",
                           command=lambda c=code, hv=hex_var: hv.set(c.lstrip("#").upper())
                           ).pack(side="left", padx=(0, 2))

        ttk.Label(rb_frame, text="HEX:").pack(side="left", padx=(4, 2))

        vcmd = root.register(lambda P: len(P) <= 6 and all(c in "0123456789abcdefABCDEF" for c in P))
        entry = ttk.Entry(rb_frame, textvariable=hex_var, width=8,
                          validate="key", validatecommand=(vcmd, "%P"))
        entry.pack(side="left", padx=(0, 4))

        def pick(parent=root, v=var, hv=hex_var):
            try:
                from tkinter import colorchooser
                c = colorchooser.askcolor(title=label_key, parent=parent, initialcolor=v.get())
                if c and c[1]:
                    v.set(c[1])
                    hv.set(c[1].lstrip("#").upper())
            except Exception:
                pass

        ttk.Button(rb_frame, text="\ud83c\udfa8", command=pick, width=3).pack(side="left")

        def trace_apply(*_, v=var, hv=hex_var):
            h = hv.get().strip().upper()
            if len(h) == 6 and all(c in "0123456789ABCDEF" for c in h):
                v.set(f"#{h}")

        def trace_color(*_, v=var, hv=hex_var):
            hv.set(v.get().lstrip("#").upper())

        hex_var.trace_add("write", trace_apply)
        var.trace_add("write", trace_color)

        return var, hex_var, entry

    text_var, text_hex, _ = make_color_row(0, "Schrift", "#DDF1F6")
    bg_var, bg_hex, _ = make_color_row(1, "Hintergrund", "#193D43")
    accent_var, accent_hex, accent_entry = make_color_row(2, "Akzent", "#E6B002")

    def on_toggle_toast(*_):
        state = "normal" if toast_var.get() else "disabled"
        for _, _, key in color_rows:
            for child in frame.winfo_children():
                try:
                    child.configure(state=state) if hasattr(child, "configure") else None
                except Exception:
                    pass

    toast_var.trace_add("write", on_toggle_toast)
    on_toggle_toast()

    # graue Trennlinie
    sep = ttk.Separator(frame, orient="horizontal")
    sep.grid(row=13, column=0, columnspan=6, sticky="ew", pady=6)

    console_var = tk.BooleanVar(value=prefill.get("show_console", False) if prefill else False)
    ttk.Checkbutton(
        frame, text="Konsole f\u00fcr Debugging anzeigen",
        variable=console_var
    ).grid(row=14, column=0, columnspan=6, sticky="w", pady=2)

    status_var = tk.StringVar()
    status_label = ttk.Label(frame, textvariable=status_var, font=("Segoe UI", 9))
    status_label.grid(row=15, column=0, columnspan=6, pady=4)

    def on_toggle_install(*_):
        if install_var.get():
            autostart_var.set(True)
            autostart_cb.config(state="normal")
            startup_lnk_var.set(True)
            startup_lnk_cb.config(state="normal")
        else:
            autostart_var.set(False)
            autostart_cb.config(state="disabled")
            startup_lnk_var.set(False)
            startup_lnk_cb.config(state="disabled")
        start_btn.config(text="Installieren und starten" if install_var.get() else "Starten")

    install_var.trace_add("write", on_toggle_install)

    def on_start():
        email = entries["MyJDownloader Email"].get().strip()
        pw = entries["Passwort"].get().strip()
        device = entries["Gerätename"].get().strip()
        port_str = entries["Port"].get().strip()

        if not email or not pw or not port_str:
            messagebox.showerror("Fehler", "Bitte E-Mail, Passwort und Port ausfüllen")
            return
        try:
            port = int(port_str)
        except ValueError:
            messagebox.showerror("Fehler", "Port muss eine Zahl sein")
            return
        if port < 1 or port > 65535:
            messagebox.showerror("Fehler", "Port muss zwischen 1 und 65535 liegen")
            return

        status_var.set("Prüfe MyJDownloader-Login ...")
        root.update()
        try:
            import myjdapi
            api = myjdapi.Myjdapi()
            api.set_app_key("clicknload_bridge")
            api.connect(email, pw)
            devices = api.list_devices()
            names = [d.get("name", "?") for d in (devices or [])]
            cb = entries["Gerätename"]
            cb.configure(values=names)
            if not device and len(names) == 1:
                cb.delete(0, "end")
                cb.insert(0, names[0])
                device = names[0]
            elif not device and len(names) == 0:
                api.disconnect()
                messagebox.showerror("Fehler", "Kein Gerät in MyJDownloader gefunden.")
                status_var.set("")
                return
            elif not device:
                cb.delete(0, "end")
                cb.set("")
                status_var.set(f"Gerät auswählen: {', '.join(names)}")
                root.update()
                api.disconnect()
                return
            api.disconnect()
        except Exception as e:
            status_var.set("")
            err = str(e)
            if "EMAIL_INVALID" in err:
                messagebox.showerror("Fehler", f"MyJDownloader-Fehler:\nE-Mail Adresse nicht korrekt.\n\n{err}")
            elif "AUTH_FAILED" in err:
                messagebox.showerror("Fehler", f"MyJDownloader-Fehler:\nE-Mail Adresse oder Passwort nicht korrekt.\n\n{err}")
            else:
                messagebox.showerror("Fehler", f"MyJDownloader-Fehler:\n{err}")
            return

        config = {
            "myjd_email": email,
            "myjd_password": pw,
            "myjd_device_name": device,
            "cnl_port": port,
            "listen_host": "127.0.0.1",
            "startup_shortcut": startup_lnk_var.get(),
            "autostart_downloads": autostart_dl_var.get(),
            "show_toast": toast_var.get(),
            "show_console": console_var.get(),
            "text_color": text_var.get(),
            "bg_color": bg_var.get(),
            "toast_color": accent_var.get(),
            "toast_duration": int(dur_var.get()) if dur_var.get().isdigit() else 10
        }
        for k, v in config.items():
            registry_write(k, str(v) if not isinstance(v, bool) else ("1" if v else "0"))

        if install_var.get() and not is_admin():
            for k, v in config.items():
                registry_write(k, str(v) if not isinstance(v, bool) else ("1" if v else "0"))
            root.destroy()
            import ctypes
            # Als eigenstaendige Instanz starten, sonst erbt der elevierte Prozess die
            # PyInstaller-Umgebung des Parents und stirbt in der Bootloader-Pruefung.
            os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
            ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, "/install", None, 1)
            return

        if install_var.get():
            install()

        if autostart_var.get():
            setup_autostart()
        else:
            remove_autostart()

        if startup_lnk_var.get():
            setup_startup_shortcut()

        subprocess.run(["taskkill", "/f", "/fi", f"PID ne {os.getpid()}", "/im", "ClickNLoadBridge.exe"], capture_output=True, timeout=10)
        status_var.set("Starte Bridge ...")
        root.update()
        root.after(200, lambda: start_bridge(root))

    btn_frame = ttk.Frame(frame)
    btn_frame.grid(row=16, column=0, columnspan=6, pady=(12, 0))

    start_btn = ttk.Button(btn_frame, text="Installieren und starten" if install_var.get() else "Starten", command=on_start, width=22)
    start_btn.pack(side="left", padx=6)
    on_toggle_install()

    ttk.Button(btn_frame, text="Deinstallieren", command=lambda: handle_uninstall(from_gui=True), width=22).pack(side="left", padx=6)

    root.eval("tk::PlaceWindow %s center" % root.winfo_pathname(root.winfo_id()))
    root.mainloop()


def start_bridge(root=None):
    if root:
        root.destroy()
    installed_exe = find_installed_exe()
    if installed_exe and EXE_PATH != installed_exe:
        log.info(f"Starte installierte Version: {installed_exe}")
        subprocess.Popen([installed_exe, "/start"], cwd=os.path.dirname(installed_exe),
                         env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
        return
    log.info("Starte Bridge ...")
    os.chdir(CONFIG_DIR)
    from main import main as bridge_main
    bridge_main()


def is_admin():
    try:
        import ctypes
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False

def main():
    # Doppelklick auf eine .dlc zuerst behandeln: der taskkill unten wuerde sonst
    # die laufende Bridge beenden, bevor die Datei uebergeben ist.
    if len(sys.argv) > 1 and sys.argv[1].lower() == "/dlc":
        handle_container_file(sys.argv[2] if len(sys.argv) > 2 else "")
        return

    subprocess.run(["taskkill", "/f", "/fi", f"PID ne {os.getpid()}", "/im", "ClickNLoadBridge.exe"],
                   capture_output=True, timeout=10)

    if len(sys.argv) > 1:
        if sys.argv[1] == "/uninstall":
            handle_uninstall()
            return
        if sys.argv[1] == "/start":
            if config_exists():
                from gui import MainWindow
                from main import set_gui_window
                win = MainWindow()
                set_gui_window(win)
                win._start_bridge()
                if registry_read("start_in_systray", "0") == "1":
                    win.root.withdraw()
                    win._show_tray()
                win.run()
            else:
                log.info("Keine Config – starte GUI")
                from gui import MainWindow
                win = MainWindow()
                win.run()
            return

    if "/install" in sys.argv:
        if not is_admin():
            log.warning("Install angefordert, aber kein Admin")
            sys.exit(1)
        install()
        setup_autostart()
        from gui import MainWindow
        from main import set_gui_window
        win = MainWindow()
        set_gui_window(win)
        win._start_bridge()
        win.run()
        return

    if not is_admin():
        log.info("Keine Admin-Rechte – starte GUI ohne Elevation")

    from gui import MainWindow
    from main import set_gui_window
    win = MainWindow()
    set_gui_window(win)
    win.run()
if __name__ == "__main__":
    main()

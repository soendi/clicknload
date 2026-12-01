import tkinter as tk
from tkinter import ttk
import customtkinter as ctk
import threading
import logging
import os
import sys
import json
import time
import subprocess
import urllib.request
import urllib.error
import tempfile
import winreg
import textwrap

log = logging.getLogger("cnl")


# ==================== TOAST NOTIFICATION SYSTEM ====================
class ToastManager:
    """Manages toast notifications with progress bar and stacking behavior."""
    
    _toasts = []  # List of active toast windows
    _toast_width = 525  # 50% bigger than original 350
    _toast_height = 180  # 50% bigger than original 120
    _gap = 10  # Gap between toasts and from screen edges
    
    @classmethod
    def _get_workarea_bottom(cls):
        """Get the bottom of the work area (above taskbar)."""
        try:
            import ctypes
            work_area = ctypes.wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work_area), 0)
            return work_area.bottom
        except Exception:
            # Fallback: use screen height
            return None
    
    @classmethod
    def show_toast(cls, root, title, line1, line2, line3, duration=10, accent_color="#E6B002", bg_color="#193D43", fg_color="#DDF1F6"):
        """Show a toast notification at bottom-right of screen."""
        # Create toast window
        toast = tk.Toplevel(root)
        toast.overrideredirect(True)
        toast.attributes("-topmost", True)
        toast.attributes("-toolwindow", True)
        toast.configure(bg=bg_color)
        toast.attributes("-alpha", 0.0)  # Start invisible for fade-in
        
        screen_width = root.winfo_screenwidth()
        
        # Detect taskbar: use work area bottom if available
        work_bottom = cls._get_workarea_bottom()
        if work_bottom is not None:
            screen_height = work_bottom
        else:
            screen_height = root.winfo_screenheight()
        
        # Stack from bottom
        stack_index = len(cls._toasts)
        x = screen_width - cls._toast_width - cls._gap  # 10px from right edge
        y = screen_height - cls._gap - cls._toast_height - stack_index * (cls._toast_height + cls._gap)
        
        toast.geometry(f"{cls._toast_width}x{cls._toast_height}+{x}+{y}")
        
        # Build UI (kein update_idletasks, um Rekursion zu vermeiden)
        title_frame = tk.Frame(toast, bg=bg_color, height=32)
        title_frame.pack(fill="x", padx=14, pady=(10, 4))
        title_frame.pack_propagate(False)
        
        tk.Label(title_frame, text=title, bg=bg_color, fg=accent_color,
                 font=("Segoe UI", 12, "bold")).pack(side="left")
        
        close_btn = tk.Label(title_frame, text="✕", bg=bg_color, fg=fg_color,
                             font=("Segoe UI", 12), cursor="hand2")
        close_btn.pack(side="right")
        close_btn.bind("<Button-1>", lambda e: cls._dismiss_toast(toast))
        close_btn.bind("<Enter>", lambda e: close_btn.config(fg=accent_color))
        close_btn.bind("<Leave>", lambda e: close_btn.config(fg=fg_color))
        
        content_frame = tk.Frame(toast, bg=bg_color)
        content_frame.pack(fill="x", padx=14, pady=4)
        
        tk.Label(content_frame, text=line1, bg=bg_color, fg=fg_color,
                 font=("Segoe UI", 11), anchor="w", wraplength=500, justify="left").pack(fill="x", pady=2)
        tk.Label(content_frame, text=line2, bg=bg_color, fg=fg_color,
                 font=("Segoe UI", 11), anchor="w", wraplength=500, justify="left").pack(fill="x", pady=2)
        tk.Label(content_frame, text=line3, bg=bg_color, fg=accent_color,
                 font=("Segoe UI", 10), anchor="w", wraplength=500, justify="left").pack(fill="x", pady=(2, 8))
        
        # Progress bar at bottom
        progress_bg = tk.Frame(toast, bg="#0d1f23", height=4)
        progress_bg.pack(fill="x", side="bottom", padx=14, pady=(0, 10))
        progress_bg.pack_propagate(False)
        
        progress_fill = tk.Frame(progress_bg, bg=accent_color, height=4, width=0)
        progress_fill.pack(side="left", fill="y")
        
        # Store references for animation
        toast._progress_fill = progress_fill
        toast._progress_bg = progress_bg
        toast._duration = duration
        toast._start_time = time.time()
        toast._animating = True
        toast._fading = False
        
        cls._toasts.append(toast)
        
        # Fade in (200ms)
        cls._fade_in(toast)
        
        # Start progress animation after fade completes
        toast.after(200, lambda: cls._animate_progress(toast))
        
        # Schedule fade-out dismissal
        toast.after(int(duration * 1000) + 200, lambda: cls._fade_out(toast))
        
        return toast
    
    @classmethod
    def _fade_in(cls, toast):
        """Fade in the toast window over 200ms."""
        for i in range(1, 11):
            alpha = i / 10.0
            toast.after(int(200 * i / 10), lambda a=alpha: toast.attributes("-alpha", a))
    
    @classmethod
    def _fade_out(cls, toast):
        """Fade out the toast window over 200ms, then dismiss."""
        if toast._fading:
            return
        toast._fading = True
        toast._animating = False
        
        def _do_fade(step=10):
            if step < 0:
                cls._dismiss_toast(toast)
                return
            alpha = step / 10.0
            toast.attributes("-alpha", alpha)
            toast.after(20, lambda: _do_fade(step - 1))
        
        _do_fade(10)
    
    @classmethod
    def _animate_progress(cls, toast):
        """Animate progress bar from 0% to 100%."""
        if not toast._animating or toast._fading:
            return
        
        elapsed = time.time() - toast._start_time
        progress = min(elapsed / toast._duration, 1.0)
        
        max_width = toast._progress_bg.winfo_width()
        if max_width > 1:
            new_width = int(max_width * progress)
            toast._progress_fill.configure(width=new_width)
        
        if progress < 1.0:
            toast.after(50, lambda: cls._animate_progress(toast))
        else:
            toast._animating = False
    
    @classmethod
    def _dismiss_toast(cls, toast):
        """Dismiss a toast and re-stack remaining toasts."""
        if toast in cls._toasts:
            cls._toasts.remove(toast)
            toast.destroy()
            cls._restack_toasts()
    
    @classmethod
    def _restack_toasts(cls):
        """Re-position all toasts with smooth slide-down animation."""
        if not cls._toasts:
            return
        
        work_bottom = cls._get_workarea_bottom()
        
        # Ziel-Positionen für alle Toasts berechnen
        targets = []
        for toast in cls._toasts:
            try:
                screen_width = toast.winfo_screenwidth()
                if work_bottom is not None:
                    screen_height = work_bottom
                else:
                    screen_height = toast.winfo_screenheight()
                tx = screen_width - cls._toast_width - cls._gap
                ty = screen_height - cls._gap - cls._toast_height - len(targets) * (cls._toast_height + cls._gap)
                
                geom = toast.geometry()
                m = __import__('re').match(r'\d+x\d+[+](-?\d+)[+](-?\d+)', geom)
                cur_y = int(m.group(2)) if m else ty
                
                targets.append((toast, cur_y, tx, ty))
            except Exception:
                pass
        
        if not targets:
            return
        
        # Alle schon am Ziel?
        if all(cur == ty for _, cur, _, ty in targets):
            return
        
        steps = 15
        duration = 300
        first_toast = targets[0][0]
        
        def _animate_step(step=1):
            if step > steps:
                return
            t = step / steps
            ease = t * t * (3 - 2 * t)
            for toast, cur_y, tx, ty in targets:
                try:
                    y = int(cur_y + (ty - cur_y) * ease)
                    toast.geometry(f"{cls._toast_width}x{cls._toast_height}+{tx}+{y}")
                except Exception:
                    pass
            first_toast.after(int(duration / steps), lambda s=step+1: _animate_step(s))
        
        _animate_step()

CURRENT_VERSION = "2.2.3.12"


def _version_tuple(value):
    """Version in vier Zahlen umwandeln - für den Update-Vergleich.

    Ein reiner Stringvergleich würde 2.2.2.10 als älter als 2.2.2.9 werten.
    """
    parts = []
    for chunk in str(value).strip().lstrip("vV").split("."):
        digits = ""
        for char in chunk:
            if char.isdigit():
                digits += char
            else:
                break
        parts.append(int(digits) if digits else 0)
        if len(parts) == 4:
            break
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts)


def _shorten_path(path, limit=58):
    """Langen Pfad einzeilig halten: in der Mitte kürzen, Laufwerk und Ende bleiben."""
    if len(path) <= limit:
        return path
    head = path[:12]
    return head + "\u2026" + path[-(limit - len(head) - 1):]


ABOUT_SECTIONS = (
    ("Was das Programm macht", (
        "ClickNLoad Bridge ist die Br\u00fccke zwischen Browser und JDownloader. "
        "Webseiten und Container-Dateien erwarten einen lokalen Click'n'Load-Server; "
        "die Bridge nimmt deren Links an, entschl\u00fcsselt sie und \u00fcbergibt sie \u00fcber "
        "MyJDownloader an JDownloader. Sie lauscht dabei nur auf 127.0.0.1:9666 "
        "(Port einstellbar); JDownloader selbst muss daf\u00fcr keinen Port \u00f6ffnen.",
    )),
    ("Das kann es", (
        "- Click'n'Load: nimmt Anfragen an /cnl2, /addurl, /flash/add und "
        "/flash/addcrypted2 entgegen und entschl\u00fcsselt auch AES-verschl\u00fcsselte "
        "\u00dcbergaben (etwa von filecrypt) samt Passw\u00f6rtern.",
        "- Container: .dlc, .ccf und .rsdf \u00f6ffnen per Doppelklick, aus dem "
        "Downloads-Ordner (Watcher) oder durch \u00dcbergeben an das Programm.",
        "- Linkgrabber: Links landen als Paket im Linkgrabber von JDownloader und "
        "starten auf Wunsch sofort; Passw\u00f6rter werden mitgegeben.",
        "- R\u00fcckmeldung: Toast mit Paketname und Linkzahl (Dauer einstellbar) und "
        "Hinweis, wenn Links offline sind.",
        "- Hintergrund: Systray-Betrieb, Start mit Windows, wahlweise sichtbare "
        "Konsole; Ger\u00e4tewechsel und Update-Suche im Tray-Men\u00fc.",
        "- Updates: pr\u00fcft die GitHub-Releases, l\u00e4dt den neuen Installer und "
        "startet die Installation.",
        "- Diagnose: /health und /jdcheck.js melden, ob die Bridge l\u00e4uft.",
    )),
)
RELEASES_API = "https://api.github.com/repos/soendi/clicknload/releases?per_page=10"

REGISTRY_KEY = r"Software\ClickNLoadBridge"
AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def registry_read(name, default=""):
    try:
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


def registry_write(name, value):
    try:
        key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REGISTRY_KEY, 0, winreg.KEY_SET_VALUE)
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, str(value))
        winreg.CloseKey(key)
    except Exception as e:
        log.warning(f"Registry-Schreibfehler ({name}): {e}")


def registry_delete_all():
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REGISTRY_KEY)
    except OSError:
        pass


def is_autostart_enabled():
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0, winreg.KEY_READ)
        try:
            winreg.QueryValueEx(key, "ClickNLoadBridge")
            return True
        except FileNotFoundError:
            return False
        finally:
            winreg.CloseKey(key)
    except OSError:
        return False


def _delete_legacy_task():
    """Entfernt den Autostart-Task aus Versionen bis 2.2.2.3 (jetzt Registry-Wert)."""
    try:
        subprocess.run(["schtasks", "/delete", "/tn", "ClickNLoad Bridge", "/f"],
                       capture_output=True, timeout=10)
    except Exception as e:
        log.warning(f"Alten Autostart-Task entfernen fehlgeschlagen: {e}")


def setup_autostart():
    try:
        if getattr(sys, 'frozen', False):
            exe = sys.executable
        else:
            exe = os.path.abspath(sys.argv[0])
        cmd = f'"{exe}" /start'
        key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0, winreg.KEY_SET_VALUE)
        try:
            winreg.SetValueEx(key, "ClickNLoadBridge", 0, winreg.REG_SZ, cmd)
        finally:
            winreg.CloseKey(key)
        _delete_legacy_task()
        log.info("Autostart via Registry aktiviert")
        return True
    except Exception as e:
        log.warning(f"Autostart-Registry fehlgeschlagen: {e}")
        return False


def remove_autostart():
    ok = True
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0, winreg.KEY_SET_VALUE)
        try:
            winreg.DeleteValue(key, "ClickNLoadBridge")
        finally:
            winreg.CloseKey(key)
        log.info("Autostart via Registry entfernt")
    except FileNotFoundError:
        pass
    except Exception as e:
        log.warning(f"Autostart-Registry entfernen fehlgeschlagen: {e}")
        ok = False
    _delete_legacy_task()
    return ok


# Container-Formate, die JDownloader versteht und die wir zuordnen koennen
CONTAINER_EXTS = (".dlc", ".ccf", ".rsdf")


def _container_progid(ext):
    return "ClickNLoadBridge" + ext


def _notify_assoc_changed():
    try:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
    except Exception:
        pass


def _dlc_command():
    exe = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(sys.argv[0])
    return f'"{exe}" /dlc "%1"'


def is_dlc_association_enabled():
    """True, wenn .dlc, .ccf und .rsdf auf die Bridge zeigen."""
    for ext in CONTAINER_EXTS:
        progid = _container_progid(ext)
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"Software\\Classes\\{ext}", 0,
                                 winreg.KEY_READ)
            try:
                value, _ = winreg.QueryValueEx(key, "")
            finally:
                winreg.CloseKey(key)
            if value != progid:
                return False
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                 f"Software\\Classes\\{progid}\\shell\\open\\command", 0,
                                 winreg.KEY_READ)
            try:
                command, _ = winreg.QueryValueEx(key, "")
            finally:
                winreg.CloseKey(key)
            if "/dlc" not in command:
                return False
        except OSError:
            return False
    return True


def setup_dlc_association():
    """Container-Zuordnungen (.dlc/.ccf/.rsdf) pro Benutzer - ohne Adminrechte."""
    try:
        exe = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(sys.argv[0])
        for ext in CONTAINER_EXTS:
            progid = _container_progid(ext)
            key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, f"Software\\Classes\\{ext}", 0,
                                     winreg.KEY_SET_VALUE)
            try:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, progid)
            finally:
                winreg.CloseKey(key)

            label = f"{ext[1:].upper()}-Container"
            for path, values in (
                (f"Software\\Classes\\{progid}", {"": label, "FriendlyTypeName": label}),
                (f"Software\\Classes\\{progid}\\DefaultIcon", {"": f'"{exe}",0'}),
                (f"Software\\Classes\\{progid}\\shell\\open\\command", {"": _dlc_command()}),
            ):
                key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, path)
                try:
                    for name, value in values.items():
                        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
                finally:
                    winreg.CloseKey(key)

        registry_write("dlc_assoc", "1")
        _notify_assoc_changed()
        log.info("Container-Zuordnungen aktiviert (.dlc/.ccf/.rsdf)")
        return True
    except Exception as e:
        log.warning(f"Container-Zuordnung fehlgeschlagen: {e}")
        return False


def _dlc_userchoice_progid(ext):
    """ProgID, den Windows fuer die Endung tatsaechlich verwendet (ueberstimmt Classes)."""
    path = (r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts"
            + "\\" + ext + r"\UserChoice")
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ)
        try:
            progid, _ = winreg.QueryValueEx(key, "ProgId")
            return progid
        finally:
            winreg.CloseKey(key)
    except OSError:
        return None


def remove_dlc_association():
    cleared = []
    ok = True
    for ext in CONTAINER_EXTS:
        progid = _container_progid(ext)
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
        try:
            subprocess.run(["reg", "delete", f"HKCU\\Software\\Classes\\{progid}", "/f"],
                           capture_output=True, timeout=10)
        except Exception as e:
            log.warning(f"{progid} entfernen fehlgeschlagen: {e}")
            ok = False
    registry_write("dlc_assoc", "0")
    _notify_assoc_changed()
    log.info("Container-Zuordnung entfernt: %s" % (", ".join(cleared) if cleared else "keine gesetzt"))
    return ok


class LogHandler(logging.Handler):
    def __init__(self, text_widget):
        super().__init__()
        self.text = text_widget
        self.setLevel(logging.DEBUG)
        # Prefix-Breite: "HH:MM:SS LEVEL    " = 17 Zeichen (8+1+7+1)
        self._indent = " " * 17

    def emit(self, record):
        msg = self.format(record)
        # Lange Zeilen umbrechen, max 79 Zeichen, 17er Einzug
        if len(msg) > 79:
            msg = textwrap.fill(msg, width=79, subsequent_indent=self._indent)
        msg += "\n"
        self.text.after(0, lambda: self._write(msg))

    def _write(self, msg):
        self.text.configure(state="normal")
        self.text.insert("end", msg)
        self.text.see("end")
        self.text.configure(state="disabled")


class MainWindow:
    BG = "#193D43"
    BG2 = "#1e4a52"
    BG3 = "#245a63"
    BG4 = "#2d6a73"
    FG = "#DDF1F6"
    FG_DIM = "#7a9da5"
    ACCENT = "#E6B002"
    GREEN = "#2ecc71"
    RED = "#e74c3c"

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("ClickNLoad Bridge")
        self.root.geometry("800x640")
        self.root.minsize(700, 500)
        self.root.configure(bg=self.BG)

        self._apply_dark_titlebar()
        self._apply_ttk_style()
        self._set_icon()

        self.tray_icon = None
        self.bridge_thread = None
        self.myjd = None
        self._tray_pystray = None
        self._bridge_running = False
        # Zaehler, damit ein waehrend des Starts gestoppter Start nicht
        # nachtraeglich doch noch als "Aktiv" gilt.
        self._bridge_generation = 0
        self._start_thread = None

        self._build_menu()
        self._build_ui()
        self._build_statusbar()
        self._load_config()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Unmap>", self._on_minimize)

        # Register self as main window reference for toast queue
        self.root._mainwin = self

        # Start polling the toast queue
        self._poll_toast_queue()

    def _apply_dark_titlebar(self):
        try:
            import ctypes
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                try:
                    ctypes.windll.user32.SetProcessDPIAware()
                except Exception:
                    pass
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            for attr in (20, 19):
                try:
                    val = ctypes.c_int(1)
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
                except Exception:
                    continue
            try:
                color = ctypes.c_int(0x1e1e1e)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, 34, ctypes.byref(color), ctypes.sizeof(color))
            except Exception:
                pass
        except Exception:
            pass

    def _set_icon(self):
        base = os.path.dirname(sys.argv[0]) if getattr(sys, 'frozen', False) else os.path.dirname(__file__)
        path = os.path.join(base, "icon.ico")
        if os.path.exists(path):
            try:
                self.root.iconbitmap(path)
            except Exception:
                pass
            return
        if getattr(sys, 'frozen', False):
            try:
                self.root.iconbitmap(default=sys.executable)
            except Exception:
                pass

    def _apply_ttk_style(self):
        s = ttk.Style()
        s.theme_use("clam")

        s.configure(".", background=self.BG, foreground=self.FG,
                     fieldbackground=self.BG3, bordercolor=self.BG3,
                     troughcolor=self.BG2, selectbackground=self.ACCENT,
                     selectforeground="#000000", font=("Segoe UI", 10))

        s.configure("TNotebook", background=self.BG, borderwidth=0)
        s.configure("TNotebook.Tab", background=self.BG2, foreground=self.FG,
                     padding=[14, 6], font=("Segoe UI", 10))
        s.map("TNotebook.Tab",
               background=[("selected", self.BG)],
               foreground=[("selected", self.ACCENT)],
               padding=[("selected", [14, 14])])

        s.configure("TFrame", background=self.BG)
        s.configure("TLabel", background=self.BG, foreground=self.FG)
        s.configure("TCombobox", fieldbackground=self.BG3, background=self.BG3,
                     foreground=self.FG, arrowcolor=self.FG, bordercolor=self.BG3,
                     lightcolor=self.BG3, darkcolor=self.BG3)
        s.map("TCombobox", fieldbackground=[("readonly", self.BG3)],
               selectbackground=[("readonly", self.BG3)],
               selectforeground=[("readonly", self.FG)])
        # Dropdown-Liste (Listbox) stylen
        s.configure("TCombobox.Listbox", background=self.BG3, foreground=self.FG,
                     selectbackground=self.BG4, selectforeground=self.FG,
                     borderwidth=0, highlightthickness=0)
        s.configure("TSpinbox", fieldbackground=self.BG3, background=self.BG3,
                     foreground=self.FG, arrowcolor=self.FG, bordercolor=self.BG3)
        s.configure("TSeparator", background=self.BG4)
        s.configure("Horizontal.TProgressbar", troughcolor=self.BG2,
                     background=self.ACCENT, bordercolor=self.BG2, lightcolor=self.ACCENT,
                     darkcolor=self.ACCENT)
        s.layout("TScrollbar", [("Scrollbar.trough", {"children": [
            ("Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})
        ], "sticky": "ns"})])
        s.configure("TScrollbar", troughcolor=self.BG2, background=self.FG,
                     bordercolor=self.BG2, arrowcolor=self.BG2, arrowsize=0,
                     width=14, relief="flat", borderwidth=0)
        s.map("TScrollbar", background=[("active", self.ACCENT)])

    class _Dropdown:
        def __init__(self, parent, items, bg, fg, active_bg, active_fg, border_color, font):
            self.parent = parent
            self.items = items  # list of (label, command) or (label, None) for separator
            self.win = tk.Toplevel(parent)
            self.win.overrideredirect(True)
            self.win.withdraw()
            self.win.attributes("-topmost", True)

            outer = tk.Frame(self.win, bg=border_color, padx=1, pady=1)
            outer.pack()
            inner = tk.Frame(outer, bg=bg)
            inner.pack()

            for label, cmd in items:
                if cmd is None:
                    sep = tk.Frame(inner, bg=border_color, height=1)
                    sep.pack(fill="x", padx=6, pady=4)
                else:
                    btn = tk.Label(inner, text=label, bg=bg, fg=fg, font=font,
                                   cursor="hand2", padx=16, pady=5, anchor="w")
                    btn.pack(fill="x")
                    btn.bind("<Enter>", lambda e, b=btn: b.config(bg=active_bg, fg=active_fg))
                    btn.bind("<Leave>", lambda e, b=btn: b.config(bg=bg, fg=fg))
                    btn.bind("<Button-1>", lambda e, c=cmd: (c(), self.hide()))

        def show(self, x, y):
            self.win.geometry(f"+{x}+{y}")
            self.win.deiconify()
            self.win.focus_force()

        def hide(self):
            self.win.withdraw()

    def _build_menu(self):
        self.menu_bar = tk.Frame(self.root, bg=self.BG2, height=28)
        self.menu_bar.pack(fill="x", side="top")
        self.menu_bar.pack_propagate(False)

        self._menus = {}

        datei_lbl = tk.Label(self.menu_bar, text="  Datei  ", bg=self.BG2, fg=self.FG,
                              font=("Segoe UI", 10), cursor="hand2", padx=8, pady=2)
        datei_lbl.pack(side="left")
        datei_menu = self._Dropdown(self.root,
            items=[("Beenden", self._on_exit)],
            bg=self.BG2, fg=self.FG, active_bg=self.BG4, active_fg=self.ACCENT,
            border_color=self.BG4, font=("Segoe UI", 10))
        self._menus["datei"] = (datei_lbl, datei_menu)
        datei_lbl.bind("<Button-1>", lambda e: self._toggle_menu("datei"))
        datei_lbl.bind("<Enter>", lambda e: datei_lbl.config(bg=self.BG4, fg=self.ACCENT))
        datei_lbl.bind("<Leave>", lambda e: datei_lbl.config(bg=self.BG2, fg=self.FG))

        hilfe_lbl = tk.Label(self.menu_bar, text="  Hilfe  ", bg=self.BG2, fg=self.FG,
                              font=("Segoe UI", 10), cursor="hand2", padx=8, pady=2)
        hilfe_lbl.pack(side="left")
        hilfe_menu = self._Dropdown(self.root,
            items=[
                ("Nach Updates suchen", self.check_for_update),
                (None, None),  # separator
                ("\u00dcber", self._show_about),
            ],
            bg=self.BG2, fg=self.FG, active_bg=self.BG4, active_fg=self.ACCENT,
            border_color=self.BG4, font=("Segoe UI", 10))
        self._menus["hilfe"] = (hilfe_lbl, hilfe_menu)
        hilfe_lbl.bind("<Button-1>", lambda e: self._toggle_menu("hilfe"))
        hilfe_lbl.bind("<Enter>", lambda e: hilfe_lbl.config(bg=self.BG4, fg=self.ACCENT))
        hilfe_lbl.bind("<Leave>", lambda e: hilfe_lbl.config(bg=self.BG2, fg=self.FG))

        self._active_menu = None
        self._last_win_x = self.root.winfo_x()
        self._last_win_y = self.root.winfo_y()
        self.root.bind("<Configure>", self._on_window_configure)

    def _on_window_configure(self, event):
        if event.widget == self.root:
            x, y = self.root.winfo_x(), self.root.winfo_y()
            if x != self._last_win_x or y != self._last_win_y:
                self._close_menus()
                self._last_win_x, self._last_win_y = x, y

    def _toggle_menu(self, name):
        if self._active_menu == name:
            self._close_menus()
            return
        self._close_menus()
        lbl, menu = self._menus[name]
        x = lbl.winfo_rootx()
        y = lbl.winfo_rooty() + lbl.winfo_height()
        self._active_menu = name
        lbl.config(bg=self.BG4)
        menu.show(x, y)

    def _close_menus(self, event=None):
        if event and hasattr(event, "widget"):
            for name, (lbl, menu) in self._menus.items():
                if event.widget == lbl:
                    return
        for name, (lbl, menu) in self._menus.items():
            menu.hide()
            lbl.config(bg=self.BG2)
        self._active_menu = None

    def _build_ui(self):
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=6, pady=(6, 0))

        self.settings_frame = tk.Frame(self.notebook, bg=self.BG, padx=12, pady=12)
        self.notebook.add(self.settings_frame, text="  Einstellungen  ")
        self._build_settings()

        self.console_frame = tk.Frame(self.notebook, bg=self.BG, padx=6, pady=6)
        self.notebook.add(self.console_frame, text="  Konsole  ")
        self._build_console()

    def _build_statusbar(self):
        self.status_frame = tk.Frame(self.root, bg=self.BG, height=28)
        self.status_frame.pack(fill="x", side="bottom")
        self.status_frame.pack_propagate(False)
        self.status_dot = tk.Canvas(self.status_frame, width=14, height=14,
                                     bg=self.BG, highlightthickness=0)
        self.status_dot.pack(side="left", padx=(8, 4), pady=6)
        self.dot_id = self.status_dot.create_oval(2, 2, 12, 12, fill="gray", outline="")
        self.status_label = tk.Label(self.status_frame, text="Gestoppt",
                                      fg=self.FG_DIM, bg=self.BG, font=("Segoe UI", 9))
        self.status_label.pack(side="left", padx=4)
        self.version_label = tk.Label(self.status_frame, text=f"v{CURRENT_VERSION}",
                                       fg=self.FG_DIM, bg=self.BG, font=("Segoe UI", 8))
        self.version_label.pack(side="right", padx=8)

    def _set_status(self, text, color="gray"):
        self.status_dot.itemconfig(self.dot_id, fill=color)
        self.status_label.config(text=text)

    def _build_console(self):
        self.console_text = tk.Text(self.console_frame, state="disabled",
                                     bg=self.BG, fg=self.FG,
                                     font=("Consolas", 10), wrap="word",
                                     insertbackground=self.FG, relief="flat",
                                     highlightthickness=0, borderwidth=0)
        self.console_scroll = ttk.Scrollbar(self.console_frame, command=self.console_text.yview)
        self.console_text.configure(yscrollcommand=self._on_console_scroll)
        self.console_text.pack(side="left", fill="both", expand=True)
        self.console_scroll.pack(side="right", fill="y")
        self.console_scroll.pack_forget()

        handler = LogHandler(self.console_text)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s",
                                                datefmt="%H:%M:%S"))
        log.addHandler(handler)

    def _on_console_scroll(self, first, last):
        self.console_scroll.set(first, last)
        needs_scroll = float(first) > 0.0 or float(last) < 1.0
        if needs_scroll and not self.console_scroll.winfo_ismapped():
            self.console_scroll.pack(side="right", fill="y")
        elif not needs_scroll and self.console_scroll.winfo_ismapped():
            self.console_scroll.pack_forget()

    def _build_settings(self):
        main = self.settings_frame
        main.columnconfigure(1, weight=1)

        def lbl(parent, text, **kw):
            return tk.Label(parent, text=text, bg=self.BG, fg=self.FG, **kw)

        def btn(parent, text, cmd, **kw):
            b = ctk.CTkButton(parent, text=text, command=cmd,
                              fg_color=self.ACCENT, hover_color=self.BG4,
                              text_color=self.BG, font=("Segoe UI", 10),
                              corner_radius=4, height=32, **kw)
            return b

        def chk(parent, text, var, cmd=None):
            return tk.Checkbutton(parent, text=text, variable=var, command=cmd,
                                   bg=self.BG, fg=self.FG, activebackground=self.BG,
                                   activeforeground=self.ACCENT, selectcolor=self.BG3,
                                   highlightthickness=0, borderwidth=0)

        row = 0
        lbl(main, text="MyJDownloader", font=("Segoe UI", 11, "bold")).grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(0, 6))
        row += 1

        self.fields = {}
        labels = [("myjd_email", "E-Mail"), ("myjd_password", "Passwort")]
        for key, label in labels:
            lbl(main, text=label).grid(row=row, column=0, sticky="w", pady=3)
            e = ctk.CTkEntry(main, font=("Segoe UI", 10), width=280, height=32,
                              show="*" if key == "myjd_password" else None,
                              fg_color=self.BG3, text_color=self.FG,
                              border_color=self.BG4, corner_radius=4, border_width=1,
                              placeholder_text="")
            e.grid(row=row, column=1, sticky="ew", padx=6, pady=2)
            self.fields[key] = e
            row += 1

        self.fields["myjd_email"].bind("<FocusOut>", lambda e: self._on_creds_changed())
        self.fields["myjd_password"].bind("<FocusOut>", lambda e: self._on_creds_changed())
        self.fields["myjd_email"].bind("<Return>", lambda e: self._on_creds_changed())
        self.fields["myjd_password"].bind("<Return>", lambda e: self._on_creds_changed())

        lbl(main, text="Ger\u00e4t").grid(row=row, column=0, sticky="w", pady=3)
        self.device_combo = ctk.CTkComboBox(main, font=("Segoe UI", 10), width=280, height=32,
                                             values=[], state="readonly",
                                             fg_color=self.BG3, text_color=self.FG,
                                             button_color=self.BG4, button_hover_color=self.ACCENT,
                                             dropdown_fg_color=self.BG3, dropdown_hover_color=self.BG4,
                                             dropdown_text_color=self.FG, border_color=self.BG4,
                                             corner_radius=4, border_width=1,
                                             command=lambda _: self._fix_combo_dropdown())
        self.device_combo.grid(row=row, column=1, sticky="ew", padx=6, pady=2)
        self.root.after(200, self._fix_combo_dropdown)
        row += 1

        lbl(main, text="Port").grid(row=row, column=0, sticky="w", pady=3)
        self.port_field = ctk.CTkEntry(main, font=("Segoe UI", 10), width=80, height=32,
                                        fg_color=self.BG3, text_color=self.FG,
                                        border_color=self.BG4, corner_radius=4, border_width=1,
                                        placeholder_text="9666")
        self.port_field.grid(row=row, column=1, sticky="w", padx=6, pady=2)
        row += 1

        btn_conn_frame = tk.Frame(main, bg=self.BG)
        btn_conn_frame.grid(row=row, column=1, sticky="w", padx=6, pady=2)
        btn(btn_conn_frame, "Verbinden", self._test_connection, width=80).pack(side="left")
        self.conn_status = tk.Label(btn_conn_frame, text="", fg=self.GREEN, bg=self.BG)
        self.conn_status.pack(side="left", padx=(8, 0))
        row += 1

        ttk.Separator(main, orient="horizontal").grid(row=row, column=0, columnspan=3,
                                                       sticky="ew", pady=8)
        row += 1

        lbl(main, text="Optionen", font=("Segoe UI", 11, "bold")).grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(0, 6))
        row += 1

        self.win_autostart_var = tk.BooleanVar(value=is_autostart_enabled())
        chk(main, "Mit Windows starten", self.win_autostart_var,
            self._on_toggle_win_autostart).grid(row=row, column=0, columnspan=3, sticky="w", pady=2)
        row += 1

        self.systray_var = tk.BooleanVar(value=registry_read("start_in_systray", "0") == "1")
        systray_frame = tk.Frame(main, bg=self.BG)
        systray_frame.grid(row=row, column=0, columnspan=3, sticky="w", pady=2)
        chk(systray_frame, "Direkt in den Systray starten", self.systray_var,
            self._on_toggle_systray).pack(side="left", padx=(24, 0))
        row += 1

        self.autostart_var = tk.BooleanVar(value=True)
        chk(main, "Downloads direkt starten", self.autostart_var).grid(
            row=row, column=0, columnspan=3, sticky="w", pady=2)
        row += 1

        self.downloads_label = tk.Label(main, text="", bg=self.BG, fg=self.FG_DIM,
                                        font=("Segoe UI", 9), anchor="w")
        self.downloads_label.grid(row=row, column=0, columnspan=3, sticky="w", pady=(0, 2))
        self._update_downloads_label()
        row += 1

        self.dlc_assoc_var = tk.BooleanVar(value=is_dlc_association_enabled())
        chk(main, ".dlc/.ccf/.rsdf mit ClickNLoad Bridge \u00f6ffnen", self.dlc_assoc_var,
            self._on_toggle_dlc_assoc).grid(row=row, column=0, columnspan=3, sticky="w", pady=2)
        row += 1

        toast_row = tk.Frame(main, bg=self.BG)
        toast_row.grid(row=row, column=0, columnspan=3, sticky="w", pady=2)
        self.toast_var = tk.BooleanVar(value=True)
        chk(toast_row, "Toast anzeigen", self.toast_var).pack(side="left")
        lbl(toast_row, text="Dauer:").pack(side="left", padx=(12, 2))
        self.dur_var = tk.StringVar(value="10")
        self.dur_combo = ctk.CTkComboBox(toast_row, font=("Segoe UI", 10), width=60, height=32,
                                          values=["3", "5", "7", "10", "15", "20"], state="readonly",
                                          variable=self.dur_var,
                                          fg_color=self.BG3, text_color=self.FG,
                                          button_color=self.BG4, button_hover_color=self.ACCENT,
                                          dropdown_fg_color=self.BG3, dropdown_hover_color=self.BG4,
                                          dropdown_text_color=self.FG, border_color=self.BG4,
                                          corner_radius=4, border_width=1)
        self.dur_combo.pack(side="left")
        lbl(toast_row, text="s").pack(side="left", padx=(4, 0))
        row += 1

        self.console_start_var = tk.BooleanVar(value=False)
        chk(main, "Konsole beim Start anzeigen", self.console_start_var).grid(
            row=row, column=0, columnspan=3, sticky="w", pady=2)
        row += 1

        ttk.Separator(main, orient="horizontal").grid(row=row, column=0, columnspan=3,
                                                       sticky="ew", pady=8)
        row += 1

        self.bridge_toggle_btn = btn(main, "Bridge starten", self._toggle_bridge, width=105)
        self.bridge_toggle_btn.grid(row=row, column=0, sticky="w", padx=0, pady=6)
        row += 1

        self._bridge_running = False

    def _update_downloads_label(self):
        """Zeigt den Ordner, den der Container-Watcher ueberwacht."""
        try:
            from main import get_downloads_folder
            folder = get_downloads_folder()
        except Exception as e:
            log.debug(f"Downloads-Ordner nicht ermittelbar: {e}")
            folder = ""
        if folder:
            text = "Downloads-Ordner: " + _shorten_path(folder)
        else:
            text = "Downloads-Ordner: unbekannt"
        self.downloads_label.configure(text=text)

    def _on_toggle_dlc_assoc(self):
        if self.dlc_assoc_var.get():
            if not setup_dlc_association():
                self.dlc_assoc_var.set(False)
                return
            conflicts = [(ext, _dlc_userchoice_progid(ext)) for ext in CONTAINER_EXTS]
            conflicts = [(ext, progid) for ext, progid in conflicts
                         if progid and progid != _container_progid(ext)]
            if conflicts:
                from tkinter import messagebox
                details = "\n".join(f"{ext}: {progid}" for ext, progid in conflicts)
                messagebox.showinfo(
                    "Dateizuordnung",
                    "Diese Container-Endungen sind in Windows bereits einer anderen "
                    f"App zugeordnet:\n\n{details}\n\n"
                    "Die Zuordnung zu ClickNLoad Bridge ist gesetzt, Windows verwendet "
                    "aber weiterhin die andere App.\n\n"
                    "Umstellung: Rechtsklick auf die Datei > \"\u00d6ffnen mit\" > "
                    "\"Andere App\" > ClickNLoad Bridge.")
        else:
            remove_dlc_association()

    def _on_toggle_systray(self):
        registry_write("start_in_systray", "1" if self.systray_var.get() else "0")

    def _on_creds_changed(self):
        email = self.fields["myjd_email"].get().strip()
        pw = self.fields["myjd_password"].get().strip()
        if not email or not pw:
            return
        self.conn_status.config(text="Pr\u00fcfe...", fg="orange")
        self.root.update()
        threading.Thread(target=self._validate_and_fetch_devices, args=(email, pw), daemon=True).start()

    def _on_toggle_win_autostart(self):
        if self.win_autostart_var.get():
            ok = setup_autostart()
            if ok:
                log.info("Mit Windows starten: aktiviert")
            else:
                log.warning("Autostart konnte nicht eingerichtet werden")
        else:
            ok = remove_autostart()
            if ok:
                log.info("Mit Windows starten: deaktiviert")
            else:
                log.warning("Autostart konnte nicht entfernt werden")

    def _validate_and_fetch_devices(self, email, pw):
        try:
            import myjdapi
            api = myjdapi.Myjdapi()
            api.set_app_key("clicknload_bridge")
            api.connect(email, pw)
            devices = api.list_devices()
            names = [d.get("name", "?") for d in (devices or [])]
            api.disconnect()
            self.root.after(0, lambda: self._populate_devices(names))
        except Exception as e:
            err = str(e)
            if "EMAIL_INVALID" in err:
                msg = "E-Mail Adresse nicht korrekt"
            elif "AUTH_FAILED" in err:
                msg = "Login fehlgeschlagen"
            else:
                msg = err[:50]
            self.root.after(0, lambda: self.conn_status.config(text=msg, fg="red"))
            self.root.after(0, lambda: self.device_combo.configure(values=[]))

    def _populate_devices(self, names):
        self.device_combo.configure(values=names)
        if len(names) == 1:
            self.device_combo.set(names[0])
            self.conn_status.config(text="Verbunden", fg="green")
        elif len(names) == 0:
            self.conn_status.config(text="Kein Ger\u00e4t gefunden", fg="red")
        else:
            current = self.device_combo.get()
            if current in names:
                self.device_combo.set(current)
            self.conn_status.config(text=f"{len(names)} Ger\u00e4te verf\u00fcgbar", fg="green")
        self._refresh_tray_menu()

    def _refresh_tray_menu(self):
        if not self._tray_pystray:
            return
        try:
            import pystray
            devices = list(self.device_combo.cget("values") or [])
            current_device = self.device_combo.get()

            def on_device_selected(icon, item):
                device_name = str(item)
                registry_write("myjd_device_name", device_name)
                self.root.after(0, lambda: self.device_combo.set(device_name))

            menu_items = [
                pystray.MenuItem(f"ClickNLoad Bridge v{CURRENT_VERSION}", None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Fenster anzeigen", lambda: self.root.after(0, self._show_window), default=True),
                pystray.Menu.SEPARATOR,
            ]

            if len(devices) > 1:
                device_menu = pystray.Menu(
                    *[pystray.MenuItem(d, on_device_selected,
                                       checked=lambda item, d=d: str(item) == current_device)
                      for d in devices]
                )
                menu_items.append(pystray.MenuItem("Ger\u00e4t", device_menu))
            elif len(devices) == 1:
                menu_items.append(pystray.MenuItem(f"Ger\u00e4t: {devices[0]}", None, enabled=False))

            menu_items.extend([
                pystray.MenuItem("Nach Updates suchen", lambda: self.check_for_update()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Beenden", self._on_exit),
            ])

            menu = pystray.Menu(*menu_items)
            self._tray_pystray.menu = menu
            self._tray_pystray.update_menu()
        except Exception as e:
            log.warning(f"Tray-Menue Aktualisierung fehlgeschlagen: {e}")

    def _show_about(self):
        """Ueber-Fenster: Aufgabe, Funktionsumfang und Version."""
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title("\u00dcber ClickNLoad Bridge")
        win.configure(bg=self.BG)
        win.resizable(False, True)
        win.attributes("-topmost", True)
        try:
            base = os.path.dirname(sys.argv[0]) if getattr(sys, "frozen", False) else os.path.dirname(__file__)
            ico = os.path.join(base, "icon.ico")
            if os.path.exists(ico):
                win.iconbitmap(ico)
        except Exception:
            pass

        header = tk.Frame(win, bg=self.BG2, padx=18, pady=12)
        header.pack(fill="x")
        tk.Label(header, text="ClickNLoad Bridge", bg=self.BG2, fg=self.ACCENT,
                 font=("Segoe UI", 15, "bold"), anchor="w").pack(fill="x")
        tk.Label(header,
                 text=f"\u00dcbergabe an MyJDownloader \u00b7 Version {CURRENT_VERSION}",
                 bg=self.BG2, fg=self.FG_DIM, font=("Segoe UI", 9),
                 anchor="w").pack(fill="x", pady=(2, 0))

        body_frame = tk.Frame(win, bg=self.BG)
        body_frame.pack(fill="both", expand=True)
        body = tk.Text(body_frame, bg=self.BG, fg=self.FG,
                       font=("Segoe UI", 10), wrap="word", relief="flat", bd=0,
                       padx=18, pady=4, width=1, height=10,
                       highlightthickness=0, cursor="arrow", insertwidth=0,
                       spacing1=1, spacing3=4,
                       selectbackground=self.BG4, selectforeground=self.FG)
        scroll = ttk.Scrollbar(body_frame, command=body.yview)
        body.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        body.pack(side="left", fill="both", expand=True)

        body.tag_configure("head", foreground=self.ACCENT,
                           font=("Segoe UI", 10, "bold"), spacing1=12, spacing3=2)
        body.tag_configure("para", spacing3=4)
        body.tag_configure("bullet", lmargin1=2, lmargin2=18, spacing3=3)
        body.tag_configure("dim", foreground=self.FG_DIM, spacing1=8)

        for heading, paragraphs in ABOUT_SECTIONS:
            body.insert("end", heading + "\n", "head")
            for paragraph in paragraphs:
                if paragraph.startswith("- "):
                    body.insert("end", "\u2022  " + paragraph[2:] + "\n", "bullet")
                else:
                    body.insert("end", paragraph + "\n", "para")
        body.insert("end", "\u00a9 Lukas Sonderegger", "dim")
        body.configure(state="disabled")
        body.bind("<MouseWheel>",
                  lambda e: body.yview_scroll(int(-e.delta / 120), "units"))

        footer = tk.Frame(win, bg=self.BG, padx=18, pady=12)
        footer.pack(fill="x")
        close_btn = tk.Button(footer, text="Schlie\u00dfen", command=win.destroy,
                              bg=self.ACCENT, fg=self.BG,
                              activebackground=self.BG4, activeforeground=self.FG,
                              font=("Segoe UI", 10, "bold"), relief="flat", bd=0,
                              padx=18, pady=6, cursor="hand2")
        close_btn.pack(side="right")

        win.bind("<Escape>", lambda e: win.destroy())
        win.protocol("WM_DELETE_WINDOW", win.destroy)

        w, h = 560, 540
        if self.root.winfo_viewable():
            x = self.root.winfo_rootx() + (self.root.winfo_width() - w) // 2
            y = self.root.winfo_rooty() + (self.root.winfo_height() - h) // 3
        else:
            x = (win.winfo_screenwidth() - w) // 2
            y = (win.winfo_screenheight() - h) // 2
        win.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")

        win.deiconify()
        win.lift()
        win.focus_force()
        close_btn.focus_set()
        try:
            win.grab_set()
        except Exception:
            pass
        self.root.wait_window(win)

    def _load_config(self):
        try:
            email = registry_read("myjd_email")
            pw = registry_read("myjd_password")
            device = registry_read("myjd_device_name")
            port = registry_read("cnl_port", "9666")

            if email:
                self.fields["myjd_email"].delete(0, "end")
                self.fields["myjd_email"].insert(0, email)
            if pw:
                self.fields["myjd_password"].delete(0, "end")
                self.fields["myjd_password"].insert(0, pw)
            if device:
                self.device_combo.set(device)
            if port:
                self.port_field.delete(0, "end")
                self.port_field.insert(0, port)

            self.autostart_var.set(registry_read("autostart_downloads", "1") == "1")
            self.toast_var.set(registry_read("show_toast", "1") == "1")
            self.dur_var.set(registry_read("toast_duration", "10"))
            self.console_start_var.set(registry_read("show_console", "0") == "1")
        except Exception as e:
            log.warning(f"Config-Laden fehlgeschlagen: {e}")

    def _save_config(self):
        email = self.fields["myjd_email"].get().strip()
        pw = self.fields["myjd_password"].get().strip()
        device = self.device_combo.get().strip()
        port = self.port_field.get().strip()

        registry_write("myjd_email", email)
        registry_write("myjd_password", pw)
        registry_write("myjd_device_name", device)
        registry_write("cnl_port", port)
        registry_write("autostart_downloads", "1" if self.autostart_var.get() else "0")
        registry_write("show_toast", "1" if self.toast_var.get() else "0")
        registry_write("show_console", "1" if self.console_start_var.get() else "0")
        registry_write("toast_duration", self.dur_var.get())

        return {
            "myjd_email": email,
            "myjd_password": pw,
            "myjd_device_name": device,
            "cnl_port": int(port) if port.isdigit() else 9666,
            "listen_host": "127.0.0.1",
            "autostart_downloads": self.autostart_var.get(),
            "show_toast": self.toast_var.get(),
            "show_console": self.console_start_var.get(),
            "toast_duration": int(self.dur_var.get()) if self.dur_var.get().isdigit() else 10,
        }

    def _test_connection(self):
        cfg = self._save_config()
        self.conn_status.config(text="Pr\u00fcfe...", fg="orange")
        self.root.update()
        def check():
            try:
                import myjdapi
                api = myjdapi.Myjdapi()
                api.set_app_key("clicknload_bridge")
                api.connect(cfg["myjd_email"], cfg["myjd_password"])
                devices = api.list_devices()
                names = [d.get("name", "?") for d in (devices or [])]
                api.disconnect()
                if cfg["myjd_device_name"] in names:
                    self.root.after(0, lambda: self.conn_status.config(
                        text="Verbunden", fg="green"))
                elif len(names) == 1:
                    self.device_combo.configure(values=names)
                    self.device_combo.set(names[0])
                    self.root.after(0, lambda: self.conn_status.config(
                        text="Ger\u00e4t gef\u00fcllt", fg="green"))
                else:
                    self.root.after(0, lambda: self.conn_status.config(
                        text=f"Ger\u00e4te: {', '.join(names)}", fg="orange"))
            except Exception as e:
                err = str(e)
                if "EMAIL_INVALID" in err:
                    self.root.after(0, lambda: self.conn_status.config(
                        text="E-Mail falsch", fg="red"))
                elif "AUTH_FAILED" in err:
                    self.root.after(0, lambda: self.conn_status.config(
                        text="Login fehlgeschlagen", fg="red"))
                else:
                    self.root.after(0, lambda: self.conn_status.config(
                        text=f"Fehler: {err[:40]}", fg="red"))
        threading.Thread(target=check, daemon=True).start()

    def _toggle_bridge(self):
        if self._bridge_running:
            self._stop_bridge()
        else:
            self._start_bridge()

    def _start_bridge(self):
        if self._bridge_running:
            return
        if self._start_thread is not None and self._start_thread.is_alive():
            # Noch laufender (ggf. schon gestoppter) Startvorgang: nicht parallel starten.
            log.info("Vorheriger Startvorgang laeuft noch - Start abgelehnt")
            return
        cfg = self._save_config()
        from main import start_bridge_components, set_gui_window
        self._bridge_running = True
        self._bridge_generation += 1
        generation = self._bridge_generation
        self.bridge_toggle_btn.configure(text="Bridge stoppen")
        self._set_status("Starte...", "orange")
        
        # Set GUI window reference for toast notifications
        set_gui_window(self)
        
        def run():
            try:
                server = start_bridge_components(cfg)
                if generation != self._bridge_generation:
                    # Waehrend des Starts wurde gestoppt: sofort wieder abbauen.
                    from main import stop_bridge_components
                    log.info("Start waehrend des Startvorgangs gestoppt - baue ab")
                    stop_bridge_components()
                    return
                self.root.after(0, lambda: self._set_status("Aktiv", "green"))
                log.info("Server thread gestartet, serve_forever läuft")
                server.serve_forever()
                log.info("serve_forever beendet (normal)")
            except Exception as e:
                log.error(f"Bridge-Fehler in Server-Thread: {e}", exc_info=True)
                err = str(e)
                details = getattr(e, "details", "")
                self.root.after(0, lambda e=err: self._set_status(f"Fehler: {e}", "red"))
                if details:
                    # Ausfuehrliche Erklaerung samt Loesung statt nur Statuszeile
                    self.root.after(0, lambda d=details: self._show_info(
                        "Bridge konnte nicht starten", d))
                # Status "Fehler: ..." nicht mit "Gestoppt" ueberschreiben
                self.root.after(0, lambda: self._on_bridge_stopped(reset_status=False))
            finally:
                log.info("Server-Thread beendet")
        self.bridge_thread = threading.Thread(target=run, daemon=True, name="bridge")
        self._start_thread = self.bridge_thread
        self.bridge_thread.start()

    def _stop_bridge(self):
        from main import stop_bridge_components

        # Laufenden Startvorgang entwerten, damit er nicht nachtraeglich startet.
        self._bridge_generation += 1
        self.bridge_toggle_btn.configure(state="disabled")
        self._set_status("Stoppe...", "orange")

        def stop():
            try:
                stop_bridge_components()
            except Exception as e:
                log.error(f"Bridge stoppen fehlgeschlagen: {e}", exc_info=True)
            self.root.after(0, self._on_bridge_stopped)

        threading.Thread(target=stop, daemon=True, name="bridge-stop").start()

    def _on_bridge_stopped(self, reset_status=True):
        self._bridge_running = False
        self.bridge_toggle_btn.configure(text="Bridge starten", state="normal")
        if reset_status:
            self._set_status("Gestoppt", "gray")

    def _on_minimize(self, event=None):
        if event and hasattr(event, "widget") and event.widget == self.root:
            self.root.withdraw()
            self._show_tray()

    def _on_close(self):
        self._show_tray()
        self.root.withdraw()

    def _on_exit(self):
        try:
            if self._tray_pystray:
                self._tray_pystray.stop()
        except Exception:
            pass
        self.root.destroy()
        os._exit(0)

    def _show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        try:
            if self._tray_pystray:
                self._tray_pystray.stop()
                self._tray_pystray = None
        except Exception:
            pass

    def _poll_toast_queue(self):
        """Periodically check and process toast queue from server thread."""
        try:
            import queue as _queue
            from main import _toast_queue
            while True:
                item = _toast_queue.get_nowait()
                method = item.get("method")
                if method == "show_transfer_toast":
                    args = item.get("args", {})
                    self.show_toast(**args)
        except _queue.Empty:
            pass
        except Exception as e:
            log.error(f"Queue-Fehler: {e}", exc_info=True)
        self.root.after(100, self._poll_toast_queue)

    def _fix_combo_dropdown(self):
        combo = self.device_combo
        if getattr(combo, "_dropdown_patched", False):
            return
        try:
            original_open = combo._open_dropdown_menu

            def _patched_open():
                original_open()
                menu = combo._dropdown_menu
                try:
                    entry_w = combo._entry.winfo_width()
                    menu.configure(width=int(entry_w / 7))
                except Exception:
                    pass

            combo._open_dropdown_menu = _patched_open
            combo._dropdown_patched = True
        except Exception:
            pass

    def _show_tray(self):
        if self._tray_pystray:
            return
        try:
            import pystray
            from PIL import Image, ImageDraw
            from main import GREEN_TRAY_ICON
            icon_img = GREEN_TRAY_ICON if self._bridge_running else \
                Image.new("RGBA", (64, 64), (100, 100, 100, 255))

            def on_device_selected(icon, item):
                device_name = str(item)
                registry_write("myjd_device_name", device_name)
                self.root.after(0, lambda: self.device_combo.set(device_name))

            def refresh_devices(icon, item):
                self.root.after(0, self._refresh_devices_from_tray)

            devices = list(self.device_combo.cget("values") or [])
            current_device = self.device_combo.get()

            menu_items = [
                pystray.MenuItem(f"ClickNLoad Bridge v{CURRENT_VERSION}", None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Fenster anzeigen", lambda: self.root.after(0, self._show_window), default=True),
                pystray.Menu.SEPARATOR,
            ]

            # Geraete-Untermenue
            device_submenu_items = []
            if devices:
                for d in devices:
                    device_submenu_items.append(
                        pystray.MenuItem(d, on_device_selected,
                                         checked=lambda item, d=d: str(item) == current_device)
                    )
            device_submenu_items.append(pystray.Menu.SEPARATOR)
            device_submenu_items.append(
                pystray.MenuItem("Ger\u00e4te neu laden", refresh_devices)
            )
            device_menu = pystray.Menu(*device_submenu_items)
            menu_items.append(pystray.MenuItem("Ger\u00e4t", device_menu))

            menu_items.extend([
                pystray.MenuItem("Nach Updates suchen", lambda: self.check_for_update()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Beenden", self._on_exit),
            ])

            menu = pystray.Menu(*menu_items)
            icon = pystray.Icon("clicknload_bridge", icon_img,
                                "ClickNLoad Bridge", menu)
            self._tray_pystray = icon
            threading.Thread(target=icon.run, daemon=True).start()
        except Exception as e:
            log.warning(f"Systray Fehler: {e}")

    def _refresh_devices_from_tray(self):
        email = self.fields["myjd_email"].get().strip()
        pw = self.fields["myjd_password"].get().strip()
        if email and pw:
            threading.Thread(target=self._validate_and_fetch_devices, args=(email, pw), daemon=True).start()

    def check_for_update(self):
        threading.Thread(target=self._do_update_check, daemon=True).start()

    def _do_update_check(self):
        try:
            req = urllib.request.Request(RELEASES_API,
                                          headers={"User-Agent": "ClickNLoadBridge"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = resp.read()
                if data[:3] == b'\xef\xbb\xbf':
                    data = data[3:]
                releases = json.loads(data.decode("utf-8"))

            for rel in releases:
                if rel.get("draft") or rel.get("prerelease"):
                    continue
                tag = rel.get("tag_name", "")
                if not tag.startswith("v"):
                    continue
                remote = tag[1:]
                if _version_tuple(remote) > _version_tuple(CURRENT_VERSION):
                    exe_asset = None
                    for asset in rel.get("assets", []):
                        if asset["name"].endswith(".exe"):
                            exe_asset = asset
                            break
                    if exe_asset:
                        self._remote_exe_url = exe_asset["browser_download_url"]
                        self._remote_version = remote
                        self.root.after(0, lambda: self._show_update_dialog(remote))
                    else:
                        self.root.after(0, lambda v=remote: self._show_info(
                            "Update", f"Neue Version v{v} verf\u00fcgbar,\n"
                                      f"aber der Build ist noch nicht abgeschlossen.\n"
                                      f"Bitte später erneut versuchen."))
                    return

            self.root.after(0, lambda: self._show_info(
                "Update", f"Kein Update verf\u00fcgbar (v{CURRENT_VERSION})"))
        except Exception as e:
            self.root.after(0, lambda: self._show_info(
                "Update-Fehler", str(e)))

    def _show_update_dialog(self, version):
        if self._ask_yes_no(
                "Update verf\u00fcgbar",
                f"Neue Version v{version} verf\u00fcgbar.\n"
                f"Aktuell: v{CURRENT_VERSION}\n\n"
                "Herunterladen und installieren?"):
            self._download_and_install(version)

    def _show_info(self, title, message):
        """Infofenster im App-Design (Ersatz fuer messagebox.showinfo)."""
        self._show_dialog(title, message, [("OK", "ok", True)])

    def _ask_yes_no(self, title, message):
        """Ja/Nein-Abfrage im App-Design; True bei Ja."""
        return self._show_dialog(
            title, message,
            [("Nein", "no", False), ("Ja, installieren", "yes", True)]) == "yes"

    def _show_dialog(self, title, message, buttons):
        """Modaler Dialog im App-Design.

        Ersetzt die nativen messagebox-Dialoge: die haengen am Hauptfenster,
        das im Tray-Betrieb ausgeblendet ist – dort kommen Klicks auf die
        Knoepfe nicht zuverlaessig an. Ein eigenes Toplevel holt sich Fokus,
        Topmost und Grab selbst.
        buttons: Liste (Label, Rueckgabewert, primaer) von links nach rechts.
        """
        result = {"value": None}
        dlg = tk.Toplevel(self.root)
        dlg.withdraw()
        dlg.title(title)
        dlg.configure(bg=self.BG)
        dlg.resizable(False, False)
        dlg.attributes("-topmost", True)
        try:
            base = os.path.dirname(sys.argv[0]) if getattr(sys, 'frozen', False) else os.path.dirname(__file__)
            ico = os.path.join(base, "icon.ico")
            if os.path.exists(ico):
                dlg.iconbitmap(ico)
        except Exception:
            pass

        body = tk.Frame(dlg, bg=self.BG, padx=20, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(body, text=title, bg=self.BG, fg=self.ACCENT,
                 font=("Segoe UI", 12, "bold"), anchor="w",
                 justify="left").pack(fill="x")
        tk.Label(body, text=message, bg=self.BG, fg=self.FG,
                 font=("Segoe UI", 10), anchor="w", justify="left",
                 wraplength=400).pack(fill="x", pady=(10, 14))

        def choose(value):
            result["value"] = value
            dlg.destroy()

        btn_row = tk.Frame(body, bg=self.BG)
        btn_row.pack(fill="x")
        primary_btn = None
        for label, value, primary in reversed(buttons):
            b = tk.Button(btn_row, text=label,
                          command=lambda v=value: choose(v),
                          bg=self.ACCENT if primary else self.BG3,
                          fg=self.BG if primary else self.FG,
                          activebackground=self.BG4, activeforeground=self.FG,
                          font=("Segoe UI", 10, "bold" if primary else "normal"),
                          relief="flat", bd=0, padx=18, pady=6, cursor="hand2")
            b.pack(side="right", padx=(8, 0))
            if primary:
                primary_btn = b

        default_value = next((v for _, v, p in buttons if p), buttons[-1][1])
        cancel_value = next((v for _, v, p in buttons if not p), None)
        dlg.bind("<Return>", lambda e: choose(default_value))
        dlg.bind("<Escape>", lambda e: choose(cancel_value))
        dlg.protocol("WM_DELETE_WINDOW", lambda: choose(cancel_value))

        dlg.update_idletasks()
        w, h = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
        if self.root.winfo_viewable():
            x = self.root.winfo_rootx() + (self.root.winfo_width() - w) // 2
            y = self.root.winfo_rooty() + (self.root.winfo_height() - h) // 3
        else:
            x = (dlg.winfo_screenwidth() - w) // 2
            y = (dlg.winfo_screenheight() - h) // 2
        dlg.geometry(f"+{max(0, x)}+{max(0, y)}")

        dlg.deiconify()
        dlg.lift()
        dlg.focus_force()
        try:
            dlg.grab_set()
        except Exception:
            pass
        if primary_btn is not None:
            primary_btn.focus_set()
        self.root.wait_window(dlg)
        return result["value"]

    def _download_and_install(self, version):
        exe_url = getattr(self, '_remote_exe_url',
                          f"https://github.com/soendi/clicknload/releases/download/v{version}/ClickNLoadBridge_Setup.exe")
        tmp = os.path.join(tempfile.gettempdir(), "ClickNLoadBridge_Setup.exe")

        win = tk.Toplevel(self.root)
        win.title("Update")
        win.geometry("420x150")
        win.resizable(False, False)
        win.configure(bg="#193D43")
        win.attributes("-topmost", True)
        try:
            base = os.path.dirname(sys.argv[0]) if getattr(sys, 'frozen', False) else os.path.dirname(__file__)
            ico = os.path.join(base, "icon.ico")
            if os.path.exists(ico):
                win.iconbitmap(ico)
        except Exception:
            pass

        tk.Label(win, text=f"Update v{version} wird heruntergeladen...",
                 bg="#193D43", fg="#DDF1F6", font=("Segoe UI", 11, "bold")).pack(pady=(18, 8), padx=16, anchor="w")
        tk.Label(win, text="Bitte warten...", bg="#193D43", fg="#aaaaaa",
                 font=("Segoe UI", 9)).pack(padx=16, anchor="w")

        progress = ttk.Progressbar(win, length=380, mode="determinate")
        progress.pack(padx=16, pady=(4, 0))
        status_label = tk.Label(win, text="0 %", bg="#193D43", fg="#E6B002",
                                 font=("Segoe UI", 9))
        status_label.pack(padx=16, anchor="w")

        def do_download():
            try:
                req = urllib.request.Request(exe_url, headers={"User-Agent": "ClickNLoadBridge"})
                with urllib.request.urlopen(req, timeout=60) as resp:
                    total = int(resp.headers.get("Content-Length", 0))
                    downloaded = 0
                    chunk_size = 256 * 1024
                    with open(tmp, "wb") as f:
                        while True:
                            chunk = resp.read(chunk_size)
                            if not chunk:
                                break
                            f.write(chunk)
                            downloaded += len(chunk)
                            if total > 0:
                                pct = int(downloaded * 100 / total)
                                self.root.after(0, lambda p=pct: (
                                    progress.configure(value=p),
                                    status_label.config(text=f"{p}%  ({downloaded // 1024} KB / {total // 1024} KB)")
                                ))
                            else:
                                self.root.after(0, lambda d=downloaded: (
                                    status_label.config(text=f"{d // 1024} KB heruntergeladen")
                                ))
                self.root.after(0, lambda: self._launch_installer(tmp, version))
            except Exception as e:
                self.root.after(0, lambda: (
                    win.destroy(),
                    self._show_info("Fehler", f"Download fehlgeschlagen:\n{e}")
                ))

        threading.Thread(target=do_download, daemon=True).start()

    def _launch_installer(self, path, version):
        log.info(f"Starte Installation v{version}...")
        # Ohne PyInstaller-Umgebung starten: der Installer startet am Ende die neue
        # Version, die sonst unser _MEI-Verzeichnis erben wuerde (Bootloader-Fehler).
        env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI_")}
        subprocess.Popen([path, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
                         env=env)
        self.root.after(1000, self._on_exit)

    def show_toast(self, package_name, link_count, autostart_enabled=True):
        """Show a toast notification for a transferred package."""
        if not self.toast_var.get():
            log.info("Toast deaktiviert (toast_var=False)")
            return
        
        duration = int(self.dur_var.get()) if self.dur_var.get().isdigit() else 10
        
        # Paketname auf 65 Zeichen kürzen
        name_display = package_name[:65] + "..." if len(package_name) > 65 else package_name
        
        autostart_text = "Die Downloads starten automatisch." if autostart_enabled else "Die Downloads wurden dem Linkgrabber hinzugefügt."
        
        try:
            ToastManager.show_toast(
                root=self.root,
                title="ClickNLoad Bridge",
                line1=name_display,
                line2=f"{link_count} Link(s) wurden \u00fcbermittelt",
                line3=f"{autostart_text}",
                duration=duration,
                accent_color=self.ACCENT,
                bg_color=self.BG,
                fg_color=self.FG
            )
            log.info("Toast angezeigt")
        except Exception as e:
            log.error(f"Toast-Fehler: {e}", exc_info=True)

    def run(self):
        self.root.mainloop()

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

log = logging.getLogger("cnl")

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
    # Fallback: grÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬ÃƒÂ¢Ã¢â‚¬Å¾Ã‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¼ner Kreis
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
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
        handlers=[
            logging.FileHandler(os.path.join(os.path.dirname(__file__), "bridge.log"), encoding="utf-8"),
            logging.StreamHandler()
        ]
    )

def start_bridge_components(cfg):
    global config, myjd
    setup_logging()
    config = cfg
    from myjd import MyJDownloader
    myjd = MyJDownloader(cfg["myjd_email"], cfg["myjd_password"], cfg["myjd_device_name"])
    myjd.connect()
    myjd.list_devices()
    log.info("MyJDownloader verbunden")

    host = cfg.get("listen_host", "127.0.0.1")
    port = cfg.get("cnl_port", 9666)

    server = ThreadedHTTPServer((host, port), CNLHandler)
    log.info(f"HTTP-Server auf {host}:{port}")

    port80_server = None
    try:
        port80_server = ThreadedHTTPServer(("127.0.0.1", 80), CNLHandler)
        threading.Thread(target=port80_server.serve_forever, daemon=True).start()
        log.info("Zusaetzlicher Listener auf 127.0.0.1:80")
    except Exception as e:
        log.debug(f"Port 80 nicht verfuegbar: {e}")

    return server

class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True

class CNLHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log.debug(f"HTTP: {fmt % args}")

    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        raw = self.rfile.read(length).decode('utf-8', errors='ignore')
        log.debug(f"POST {self.path} len={length} data={raw[:200]}")

        try:
            cnl_paths = ('/cnl2', '/cnl', '/addurl', '/')
            if self.path in cnl_paths:
                self.handle_cnl2(raw)
            elif self.path == '/dlc':
                self.handle_dlc(raw)
            elif self.path == '/api/links':
                self.handle_api_links(raw)
            else:
                log.debug(f"Unbekannter POST-Pfad: {self.path}")
                self.send_response(404)
                self.end_headers()
        except Exception as e:
            log.error(f"Handler-Fehler: {e}")
            self.send_response(500)
            self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        if 'url' in qs or 'urls' in qs:
            log.debug(f"GET mit URL-Parametern: {self.path}")
            raw = urllib.parse.urlencode(
                {k: v[0] if len(v) == 1 else v
                 for k, v in qs.items()},
                doseq=True)
            self.handle_cnl2(raw)
            return
        if self.path == '/health':
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
        else:
            log.debug(f"Unbekannter GET: {self.path}")
            self.send_response(404)
            self.end_headers()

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
            self.send_response(400)
            self.end_headers()
            return

        log.info(f"CNL2: {len(urls)} URLs")
        result = myjd.add_links(urls, autostart=config.get("autostart_downloads", True))
        log.info(f"Linkgrabber Job: {result.get('id')}")

        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps({"status": "ok", "count": len(urls)}).encode())

    def handle_dlc(self, raw):
        dlc_content = raw
        if raw.startswith('dlc='):
            dlc_content = urllib.parse.unquote(raw[4:])
        log.info(f"DLC empfangen ({len(dlc_content)} Bytes)")
        result, packages = myjd.add_dlc(dlc_content, autostart=config.get("autostart_downloads", True))
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps({"status": "ok", "packages": packages}).encode())

    def handle_api_links(self, raw):
        try:
            data = json.loads(raw)
            urls = data.get("links", [])
            if not urls:
                self.send_response(400)
                self.end_headers()
                return
        except Exception:
            self.send_response(400)
            self.end_headers()
            return

        result = myjd.add_links(urls, autostart=config.get("autostart_downloads", True))
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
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
        format="%(asctime)s [%(levelname)s] %(message)s",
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
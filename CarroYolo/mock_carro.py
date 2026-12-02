"""Carro FALSO con panel web en vivo. Imita la ESP32-CAM final (v5 con PWM).

  python mock_carro.py
  python mock_carro.py --img foto.png
  python mock_carro.py --video video.mp4
  python mock_carro.py --puerto 8080 --puerto-stream 8081

Endpoints:
  Puerto 80:  /status, /cmd?d=, /capture, /test, /flip, /speed,
              /estado (JSON), /eventos (SSE), /panel_estado, /  (panel HTML)
  Puerto 81:  /stream  (MJPEG)

Teclas en la ventana de preview: q = salir

CAMBIOS vs. la versión anterior (latencia):
  - UN solo hilo lee la cámara/video y guarda el último frame; stream, /capture y preview
    solo copian ese frame (antes 3 hilos hacían cap.read() a la vez y se robaban frames).
  - cap.read() ya no se hace con el lock global agarrado (frenaba física, /cmd y failsafe).
  - HTTP/1.1 keep-alive en el servidor de comandos (requests reutiliza la conexión).
  - El preview tiene sleep (antes giraba sin freno).
  - Usa http://127.0.0.1 en vez de localhost en --url (en Windows localhost tarda ~1s por IPv6).
"""
import argparse, threading, time, json, queue, math
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import cv2

# ===== Configuración =====
ap = argparse.ArgumentParser()
ap.add_argument("--img", help="imagen fija en vez de webcam")
ap.add_argument("--video", help="video en loop en vez de webcam")
ap.add_argument("--cam", type=int, default=0)
ap.add_argument("--puerto", type=int, default=80)
ap.add_argument("--puerto-stream", type=int, default=81)
ap.add_argument("--ancho", type=int, default=320)
ap.add_argument("--alto", type=int, default=240)
ap.add_argument("--no-ventana", action="store_true")
a = ap.parse_args()

# ===== Fuente de video =====
if a.img:
    fija = cv2.imread(a.img)
    if fija is None: raise SystemExit(f"No se pudo leer {a.img}")
    cap = None
elif a.video:
    cap = cv2.VideoCapture(a.video); fija = None
    if not cap.isOpened(): raise SystemExit(f"No se pudo abrir {a.video}")
else:
    cap = cv2.VideoCapture(a.cam); fija = None
    if not cap.isOpened(): raise SystemExit(f"No se pudo abrir webcam {a.cam}")

lock = threading.Lock()
estado = {
    "cmd": "S", "t": time.time(), "vel": 255,
    "vflip": 0, "hmirror": 0,
    "x": 400.0, "y": 250.0, "ang": 0.0,
    "estado_logico": "ESPERA",   # ESPERA / AVANZA / GIRO / STOP / PERSONA
}
NOMBRE = {"S": "ALTO", "F": "ADELANTE", "B": "ATRÁS", "L": "GIRA IZQUIERDA", "R": "GIRA DERECHA"}

# ===== SSE =====
sse_clientes = []
sse_lock = threading.Lock()

def emitir(evento, datos=None):
    msg = {"evento": evento, "t": time.time(), **(datos or {})}
    with sse_lock:
        for q in sse_clientes:
            try: q.put_nowait(msg)
            except queue.Full: pass

# ===== Física del carrito simulado =====
def fisica():
    dt = 1/30
    while True:
        with lock:
            cmd = estado["cmd"]
            vel = estado["vel"] / 255.0
        V = 80 * vel
        Wr = 2.0 * vel
        if   cmd == "F": dx, dy, da = V, 0, 0
        elif cmd == "B": dx, dy, da = -V*0.7, 0, 0
        elif cmd == "L": dx, dy, da = 0, 0, -Wr
        elif cmd == "R": dx, dy, da = 0, 0, Wr
        else:            dx, dy, da = 0, 0, 0
        with lock:
            ang = estado["ang"] + da * dt
            x = estado["x"] + (dx * math.cos(ang) - dy * math.sin(ang)) * dt
            y = estado["y"] + (dx * math.sin(ang) + dy * math.cos(ang)) * dt
            if x < -50: x = 850
            if x > 850: x = -50
            if y < -50: y = 550
            if y > 550: y = -50
            estado["x"], estado["y"], estado["ang"] = x, y, ang
        time.sleep(dt)

threading.Thread(target=fisica, daemon=True).start()

# ===== Captura: UN solo hilo lee la fuente y guarda el último frame =====
ultimo_frame = None
frame_lock = threading.Lock()

def captura():
    global ultimo_frame
    fps_video = 30.0
    if a.video:
        v = cap.get(cv2.CAP_PROP_FPS)
        if v and v > 1: fps_video = v
    while True:
        if fija is not None:
            f = fija.copy()
            time.sleep(1/30)
        else:
            ok, f = cap.read()                       # fuera de cualquier lock
            if not ok or f is None:
                if a.video: cap.set(cv2.CAP_PROP_POS_FRAMES, 0)   # loop del video
                time.sleep(0.01)
                continue
            if a.video:
                time.sleep(1 / fps_video)            # sin esto el video corre a toda velocidad
        with frame_lock:
            ultimo_frame = f

threading.Thread(target=captura, daemon=True).start()

def leer_frame():
    with frame_lock:
        f = None if ultimo_frame is None else ultimo_frame.copy()
    if f is None: return None
    with lock:
        vflip, hmirror = estado["vflip"], estado["hmirror"]
    if vflip and hmirror: f = cv2.rotate(f, cv2.ROTATE_180)
    elif vflip: f = cv2.flip(f, 0)
    elif hmirror: f = cv2.flip(f, 1)
    return cv2.resize(f, (a.ancho, a.alto))

def jpeg_bytes():
    f = leer_frame()
    if f is None: return None
    ok, buf = cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return buf.tobytes() if ok else None

# ===== Servidor comandos (puerto 80) =====
class HComandos(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"      # keep-alive: requests reutiliza la conexión

    def log_message(self, *args): pass

    def responder(self, cuerpo, tipo="text/plain", codigo=200):
        if isinstance(cuerpo, str): cuerpo = cuerpo.encode()
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)

        if u.path == "/status":
            self.responder(f"ok vel={estado['vel']}")

        elif u.path == "/cmd":
            d = q.get("d", ["S"])[0][:1].upper()
            if d not in ("F","B","L","R","S"): d = "S"
            with lock:
                cambio = d != estado["cmd"]
                estado["cmd"] = d; estado["t"] = time.time()
            if cambio:
                print(f"[carro] {NOMBRE[d]}")
                emitir("cmd", {"cmd": d, "nombre": NOMBRE[d]})
            self.responder(b"ok")

        elif u.path == "/capture":
            jpg = jpeg_bytes()
            if jpg is None: self.responder("sin imagen", codigo=500)
            else: self.responder(jpg, "image/jpeg")

        elif u.path == "/test":
            for c, nombre in [("L","GIRA IZQUIERDA"),("R","GIRA DERECHA"),("B","ATRÁS"),("S","ALTO")]:
                with lock:
                    estado["cmd"] = c; estado["t"] = time.time()
                print(f"[carro] TEST {nombre}")
                emitir("cmd", {"cmd": c, "nombre": nombre, "test": True})
                time.sleep(1)
            self.responder("test ok")

        elif u.path == "/flip":
            v = q.get("v", ["0"])[0]
            with lock:
                estado["vflip"] = estado["hmirror"] = 1 if v == "1" else 0
            print(f"[carro] flip={v}")
            self.responder(b"ok")

        elif u.path == "/speed":
            p = max(0, min(255, int(q.get("p", ["255"])[0])))
            with lock: estado["vel"] = p
            print(f"[carro] velocidad={p}")
            emitir("speed", {"vel": p})
            self.responder(f"ok vel={p}")

        elif u.path == "/panel_estado":
            # el analizador manda aquí su estado lógico
            e = q.get("e", [""])[0]; c = q.get("c", [""])[0]
            if e in ("STOP", "PERSONA", "ESPERA"):
                c = "S"
            elif e == "AVANZA":
                c = "F"
            elif e == "IZQUIERDA":
                c = "L"
            elif e == "DERECHA":
                c = "R"
            elif e == "GIRO" and c in ("L", "R"):
                pass
            else:
                c = "S"
            with lock:
                cambio = c != estado["cmd"]
                estado["estado_logico"] = e
                estado["cmd"] = c
                estado["t"] = time.time()
            if cambio:
                emitir("cmd", {"cmd": c, "nombre": NOMBRE[c]})
            emitir("panel", {"estado_logico": e, "cmd": c})
            self.responder(b"ok")

        elif u.path == "/estado":
            with lock:
                snap = {k: estado[k] for k in ("cmd","vel","x","y","ang","estado_logico")}
            self.responder(json.dumps(snap), "application/json")

        elif u.path == "/eventos":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            q2 = queue.Queue(maxsize=100)
            with sse_lock: sse_clientes.append(q2)
            try:
                with lock:
                    init = {k: estado[k] for k in ("cmd","vel","x","y","ang","estado_logico")}
                self.wfile.write(f"data: {json.dumps({'evento':'init', **init})}\n\n".encode())
                self.wfile.flush()
                while True:
                    try: msg = q2.get(timeout=10)
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n"); self.wfile.flush(); continue
                    self.wfile.write(f"data: {json.dumps(msg)}\n\n".encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            finally:
                with sse_lock:
                    if q2 in sse_clientes: sse_clientes.remove(q2)

        elif u.path == "/" or u.path == "/panel":
            try:
                with open(Path(__file__).with_name("panel.html"), "rb") as f: html = f.read()
                self.responder(html, "text/html")
            except FileNotFoundError:
                self.responder("Falta panel.html en el mismo directorio que mock_carro.py", codigo=404)

        else:
            self.responder("404", codigo=404)

# ===== Stream MJPEG (puerto 81) =====
BOUNDARY = "123456789000000000000987654321"
class HStream(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_GET(self):
        if urlparse(self.path).path != "/stream":
            self.send_error(404); return
        self.send_response(200)
        self.send_header("Content-Type", f"multipart/x-mixed-replace;boundary={BOUNDARY}")
        self.send_header("Cache-Control", "no-cache"); self.end_headers()
        try:
            while True:
                t0 = time.time()
                jpg = jpeg_bytes()
                if jpg is None: time.sleep(0.05); continue
                self.wfile.write(f"\r\n--{BOUNDARY}\r\n".encode())
                self.wfile.write(f"Content-Type: image/jpeg\r\nContent-Length: {len(jpg)}\r\n\r\n".encode())
                self.wfile.write(jpg)
                # mantiene ~15 fps descontando lo que ya tardó codificar/enviar
                time.sleep(max(0.0, 1/15 - (time.time() - t0)))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass

# ===== Failsafe =====
def failsafe():
    while True:
        with lock:
            if estado["cmd"] != "S" and time.time() - estado["t"] > 3.0:
                estado["cmd"] = "S"
                print("[carro] failsafe -> ALTO")
                emitir("cmd", {"cmd": "S", "nombre": "ALTO", "failsafe": True})
        time.sleep(0.05)

# ===== Preview =====
def preview():
    if a.no_ventana: return
    while True:
        f = leer_frame()
        if f is None: time.sleep(0.05); continue
        with lock:
            txt = f"{NOMBRE[estado['cmd']]} | vel={estado['vel']}"
        cv2.putText(f, txt, (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0,255,255), 2)
        cv2.imshow("Mock carro (q = salir)", f)
        if cv2.waitKey(33) & 0xFF == ord("q"): break      # ~30 fps máx
    cv2.destroyAllWindows()

# ===== Arranque =====
threading.Thread(target=failsafe, daemon=True).start()
threading.Thread(target=preview, daemon=True).start()
threading.Thread(target=lambda: ThreadingHTTPServer(("", a.puerto_stream), HStream).serve_forever(), daemon=True).start()

print(f"[mock] panel:  http://127.0.0.1:{a.puerto}/")
print(f"[mock] stream: http://127.0.0.1:{a.puerto_stream}/stream")
print(f"[mock] estado: http://127.0.0.1:{a.puerto}/estado")
print(f"[mock] eventos:http://127.0.0.1:{a.puerto}/eventos  (SSE)")
print(f"[mock] analizador: --url http://127.0.0.1" + (f" --puerto-stream {a.puerto_stream}" if a.puerto_stream != 81 else ""))
try:
    ThreadingHTTPServer(("", a.puerto), HComandos).serve_forever()
except KeyboardInterrupt:
    pass
finally:
    if cap is not None: cap.release()
    cv2.destroyAllWindows()
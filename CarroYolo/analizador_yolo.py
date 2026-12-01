"""Analizador YOLOv8 para el carro ESP32-CAM (corre en la laptop).

Lógica:
  1. Al inicio el carro está QUIETO esperando la señal "avanzar".
  2. Ve "avanzar"        -> arranca y sigue de frente.
  3. Ve "giro_derecha"   -> gira ~90° a la derecha y sigue de frente.
  4. Ve "giro_izquierda" -> gira ~90° a la izquierda y sigue de frente.
  5. Ve "stop"           -> se detiene, espera STOP_T (5s) y avanza solo otra vez.
  6. Ve "persona"        -> se detiene y NO avanza hasta que la persona desaparezca.

NUEVO: cooldown de 3s por señal. Puedes procesar la MISMA señal dos veces seguidas
(ej: dos giro_derecha = 180°), pero no se re-detecta hasta que pasen COOLDOWN_SENAL
segundos desde la última vez que se procesó esa señal.

NUEVO 2: el firmware del ESP32 puede tener rutas distintas a /cmd?d=S/F/R/L.
Se puede configurar con --cmd-fmt y --map:
  --cmd-fmt "/cmd?d={c}&vel=255"    (F/S/R/L van en {c})
  --cmd-fmt "/{c}" --map "F=forward,S=stop,R=right,L=left"
  --cmd-fmt "/?d={c}"

Uso:
  python analizador_yolo.py --model runs/carro/weights/best.pt --url http://IP_CARRO
  python analizador_yolo.py --model runs/carro/weights/best.pt --url http://IP_CARRO --rot180
  python analizador_yolo.py --model runs/carro/weights/best.pt --url http://IP_CARRO --conf 0.3
  python analizador_yolo.py --model runs/carro/weights/best.pt --url http://IP_CARRO --cooldown 3.0
  python analizador_yolo.py --model runs/carro/weights/best.pt --url http://IP_CARRO --cmd-fmt "/cmd?d={c}&vel=255"

Teclas: g = iniciar/pausar · ESPACIO = paro de emergencia · q = salir
"""
import argparse, time, threading
from urllib.parse import urlparse
from collections import Counter, deque
import cv2, numpy as np, requests, torch
from ultralytics import YOLO
from envio_api import enviador          # <-- enviador global de envio_api.py
from camara_stream import CamaraStream

ALIAS = {"avanzar": "avanzar", "recto": "avanzar", "adelante": "avanzar", "continuar": "avanzar",
         "stopsign": "stop", "stop": "stop", "alto": "stop",
         "person": "persona", "persona": "persona", "peaton": "persona", "muneco": "persona",
         "giroderecha": "derecha", "derecha": "derecha", "turnright": "derecha", "right": "derecha",
         "giroizquierda": "izquierda", "izquierda": "izquierda", "turnleft": "izquierda", "left": "izquierda"}
PRIORIDAD = {"persona": 0, "stop": 1, "derecha": 2, "izquierda": 2, "avanzar": 3}
# Altura mínima del objeto (fracción de la altura de la imagen) para reaccionar = "ya está cerca"
CERCA = {"stop": 0.60, "persona": 0.70, "derecha": 0.60, "izquierda": 0.60, "avanzar": 0.60}

STOP_T      = 5.0     # segundos detenido en un alto (antes de seguir solo)
TURN_T      = 1.2    # segundos de giro para ~90° (CALIBRAR en el piso)
PERSONA_LIBRE = 1.0   # segundos sin persona antes de reanudar

# ===== NUEVO: cooldown por señal =====
COOLDOWN_SENAL = 3.0

# Cooldown de estado: tras un giro/alto, ignorar cualquier giro/alto durante este tiempo
COOL_STOP   = 8.0
COOL_TURN   = 5.0

CMD_GIRO    = {"derecha": "R", "izquierda": "L"}
COOL_AVANZAR = 6.0    # solo para la API
T_CAPTURE   = 10.0    # ===== NUEVO: 10 s (antes 4.0) =====
T_CMD       = 10.0    # ===== NUEVO: 10 s (antes 3.0) =====

TIPO_API = {"stop": "alto", "derecha": "derecha", "izquierda": "izquierda", "avanzar": "avanzar"}
SENAL_ARCHIVO = {"stop": "senales/stop.png", "derecha": "senales/giro_derecha.png",
                 "izquierda": "senales/giro_izquierda.png", "avanzar": "senales/avanzar.png"}

# ===== NUEVO: cada cuánto mandar el resumen max/min de tiempos =====
INTERVALO_TIEMPOS = 30.0


def clase(n):
    return ALIAS.get(n.lower().replace(" ", "").replace("_", "").replace("-", ""))


def confianza_de(votos, nombre):
    v = [c for n, c in votos if n == nombre]
    return sum(v) / len(v) if v else 0.0


class AcumuladorTiempos:
    """Acumula latencias y tiempos de avance/detener; manda max/min cada INTERVALO_TIEMPOS.
    No toca los campos: llama a enviador.tiempos(av_max, av_min, de_max, de_min, lat)."""
    def __init__(self):
        self.lat, self.avance, self.detener = [], [], []
        self.ultimo_envio = time.time()

    def reg_latencia(self, ms): self.lat.append(ms)
    def reg_avance(self, ms):   self.avance.append(ms)
    def reg_detener(self, ms):  self.detener.append(ms)

    def volcar(self, forzar=False):
        ahora = time.time()
        if not forzar and (ahora - self.ultimo_envio) < INTERVALO_TIEMPOS:
            return
        if not (self.lat or self.avance or self.detener):
            self.ultimo_envio = ahora
            return
        av_max = max(self.avance) if self.avance else 0.0
        av_min = min(self.avance) if self.avance else 0.0
        de_max = max(self.detener) if self.detener else 0.0
        de_min = min(self.detener) if self.detener else 0.0
        lat_prom = sum(self.lat) / len(self.lat) if self.lat else 0.0
        enviador.tiempos(av_max, av_min, de_max, de_min, lat_prom)
        self.lat.clear(); self.avance.clear(); self.detener.clear()
        self.ultimo_envio = ahora


class EnviadorCmd:
    """Manda el ultimo comando a la ESP32 en un hilo aparte.
    El loop de vision NUNCA espera a la red: solo hace env.set(cmd).
      - si el comando cambia -> se manda de inmediato
      - si no cambia          -> se re-manda cada HEARTBEAT s (failsafe del carro = 3 s)

    ===== NUEVO: cmd_fmt y mapa permiten adaptar la URL al firmware real =====
      cmd_fmt = "/cmd?d={c}"        -> GET /cmd?d=F
      cmd_fmt = "/cmd?d={c}&vel=255"-> GET /cmd?d=F&vel=255
      cmd_fmt = "/{c}" + mapa      -> GET /forward
    """
    def __init__(self, url, heartbeat=0.5, cmd_fmt="/cmd?d={c}", mapa=None):
        self.url, self.heartbeat = url, heartbeat
        self.cmd_fmt = cmd_fmt
        self.mapa = mapa or {}
        self.cmd, self.ok, self.parar = "S", True, False
        self.ev = threading.Event()
        self.ses = requests.Session()
        self.hilo = threading.Thread(target=self._run, daemon=True)
        self.hilo.start()

    def _url_de(self, c):
        palabra = self.mapa.get(c, c)
        return self.url + self.cmd_fmt.format(c=palabra)

    def set(self, c):
        if c != self.cmd:
            self.cmd = c
            self.ev.set()

    def _run(self):
        while not self.parar:
            self.ev.wait(self.heartbeat)
            self.ev.clear()
            c = self.cmd
            try:
                self.ses.get(self._url_de(c), timeout=T_CMD)
                self.ok = True
            except requests.RequestException as e:
                if self.ok:
                    print(f"[ERROR] cmd {c} ({self._url_de(c)}): {type(e).__name__}: {e}")
                self.ok = False

    def cerrar(self):
        self.parar = True
        self.ev.set()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="yolov8n.pt")
    ap.add_argument("--url", help="http://IP_DEL_CARRO")
    ap.add_argument("--cam", type=int, default=0)
    ap.add_argument("--conf", type=float, default=0.5)
    ap.add_argument("--imgsz", type=int, default=320)
    ap.add_argument("--rot180", action="store_true", help="si la cámara va montada al revés")
    ap.add_argument("--no-flip", action="store_true", help="no voltear la imagen del carro")
    ap.add_argument("--swap-giros", action="store_true",
                    help="intercambia derecha<->izquierda (si el modelo las detecta al revés)")
    ap.add_argument("--sin-stream", action="store_true",
                    help="pedir cada foto con /capture en vez de usar /stream")
    ap.add_argument("--puerto-stream", type=int, default=81)
    ap.add_argument("--cooldown", type=float, default=COOLDOWN_SENAL,
                    help="segundos entre dos procesamientos de la MISMA señal (default 3.0)")
    ap.add_argument("--api", action="store_true")
    # ===== NUEVO: plantilla de URL de comando y mapeo =====
    ap.add_argument("--cmd-fmt", default="/cmd?d={c}",
                    help="plantilla de URL para comandos. {c}=comando (S/F/R/L). "
                         "Ej: '/cmd?d={c}&vel=255' o '/{c}'")
    ap.add_argument("--map", default="F=forward,S=stop,R=right,L=left",
                    help="mapeo comando->palabra para plantillas tipo '/{c}'. "
                         "Ej: 'F=adelante,S=alto,R=derecha,L=izquierda'")
    a = ap.parse_args()

    if a.url:
        a.url = a.url.rstrip("/")

    dev = 0 if torch.cuda.is_available() else "cpu"
    model = YOLO(a.model)
    print("Modelo:", a.model, "| clases:", list(model.names.values()), "| dispositivo:", dev)
    print(f"STOP_T={STOP_T}s | TURN_T={TURN_T}s | PERSONA_LIBRE={PERSONA_LIBRE}s | COOLDOWN_SENAL={a.cooldown}s")
    print(f"[INFO] cmd_fmt={a.cmd_fmt!r} | map={a.map!r}")
    ses = requests.Session()

    # ===== NUEVO: probar /status pero NO abortar si no existe =====
    if a.url:
        try:
            r = ses.get(a.url + "/status", timeout=T_CMD)
            print(f"[INFO] /status -> {r.status_code} {r.text[:80]!r}")
        except requests.RequestException as e:
            print(f"[WARN] /status no respondió ({type(e).__name__}: {e}).")
            try:
                r = ses.get(a.url + "/", timeout=T_CMD)
                print(f"[INFO] / -> {r.status_code} {r.text[:80]!r}")
            except requests.RequestException as e2:
                print(f"[WARN] / tampoco respondió ({type(e2).__name__}: {e2}). Continúo igual.")

    stream = None
    if a.url and not a.sin_stream:
        u = urlparse(a.url)
        stream = CamaraStream(f"{u.scheme}://{u.hostname}:{a.puerto_stream}/stream")
        print("[INFO] usando stream:", stream.url)

    tiempos = AcumuladorTiempos() if a.api else None
    if a.api:
        print("[INFO] Envío a la API activado (enviador global de envio_api.py)")

    def registrar(nombre, votos):
        # firma real: enviador.decision(tipo, senaleticas, confianza)
        if a.api and nombre in TIPO_API:
            enviador.decision(TIPO_API[nombre], SENAL_ARCHIVO[nombre], confianza_de(votos, nombre))

    cap = None if a.url else cv2.VideoCapture(a.cam)

    VOTOS_N, VOTOS_MIN = 3, 2
    votos = deque(maxlen=VOTOS_N)
    corriendo = False
    estado = "ESPERA"
    giro, hasta = None, 0.0
    cool_stop = cool_turn = 0.0
    libre_desde, ultimo, t_prev, fps = None, None, time.time(), 0.0
    cool_avanzar = 0.0
    prev_top, top_desde, avance_desde = None, 0.0, None

    # ===== NUEVO: parsear el mapa y pasarlo al EnviadorCmd =====
    mapa = dict(p.split("=", 1) for p in a.map.split(",") if "=" in p)
    env = EnviadorCmd(a.url, cmd_fmt=a.cmd_fmt, mapa=mapa) if a.url else None

    ultima_vez = {k: 0.0 for k in ["avanzar", "stop", "derecha", "izquierda", "persona"]}

    def puede_procesar(senal, ahora):
        return (ahora - ultima_vez[senal]) >= a.cooldown

    def marcar_procesada(senal, ahora):
        ultima_vez[senal] = ahora

    while True:
        t_ini = time.time()
        if a.url and stream:
            frame = stream.leer(timeout=T_CAPTURE)
            if frame is None:
                print(f"[ERROR] el stream no entrega imagen ({stream.ultimo_error or 'sin datos'})")
                continue
        elif a.url:
            try:
                r = ses.get(a.url + "/capture", timeout=T_CAPTURE)
                if r.status_code != 200:
                    print(f"[ERROR] /capture -> HTTP {r.status_code}"); time.sleep(0.5); continue
                frame = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
                if frame is None:
                    print(f"[ERROR] JPEG inválido"); continue
            except requests.RequestException as e:
                print(f"[ERROR] /capture: {type(e).__name__}: {e}"); time.sleep(0.5); continue
        else:
            ok, frame = cap.read()
            if not ok: break
        if frame is None: continue
        t_cap = time.time()
        if a.rot180: frame = cv2.rotate(frame, cv2.ROTATE_180)
        if a.url and not a.no_flip:
            frame = cv2.flip(frame, 1)

        res = model.predict(frame, conf=a.conf, imgsz=a.imgsz, device=dev, verbose=False)[0]
        H = frame.shape[0]
        cand = []
        for b in res.boxes:
            n = clase(model.names[int(b.cls)])
            if not n: continue
            if a.swap_giros: n = {"derecha": "izquierda", "izquierda": "derecha"}.get(n, n)
            x1, y1, x2, y2 = b.xyxy[0].tolist()
            h = (y2 - y1) / H
            if h >= CERCA[n]:
                cand.append((PRIORIDAD[n], -h, n, float(b.conf[0])))
        mejor = min(cand) if cand else None
        top, top_conf = (mejor[2], mejor[3]) if mejor else (None, 0.0)
        votos.append((top, top_conf))
        conf = next((k for k, v in Counter(n for n, _ in votos).items() if k and v >= VOTOS_MIN), None)
        ahora = time.time()
        if top != prev_top: prev_top, top_desde = top, t_cap

        cmd = "S"
        if not corriendo:
            cmd = "S"

        elif estado == "ESPERA":
            cmd = "S"
            if conf == "avanzar" and puede_procesar("avanzar", ahora):
                estado = "AVANZA"
                marcar_procesada("avanzar", ahora)
                registrar("avanzar", votos); votos.clear()

        elif estado == "GIRO":
            cmd = giro
            if ahora >= hasta:
                estado, cool_turn = "AVANZA", ahora + COOL_TURN
                votos.clear(); cmd = "F"

        elif estado == "STOP":
            cmd = "S"
            if ahora >= hasta:
                estado, cool_stop = "AVANZA", ahora + COOL_STOP
                votos.clear()

        elif estado == "PERSONA":
            cmd = "S"
            if conf != "persona":
                libre_desde = libre_desde or ahora
                if ahora - libre_desde >= PERSONA_LIBRE:
                    estado = "AVANZA"; votos.clear()
            else:
                libre_desde = None

        else:  # AVANZA
            cmd = "F"
            if conf == "persona":
                if puede_procesar("persona", ahora):
                    estado, libre_desde, cmd = "PERSONA", None, "S"
                    marcar_procesada("persona", ahora)
                    votos.clear()
            elif conf == "stop" and ahora >= cool_stop and puede_procesar("stop", ahora):
                estado, hasta, cmd = "STOP", ahora + STOP_T, "S"
                marcar_procesada("stop", ahora)
                registrar("stop", votos); votos.clear()
            elif conf in CMD_GIRO and ahora >= cool_turn and puede_procesar(conf, ahora):
                registrar(conf, votos)
                estado, giro, hasta = "GIRO", CMD_GIRO[conf], ahora + TURN_T
                marcar_procesada(conf, ahora)
                cmd = giro; votos.clear()
            elif conf == "avanzar" and ahora >= cool_avanzar and puede_procesar("avanzar", ahora):
                registrar("avanzar", votos)
                marcar_procesada("avanzar", ahora)
                cool_avanzar = ahora + COOL_AVANZAR

        desea_avanzar = corriendo and estado == "AVANZA"
        if desea_avanzar and avance_desde is None: avance_desde = ahora
        if not desea_avanzar: avance_desde = None

        entregado = True
        if env:
            env.set(cmd)
            entregado = env.ok
        t_cmd = time.time()

        if tiempos and entregado:
            tiempos.reg_latencia((t_cmd - t_ini) * 1000)
            if cmd == "S" and ultimo != "S" and estado in ("STOP", "PERSONA"):
                tiempos.reg_detener((t_cmd - top_desde) * 1000)
            if cmd == "F" and ultimo != "F" and avance_desde is not None:
                tiempos.reg_avance((t_cmd - avance_desde) * 1000)
                avance_desde = None
            tiempos.volcar()

        if cmd != ultimo:
            print(f"Comando: {cmd} | estado: {estado} | detección: {conf}"); ultimo = cmd

        fps = 0.9 * fps + 0.1 / max(1e-3, ahora - t_prev); t_prev = ahora
        vis = res.plot()
        txt = f"{'EN MARCHA' if corriendo else 'PAUSADO (g = iniciar)'} | {estado} | cmd {cmd} | {fps:.0f} fps"
        if stream: txt += f" (cámara {stream.fps:.0f})"
        cv2.putText(vis, txt, (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 2)
        cv2.imshow("YOLOv8 carro (g iniciar, espacio paro, q salir)", vis)
        k = cv2.waitKey(1) & 0xFF
        if k == ord("q"): break
        if k == ord("g"):
            corriendo = not corriendo
            if not corriendo: estado = "ESPERA"; votos.clear()
        if k == 32:
            corriendo = False; estado = "ESPERA"; votos.clear()

    if env: env.cerrar()
    if a.url:
        try:
            url_stop = env._url_de("S") if env else (a.url + a.cmd_fmt.format(c="S"))
            ses.get(url_stop, timeout=T_CMD)
        except requests.RequestException: pass
    cv2.destroyAllWindows()
    if stream: stream.cerrar()
    if tiempos: tiempos.volcar(forzar=True)   # último volcado antes de salir


if __name__ == "__main__":
    main()
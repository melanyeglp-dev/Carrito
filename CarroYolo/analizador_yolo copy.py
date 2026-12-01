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

Uso:
  python analizador_yolo.py --model runs/carro/weights/best.pt --url http://IP_CARRO
  python analizador_yolo.py --model runs/carro/weights/best.pt --url http://IP_CARRO --rot180
  python analizador_yolo.py --model runs/carro/weights/best.pt --url http://IP_CARRO --conf 0.3
  python analizador_yolo.py --model runs/carro/weights/best.pt --url http://IP_CARRO --cooldown 3.0

Teclas: g = iniciar/pausar · ESPACIO = paro de emergencia · q = salir
"""
import argparse, time
from urllib.parse import urlparse
from collections import Counter, deque
import cv2, numpy as np, requests, torch
from ultralytics import YOLO
from envio_api import ClienteAPI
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
# Segundos mínimos entre dos procesamientos de la MISMA señal.
# Con 3.0s puedes procesar dos giro_derecha seguidos (180° total) si la señal
# desaparece y reaparece, o si pasas la señal por delante dos veces.
COOLDOWN_SENAL = 2.0

# Cooldown de estado: tras un giro/alto, ignorar cualquier giro/alto durante este tiempo
COOL_STOP   = 5.0
COOL_TURN   = 2.0

CMD_GIRO    = {"derecha": "R", "izquierda": "L"}
COOL_AVANZAR = 6.0    # solo para la API
T_CAPTURE   = 4.0
T_CMD       = 3.0

TIPO_API = {"stop": "alto", "derecha": "derecha", "izquierda": "izquierda", "avanzar": "avanzar"}
SENAL_ARCHIVO = {"stop": "senales/stop.png", "derecha": "senales/giro_derecha.png",
                 "izquierda": "senales/giro_izquierda.png", "avanzar": "senales/avanzar.png"}


def clase(n):
    return ALIAS.get(n.lower().replace(" ", "").replace("_", "").replace("-", ""))


def confianza_de(votos, nombre):
    v = [c for n, c in votos if n == nombre]
    return sum(v) / len(v) if v else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="yolov8n.pt")
    ap.add_argument("--url", help="http://IP_DEL_CARRO")
    ap.add_argument("--cam", type=int, default=0)
    ap.add_argument("--conf", type=float, default=0.5)
    ap.add_argument("--imgsz", type=int, default=640)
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
    ap.add_argument("--api-intervalo", type=float, default=60.0)
    a = ap.parse_args()

    if a.url:
        a.url = a.url.rstrip("/")

    dev = 0 if torch.cuda.is_available() else "cpu"
    model = YOLO(a.model)
    print("Modelo:", a.model, "| clases:", list(model.names.values()), "| dispositivo:", dev)
    print(f"STOP_T={STOP_T}s | TURN_T={TURN_T}s | PERSONA_LIBRE={PERSONA_LIBRE}s | COOLDOWN_SENAL={a.cooldown}s")
    ses = requests.Session()

    if a.url:
        try:
            r = ses.get(a.url + "/status", timeout=3)
            print(f"[INFO] /status -> {r.status_code} {r.text!r}")
        except requests.RequestException as e:
            print(f"[ERROR] No se alcanza el carro en {a.url}: {type(e).__name__}: {e}")
            return

    stream = None
    if a.url and not a.sin_stream:
        u = urlparse(a.url)
        stream = CamaraStream(f"{u.scheme}://{u.hostname}:{a.puerto_stream}/stream")
        print("[INFO] usando stream:", stream.url)

    api = ClienteAPI(intervalo_tiempos=a.api_intervalo) if a.api else None
    if api:
        print("Envío a la API activado:", api.base)
        api.probar_conexion()

    def registrar(nombre, votos):
        if api and nombre in TIPO_API:
            api.decision(TIPO_API[nombre], SENAL_ARCHIVO[nombre], confianza_de(votos, nombre))

    cap = None if a.url else cv2.VideoCapture(a.cam)

    votos = deque(maxlen=5)
    corriendo = False
    estado = "ESPERA"
    giro, hasta = None, 0.0
    cool_stop = cool_turn = 0.0
    libre_desde, ultimo, t_prev, fps = None, None, time.time(), 0.0
    cool_avanzar = 0.0
    prev_top, top_desde, avance_desde = None, 0.0, None

    # ===== NUEVO: última vez que se procesó cada señal =====
    ultima_vez = {k: 0.0 for k in ["avanzar", "stop", "derecha", "izquierda", "persona"]}

    def puede_procesar(senal, ahora):
        """True si pasó el cooldown desde la última vez que se procesó esta señal."""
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
        conf = next((k for k, v in Counter(n for n, _ in votos).items() if k and v >= 3), None)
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
                # Persona siempre tiene prioridad, se procesa cada vez que aparece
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
        if a.url:
            try: ses.get(a.url + "/cmd", params={"d": cmd}, timeout=T_CMD)
            except requests.RequestException as e:
                entregado = False
                print(f"[ERROR] /cmd {cmd}: {type(e).__name__}: {e}")
        t_cmd = time.time()

        if api and entregado:
            api.reg_latencia((t_cmd - t_ini) * 1000)
            if cmd == "S" and ultimo != "S" and estado in ("STOP", "PERSONA"):
                api.reg_detener((t_cmd - top_desde) * 1000)
            if cmd == "F" and ultimo != "F" and avance_desde is not None:
                api.reg_avance((t_cmd - avance_desde) * 1000)
                avance_desde = None
            api.volcar_tiempos()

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

    if a.url:
        try: ses.get(a.url + "/cmd", params={"d": "S"}, timeout=1)
        except requests.RequestException: pass
    cv2.destroyAllWindows()
    if stream: stream.cerrar()
    if api: api.cerrar()


if __name__ == "__main__":
    main()
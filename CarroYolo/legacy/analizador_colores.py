"""Analizador de señales para el carro ESP32-CAM.
Instalar:  pip install opencv-python numpy requests
Carro:     python analizador.py --url http://IP_DEL_CARRO
Prueba con la webcam de la laptop (no envía nada): python analizador.py

Señales (figura + color):
  ALTO       -> octágono/círculo ROJO
  AVANZAR    -> cuadrado VERDE
  DERECHA    -> triángulo AZUL con la punta hacia la derecha
  IZQUIERDA  -> triángulo AZUL con la punta hacia la izquierda
"""
import argparse, time
from collections import Counter, deque
import cv2, numpy as np, requests

RANGOS = {  # HSV (OpenCV: H 0-180)
    "rojo":  [((0, 120, 70), (10, 255, 255)), ((170, 120, 70), (180, 255, 255))],
    "verde": [((40, 100, 60), (85, 255, 255))],
    "azul":  [((95, 120, 60), (130, 255, 255))],
}
AREA_MIN = 0.03      # fracción mínima de la imagen que debe ocupar la señal
TURN_T = 0.75        # segundos de giro para ~90° (calibrar con el carro real)
CMD = {"ALTO": "S", "AVANZAR": "F", "IZQUIERDA": "L", "DERECHA": "R"}


def detectar(frame):
    h, w = frame.shape[:2]
    hsv = cv2.cvtColor(cv2.GaussianBlur(frame, (5, 5), 0), cv2.COLOR_BGR2HSV)
    mejor = None
    for color, rangos in RANGOS.items():
        mask = np.zeros((h, w), np.uint8)
        for lo, hi in rangos:
            mask |= cv2.inRange(hsv, np.array(lo), np.array(hi))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in cnts:
            area = cv2.contourArea(c)
            if area < AREA_MIN * w * h:
                continue
            n = len(cv2.approxPolyDP(c, 0.03 * cv2.arcLength(c, True), True))
            x, y, bw, bh = cv2.boundingRect(c)
            senal = None
            if color == "rojo" and n >= 6:
                senal = "ALTO"
            elif color == "verde" and n == 4:
                senal = "AVANZAR"
            elif color == "azul" and n == 3:
                cx = cv2.moments(c)["m10"] / cv2.moments(c)["m00"]
                senal = "DERECHA" if cx < x + bw / 2 else "IZQUIERDA"
            if senal and (mejor is None or area > mejor[1]):
                mejor = (senal, area, (x, y, bw, bh))
    return mejor


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", help="http://IP_DEL_CARRO (sin esto usa la webcam)")
    a = ap.parse_args()
    ses = requests.Session()
    cap = None if a.url else cv2.VideoCapture(0)
    votos = deque(maxlen=5)
    modo, giro, hasta, enfriar, ultimo = "S", None, 0, 0, None

    while True:
        if a.url:
            try:
                r = ses.get(a.url + "/capture", timeout=2)
                frame = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
            except requests.RequestException:
                print("Sin conexión con el carro..."); time.sleep(0.5); continue
        else:
            ok, frame = cap.read()
            if not ok: break
        if frame is None:
            continue

        det = detectar(frame)
        votos.append(det[0] if det else None)
        conf = next((k for k, v in Counter(votos).items() if k and v >= 3), None)
        ahora = time.time()

        if giro:
            if ahora >= hasta:
                giro, modo, enfriar = None, "F", ahora + 1.5
        elif conf in ("ALTO", "AVANZAR"):
            modo = CMD[conf]
        elif conf and ahora > enfriar:
            giro, hasta = CMD[conf], ahora + TURN_T
            votos.clear()
        cmd = giro or modo

        if a.url:
            try:
                ses.get(a.url + "/cmd", params={"d": cmd}, timeout=0.5)
            except requests.RequestException:
                pass
        if cmd != ultimo:
            print("Comando:", cmd, "| señal:", conf); ultimo = cmd

        if det:
            x, y, bw, bh = det[2]
            cv2.rectangle(frame, (x, y), (x + bw, y + bh), (0, 255, 255), 2)
            cv2.putText(frame, det[0], (x, max(15, y - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
        cv2.putText(frame, f"cmd: {cmd}", (5, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.imshow("Analizador (q para salir)", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    if a.url:
        ses.get(a.url + "/cmd", params={"d": "S"}, timeout=1)
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()

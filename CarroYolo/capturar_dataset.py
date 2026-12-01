"""Captura fotos desde la cámara del carro (o la webcam) para armar tu dataset.
  python capturar_dataset.py --url http://IP_CARRO --salida reales/images
  python capturar_dataset.py                       (webcam)
Teclas: c = guardar foto · a = auto-captura cada 0.8 s (on/off) · q = salir
IMPORTANTE: aplica el MISMO volteo que analizador_yolo.py (espejo del carro), para que las fotos de
entrenamiento se vean igual que lo que verá el modelo al correr. Si usas --no-flip / --rot180 en el
analizador, úsalos aquí también."""
import argparse, os, time
import cv2, numpy as np, requests

ap = argparse.ArgumentParser()
ap.add_argument("--url"); ap.add_argument("--cam", type=int, default=0)
ap.add_argument("--salida", default="dataset_raw")
ap.add_argument("--rot180", action="store_true"); ap.add_argument("--no-flip", action="store_true")
a = ap.parse_args()
os.makedirs(a.salida, exist_ok=True)
ses = requests.Session(); ses.headers.update({"Connection": "close"})
cap = None if a.url else cv2.VideoCapture(a.cam)
auto, ult, n = False, 0.0, len(os.listdir(a.salida))
while True:
    if a.url:
        try:
            f = cv2.imdecode(np.frombuffer(ses.get(a.url.rstrip("/") + "/capture", timeout=4).content, np.uint8), 1)
        except requests.RequestException:
            continue
    else:
        ok, f = cap.read()
        if not ok: break
    if f is None: continue
    if a.rot180: f = cv2.rotate(f, cv2.ROTATE_180)
    if a.url and not a.no_flip: f = cv2.flip(f, 1)          # igual que analizador_yolo.py
    vis = f.copy()
    cv2.putText(vis, f"fotos: {n} | auto: {auto}", (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
    cv2.imshow("capturar (c, a, q)", vis)
    k = cv2.waitKey(1) & 0xFF
    if k == ord("q"): break
    if k == ord("a"): auto = not auto
    if k == ord("c") or (auto and time.time() - ult > 0.8):
        cv2.imwrite(os.path.join(a.salida, f"img_{int(time.time()*1000)}.jpg"), f); n += 1; ult = time.time()
cv2.destroyAllWindows()

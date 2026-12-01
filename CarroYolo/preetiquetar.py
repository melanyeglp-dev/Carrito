"""Pre-etiqueta tus fotos reales con el modelo actual: tú solo corriges las cajas en vez de dibujarlas todas.
  python preetiquetar.py --model modelo/best.pt --fotos reales/images --conf 0.35
Crea reales/labels/*.txt (formato YOLO) y reales/classes.txt. Abre las fotos en LabelImg / CVAT / Roboflow,
corrige o borra cajas malas y agrega las que falten ANTES de usarlas para entrenar."""
import argparse, glob, os


def main():
    from ultralytics import YOLO
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True); ap.add_argument("--fotos", default="reales/images")
    ap.add_argument("--conf", type=float, default=0.35)
    a = ap.parse_args()
    fotos = [f for e in ("jpg", "jpeg", "png") for f in glob.glob(os.path.join(a.fotos, "*." + e))]
    out = os.path.join(os.path.dirname(os.path.normpath(a.fotos)), "labels"); os.makedirs(out, exist_ok=True)
    model, cuenta = YOLO(a.model), {}
    for f in fotos:
        r = model.predict(f, conf=a.conf, imgsz=640, verbose=False)[0]
        lineas = []
        for b in r.boxes:
            cx, cy, w, h = b.xywhn[0].tolist(); c = int(b.cls)
            lineas.append(f"{c} {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}"); cuenta[model.names[c]] = cuenta.get(model.names[c], 0) + 1
        open(os.path.join(out, os.path.splitext(os.path.basename(f))[0] + ".txt"), "w").write("\n".join(lineas))
    open(os.path.join(os.path.dirname(out), "classes.txt"), "w").write("\n".join(model.names[i] for i in sorted(model.names)))
    print(f"{len(fotos)} fotos pre-etiquetadas en {out}", cuenta, "-> ahora REVÍSALAS a mano")


if __name__ == "__main__":
    main()

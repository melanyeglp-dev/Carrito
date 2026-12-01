"""Entrena YOLOv8 con tu dataset (formato YOLO: el de generar_dataset.py, Roboflow, etc.).
  python entrenar.py                      (usa dataset/data.yaml)
  python entrenar.py --epochs 40 --batch 4
El mejor modelo queda en runs/carro/weights/best.pt (junto a este script) -> cópialo a modelo/best.pt"""
import argparse, os


def main():
    import torch
    from ultralytics import YOLO
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="dataset/data.yaml")
    ap.add_argument("--epochs", type=int, default=100)
    ap.add_argument("--batch", type=int, default=8, help="bájalo a 4 si te marca falta de memoria de la GPU")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--modelo", default="yolov8n.pt", help="yolov8n.pt (rápido), yolov8s.pt (más preciso) o runs/carro/weights/best.pt para seguir afinando")
    a = ap.parse_args()
    dev = 0 if torch.cuda.is_available() else "cpu"
    print("Entrenando en:", "GPU " + torch.cuda.get_device_name(0) if dev == 0 else "CPU (lento)")
    proyecto = os.path.join(os.path.dirname(os.path.abspath(__file__)), "runs")  # ruta absoluta: queda junto al script
    YOLO(a.modelo).train(data=a.data, epochs=a.epochs, imgsz=640, batch=a.batch, workers=a.workers,
                             device=dev, patience=25,
                             fliplr=0.0, hsv_h=0.01,  # fliplr=0: NO voltear (cambiaría derecha por izquierda)
                             project=proyecto, name="carro", exist_ok=True)


if __name__ == "__main__":   # obligatorio en Windows (los workers de datos relanzan el script)
    main()

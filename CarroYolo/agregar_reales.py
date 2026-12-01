"""Suma tus fotos REALES ya etiquetadas al dataset de entrenamiento.
  python agregar_reales.py --reales reales --dataset dataset --peso 3
Estructura:  reales/images/*.jpg + reales/labels/*.txt (mismo nombre)   -> fotos con señales / peatones
             reales/fondos/*.jpg                                        -> fotos de la maqueta SIN nada (el modelo aprende el fondo)
85% va a train y 15% a val. Las de train se repiten --peso veces para que pesen más que las sintéticas."""
import argparse, glob, os, random, shutil


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reales", default="reales"); ap.add_argument("--dataset", default="dataset")
    ap.add_argument("--peso", type=int, default=3); ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(); random.seed(a.seed)
    pares = []
    for f in sorted(f for e in ("jpg", "jpeg", "png") for f in glob.glob(os.path.join(a.reales, "images", "*." + e))):
        txt = os.path.join(a.reales, "labels", os.path.splitext(os.path.basename(f))[0] + ".txt")
        if os.path.exists(txt): pares.append((f, txt))
        else: print("sin etiqueta, se omite:", os.path.basename(f))
    for f in sorted(f for e in ("jpg", "jpeg", "png") for f in glob.glob(os.path.join(a.reales, "fondos", "*." + e))):
        pares.append((f, None))                               # fondo puro = etiqueta vacía
    random.shuffle(pares)
    for sp in ("train", "val"):
        os.makedirs(f"{a.dataset}/images/{sp}", exist_ok=True); os.makedirs(f"{a.dataset}/labels/{sp}", exist_ok=True)
    n_tr = n_va = 0
    for i, (img, txt) in enumerate(pares):
        sp = "val" if i % 7 == 0 else "train"
        for k in range(a.peso if sp == "train" else 1):
            nombre = f"r{i:04d}_{k}"
            shutil.copy(img, f"{a.dataset}/images/{sp}/{nombre}{os.path.splitext(img)[1]}")
            if txt: shutil.copy(txt, f"{a.dataset}/labels/{sp}/{nombre}.txt")
            else: open(f"{a.dataset}/labels/{sp}/{nombre}.txt", "w").close()
            n_tr, n_va = n_tr + (sp == "train"), n_va + (sp == "val")
    print(f"{len(pares)} fotos reales agregadas ({n_tr} copias a train, {n_va} a val). Ahora: python entrenar.py")


if __name__ == "__main__":
    main()

"""Genera un dataset YOLO a partir de las imágenes de tus señales (con etiquetas automáticas).
  python generar_dataset.py --n 1500
Entrada : senales/stop.png, avanzar.png, giro_derecha.png, giro_izquierda.png
          fondos/*.jpg  (OPCIONAL pero muy recomendado: fotos de tu maqueta SIN señales, tomadas con la cámara del carro)
Salida  : dataset/  (images/, labels/, data.yaml)  -> luego: python entrenar.py
"""
import argparse, glob, os, random
import cv2, numpy as np

CLASES = ["stop", "avanzar", "giro_derecha", "giro_izquierda", "persona"]  # persona: solo con fotos reales
W, H = 640, 480


def cargar(nombre, carpeta, tol):
    ruta = glob.glob(os.path.join(carpeta, nombre + ".*"))[0]
    return recortar(cv2.imread(ruta, cv2.IMREAD_UNCHANGED), tol)


def recortar(im, tol):
    if im.ndim == 2: im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)
    if im.shape[2] == 4 and (im[:, :, 3] < 250).any():
        bgr, mask = im[:, :, :3].copy(), im[:, :, 3].copy()
    else:  # sin transparencia: se quita el fondo de color liso que toca las esquinas
        bgr = im[:, :, :3].copy(); h, w = bgr.shape[:2]
        fill = np.zeros((h + 2, w + 2), np.uint8)
        fl = 4 | cv2.FLOODFILL_MASK_ONLY | cv2.FLOODFILL_FIXED_RANGE | (255 << 8)
        for p in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
            cv2.floodFill(bgr.copy(), fill, p, 0, (tol,) * 3, (tol,) * 3, fl)
        mask = np.where(fill[1:-1, 1:-1] > 0, 0, 255).astype(np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    ys, xs = np.where(mask > 20)
    return bgr[ys.min():ys.max() + 1, xs.min():xs.max() + 1], mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def cargar_personas(carpeta, tol, max_frames=40):
    """Peatones: PNG/JPG sueltos (mejor PNG con transparencia) o GIF/MP4/AVI de una animación con FONDO LISO.
    De cada video se toman hasta max_frames cuadros repartidos: cada cuadro es una pose distinta."""
    out = []
    for ruta in sorted(glob.glob(os.path.join(carpeta, "*"))):
        ext = ruta.lower().rsplit(".", 1)[-1]
        marcos = []
        if ext in ("png", "jpg", "jpeg", "webp"):
            marcos = [cv2.imread(ruta, cv2.IMREAD_UNCHANGED)]
        elif ext in ("gif", "mp4", "avi", "mov", "webm"):
            cap, todos = cv2.VideoCapture(ruta), []
            while True:
                ok, f = cap.read()
                if not ok: break
                todos.append(f)
            if todos: marcos = [todos[i] for i in np.linspace(0, len(todos) - 1, min(max_frames, len(todos))).astype(int)]
        for f in marcos:
            try:
                if f is not None: out.append(recortar(f, tol))
            except (ValueError, IndexError):
                pass   # cuadro sin figura detectable
    return out


def transformar(bgr, mask, alto, estrechar=False):
    h, w = bgr.shape[:2]; s = alto / h
    sz = (max(10, int(w * s)), max(10, int(h * s)))
    if estrechar:   # figura plana (2D) vista de lado: se ve más angosta
        sz = (max(8, int(sz[0] * random.uniform(.45, 1.0))), sz[1])
    bgr = cv2.resize(bgr, sz, interpolation=cv2.INTER_AREA); mask = cv2.resize(mask, sz, interpolation=cv2.INTER_AREA)
    w, h = sz; pad = int(.3 * max(w, h)); can = (w + 2 * pad, h + 2 * pad)
    cb = np.zeros((can[1], can[0], 3), np.uint8); cm = np.zeros((can[1], can[0]), np.uint8)
    cb[pad:pad + h, pad:pad + w] = bgr; cm[pad:pad + h, pad:pad + w] = mask
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]]) + pad
    j = lambda: random.uniform(-.13, .13)
    dst = (src + np.float32([[j() * w, j() * h] for _ in range(4)])).astype(np.float32)
    R = np.vstack([cv2.getRotationMatrix2D((can[0] / 2, can[1] / 2), random.uniform(-12, 12), 1), [0, 0, 1]])
    T = R @ cv2.getPerspectiveTransform(src, dst)
    b = cv2.warpPerspective(cb, T, can); m = cv2.warpPerspective(cm, T, can)
    b = cv2.convertScaleAbs(b, alpha=random.uniform(.55, 1.3), beta=random.uniform(-35, 25))
    if random.random() < .5:
        b = cv2.GaussianBlur(b, (random.choice([3, 5, 7]),) * 2, 0)
    if random.random() < .25:   # desenfoque de movimiento (peatón o carro en movimiento)
        k = random.choice([5, 9, 13]); K = np.zeros((k, k), np.float32); K[k // 2, :] = 1.0
        K = cv2.warpAffine(K, cv2.getRotationMatrix2D((k / 2 - .5, k / 2 - .5), random.uniform(0, 180), 1), (k, k))
        b = cv2.filter2D(b, -1, K / max(K.sum(), 1e-6))
    ys, xs = np.where(m > 40)
    return b[ys.min():ys.max() + 1, xs.min():xs.max() + 1], m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def fondo(fondos):
    if fondos and random.random() < .85:
        f = cv2.imread(random.choice(fondos)); fh, fw = f.shape[:2]
        cw = random.randint(int(fw * .5), fw); ch = min(fh, int(cw * 3 / 4))
        x, y = random.randint(0, fw - cw), random.randint(0, fh - ch)
        return cv2.resize(f[y:y + ch, x:x + cw], (W, H))
    img = np.full((H, W, 3), np.random.randint(30, 210, 3), np.uint8).astype(np.float32)
    img *= np.linspace(random.uniform(.7, 1.2), random.uniform(.7, 1.2), H)[:, None, None]
    img = np.clip(img, 0, 255).astype(np.uint8)
    for _ in range(random.randint(4, 14)):  # distractores: formas de colores sin etiqueta
        c = tuple(int(v) for v in random.choice([np.random.randint(0, 255, 3), (0, 0, 220), (0, 200, 240), (200, 80, 20), (30, 180, 60), (240, 240, 240)]))
        x, y = random.randint(0, W), random.randint(0, H); s = random.randint(10, 120)
        if random.random() < .5: cv2.rectangle(img, (x, y), (x + s, y + random.randint(5, s)), c, -1)
        else: cv2.circle(img, (x, y), s // 2, c, random.choice([-1, 3]))
    return img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1500); ap.add_argument("--out", default="dataset")
    ap.add_argument("--senales", default="senales"); ap.add_argument("--fondos", default="fondos")
    ap.add_argument("--tol", type=int, default=12, help="tolerancia para quitar el fondo liso de las señales")
    ap.add_argument("--preview", type=int, default=12); ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--personas", default="personas", help="carpeta con tus peatones (PNG/JPG/GIF/MP4)")
    ap.add_argument("--tol-personas", type=int, default=30, help="tolerancia para quitar el fondo liso de los peatones")
    ap.add_argument("--vacias", type=float, default=0.12, help="fracción de imágenes SIN objetos (aprenden el fondo)")
    a = ap.parse_args(); random.seed(a.seed); np.random.seed(a.seed)
    sen = [cargar(n, a.senales, a.tol) for n in CLASES[:4]]
    personas = cargar_personas(a.personas, a.tol_personas) if os.path.isdir(a.personas) else []
    print(f"{len(personas)} poses de peatones" + ("" if personas else " (carpeta personas/ vacía: no se generará la clase persona)"))
    fondos = [f for e in ("jpg", "jpeg", "png") for f in glob.glob(os.path.join(a.fondos, "*." + e))]
    print(f"{len(sen)} señales, {len(fondos)} fondos reales" + ("" if fondos else " (usando fondos sintéticos: mejor agrega fotos de tu maqueta en fondos/)"))
    for sp in ("train", "val"):
        os.makedirs(f"{a.out}/images/{sp}", exist_ok=True); os.makedirs(f"{a.out}/labels/{sp}", exist_ok=True)
    os.makedirs(f"{a.out}/preview", exist_ok=True)
    for i in range(a.n):
        sp = "val" if random.random() < .15 else "train"
        img = fondo(fondos); cajas, lab = [], []
        for _ in range(0 if random.random() < a.vacias else random.choice([1, 1, 1, 2])):
            ci = random.choice([0, 1, 2, 3] + ([4] if personas else []))
            b, m = transformar(*(random.choice(personas) if ci == 4 else sen[ci]), int(H * random.uniform(.07, .55)), ci == 4)
            h, w = m.shape
            if w >= W or h >= H: continue
            for _ in range(12):
                x, y = random.randint(0, W - w), random.randint(0, H - h)
                if all(x + w < c[0] or c[0] + c[2] < x or y + h < c[1] or c[1] + c[3] < y for c in cajas):
                    al = (cv2.GaussianBlur(m, (3, 3), 0) / 255.0)[..., None]
                    img[y:y + h, x:x + w] = (b * al + img[y:y + h, x:x + w] * (1 - al)).astype(np.uint8)
                    cajas.append((x, y, w, h)); lab.append(f"{ci} {(x + w / 2) / W:.6f} {(y + h / 2) / H:.6f} {w / W:.6f} {h / H:.6f}")
                    break
        img = np.clip(img.astype(np.float32) + np.random.normal(0, random.uniform(0, 8), img.shape), 0, 255).astype(np.uint8)
        nombre = f"s{i:05d}"
        cv2.imwrite(f"{a.out}/images/{sp}/{nombre}.jpg", img, [cv2.IMWRITE_JPEG_QUALITY, random.randint(70, 95)])
        open(f"{a.out}/labels/{sp}/{nombre}.txt", "w").write("\n".join(lab))
        if i < a.preview:
            v = img.copy()
            for (x, y, w, h), l in zip(cajas, lab):
                cv2.rectangle(v, (x, y), (x + w, y + h), (0, 255, 255), 2)
                cv2.putText(v, CLASES[int(l.split()[0])], (x, max(14, y - 4)), cv2.FONT_HERSHEY_SIMPLEX, .5, (0, 255, 255), 2)
            cv2.imwrite(f"{a.out}/preview/{nombre}.jpg", v)
    with open(f"{a.out}/data.yaml", "w") as f:
        f.write(f"path: {os.path.abspath(a.out)}\ntrain: images/train\nval: images/val\nnames:\n")
        for k, n in enumerate(CLASES): f.write(f"  {k}: {n}\n")
    print("Listo ->", a.out, "| revisa", f"{a.out}/preview/", "antes de entrenar")


if __name__ == "__main__":
    main()

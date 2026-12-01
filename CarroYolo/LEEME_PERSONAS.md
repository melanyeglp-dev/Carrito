# Parche: reconocer los muñecos 2D y el fondo de la maqueta

Copia estos archivos sobre tu carpeta del proyecto (reemplazan a los del mismo nombre) y crea las carpetas `personas/` y `reales/`.
**No toca** `analizador_yolo.py`, `envio_api.py`, el `.env` ni los `.ino`.

## Por qué detecta personas reales
El modelo de COCO (`yolov8n.pt`) solo conoce personas reales, y tu `best.pt` se entrenó sin ningún ejemplo de `persona`. Hay que entrenar la clase con TUS muñecos 2D y enseñarle el fondo de la maqueta. Corre siempre con `--model runs\carro\weights\best.pt`, nunca con `yolov8n.pt`.

## Pasos
1. **Material**
   - Muñecos 2D → `personas/` (ver `personas/LEEME.txt`).
   - Maqueta VACÍA, 80–150 fotos con la cámara del carro, por todo el recorrido y con distinta luz → `fondos/` y también `reales/fondos/` (así aprende que eso es "nada").
   - Personas reales u objetos que NO deben activarse (tú pasando, mochilas, cables...) → `reales/fondos/` como negativos. Si prefieres que una persona real TAMBIÉN frene el carro, etiquétala como `persona` en vez de ponerla aquí.
2. **Primera vuelta (datos generados)**
   ```
   python generar_dataset.py --n 2500
   python entrenar.py --epochs 60
   ```
   Revisa `dataset/preview/`: los muñecos deben salir con su caja y algunos más angostos (vistos de lado).
3. **Fotos reales con el mismo volteo que el analizador**
   ```
   python capturar_dataset.py --url http://IP_CARRO --salida reales/images
   ```
   (tecla `a` = auto-captura; mueve muñecos y carro). Esto aplica el mismo espejo que `analizador_yolo.py`; si lo corres con `--no-flip` o `--rot180`, pásalos igual aquí. Si no, las fotos quedan invertidas respecto a lo que ve el modelo y se confunden derecha/izquierda.
4. **Etiquetar sin dibujar todo**
   ```
   python preetiquetar.py --model runs\carro\weights\best.pt --fotos reales\images
   ```
   Abre `reales/images` + `reales/labels` en LabelImg, CVAT o Roboflow y corrige: borra cajas falsas, agrega las que falten (clases en `reales/classes.txt`).
5. **Mezclar y reentrenar**
   ```
   python agregar_reales.py --reales reales --dataset dataset --peso 3
   python entrenar.py --modelo runs\carro\weights\best.pt --epochs 50
   ```
6. **Revisar**
   - `runs/carro/confusion_matrix.png`: la fila/columna `background` no debe llevarse muchos de los muñecos ni inventar señales.
   - Prueba con el carro. Si alucina sobre el fondo: más fotos en `reales/fondos/` y sube `--conf` a 0.6. Si no ve un muñeco lejano: baja `CERCA["persona"]` en `analizador_yolo.py` (hoy 0.20 = el muñeco debe ocupar el 20% de la altura de la imagen).

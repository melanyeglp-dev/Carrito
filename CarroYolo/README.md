# Carro con YOLOv8 (ESP32-CAM) — maqueta con señales y personas
 
El carro (ESP32-CAM + L298N) manda fotos por WiFi; la laptop las analiza con **YOLOv8** y le devuelve comandos.
 
| Detección | Reacción |
|---|---|
| `stop` (señal de alto) | se detiene 3 s y sigue |
| `avanzar` (círculo azul con flecha) | sigue de frente (con `--esperar` no arranca hasta verla) |
| `persona` (muñeco) | se detiene mientras esté cerca; reanuda 1 s después de que se va |
| `giro_derecha` / `giro_izquierda` | gira ~90° y sigue avanzando |
 
Se inicia pausado: en la ventana presiona **g** para arrancar, **espacio** para paro de emergencia, **q** para salir.
 
## Contenido
```
analizador_yolo.py        cerebro en la laptop (YOLOv8)
envio_api.py              cliente que manda datos a robot_api (JWT + clave API)
.env.example              plantilla de credenciales de la API (cópiala a .env)
capturar_dataset.py       toma fotos desde el carro para entrenar
entrenar.py               entrena tu modelo
mock_carro.py             carro falso para probar sin ESP32
carro_esp32cam/*.ino      código de la placa
requirements.txt
simulador/ legacy/        versión anterior por colores (opcional)
```
 
## 1) Instalar (Windows/Linux, Python 3.10–3.12)
```
python -m venv venv
venv\Scripts\activate          # Linux/Mac: source venv/bin/activate
```
**2) PyTorch con CUDA primero** (para usar tu RTX 3050; si lo omites, pip instala la versión CPU):
```
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu121
pip install -r requirements.txt
python -c "import torch;print(torch.cuda.is_available())"     # debe decir True
```
Si dice False, actualiza el driver de NVIDIA o revisa que instalaste la versión `cu121`. Funciona en CPU, pero más lento.
 
## 3) Prueba rápida sin entrenar (solo stop y persona)
El modelo COCO `yolov8n.pt` (se descarga solo) ya conoce "stop sign" y "person":
```
python analizador_yolo.py --model yolov8n.pt --cam 0
```
Enséñale a la webcam una foto de un alto o una persona. Los giros NO existen en COCO: requieren tu modelo (paso 4).
 
## 4) Tu modelo: alto, giro derecha, giro izquierda, persona (con tus señales y muñecos)
1. **Fotos:** con el carro armado, `python capturar_dataset.py --url http://IP_CARRO` (o sin `--url` con webcam). Toma **150–300 fotos por clase** desde la cámara del carro, a su altura, con distintas distancias, ángulos y luz, más ~50 fotos sin ninguna señal.
2. **Etiquetar:** sube `dataset_raw/` a [Roboflow](https://roboflow.com) (gratis), dibuja cajas con las clases `stop`, `giro_derecha`, `giro_izquierda`, `persona`, genera versión con aumentos y **exporta en formato "YOLOv8"**. Descomprime en `dataset/`. (Alternativa local: LabelImg o CVAT.)
3. **Entrenar:** `python entrenar.py --data dataset/data.yaml` (si marca falta de memoria, `--batch 4`). Tarda de minutos a un par de horas.
4. **Usar:** copia `runs/carro/weights/best.pt` a `modelo/best.pt`.
Probar con webcam: `python analizador_yolo.py --model runs/carro/weights/best.pt --cam 0`
 
## 4b) Atajo: entrenar con TUS 4 imágenes de señales (dataset automático)
Las imágenes ya están en `senales/` (`stop`, `avanzar`, `giro_derecha`, `giro_izquierda`). El generador las pega con rotación, perspectiva, brillo, desenfoque y ruido sobre fondos distintos, y crea las etiquetas solo:
```
python generar_dataset.py --n 1500        # revisa dataset/preview/ para ver las cajas
python entrenar.py                        # usa dataset/data.yaml
```
Después copia `runs/carro/weights/best.pt` a `modelo/best.pt`.
 
**Para que funcione de verdad en la cámara del carro:**
- Pon en `fondos/` entre 30 y 100 fotos de TU maqueta SIN señales, tomadas con la cámara del carro (`capturar_dataset.py`). Es lo que más mejora el resultado.
- Imprime las señales y toma fotos reales de ellas con la cámara; etiquétalas (Roboflow) y mézclalas con el dataset generado (copia sus imágenes y etiquetas a `dataset/images/train` y `dataset/labels/train`). Entrenar solo con imágenes generadas suele fallar con luz, brillo y ángulos reales.
- Los muñecos (`persona`) solo se aprenden con fotos reales etiquetadas; el generador no los crea.
- No uses volteo horizontal al aumentar datos (en Roboflow tampoco): voltear una señal de giro la cambia por la contraria. `entrenar.py` ya lo desactiva.
## 5) Probar el flujo completo sin la placa
```
python mock_carro.py                                                   # terminal 1
python analizador_yolo.py --model modelo/best.pt --url http://localhost:8080   # terminal 2
```
Presiona **g** y verás en la terminal 1 `[carro] ADELANTE`, `GIRA DERECHA`, `ALTO`...
 
## 6) Placa (ESP32-CAM)
1. Arduino IDE + soporte **esp32** (Espressif); placa **AI Thinker ESP32-CAM**.
2. En `carro_esp32cam.ino` pon tu `SSID` y `PASS` (WiFi 2.4 GHz). Sube (si no entra, mantén BOOT/IO0).
3. Monitor Serie a 115200 → anota la IP. Prueba `http://IP/capture`, `http://IP/status`, `http://IP/cmd?d=F`.
4. Si la imagen sale de cabeza: `CAM_VFLIP 1` (o `--rot180` en el analizador, no ambos). Si la red va lenta: `FRAMESIZE_QVGA`.
Cableado: GPIO14→IN1, GPIO15→IN2, GPIO13→IN3, GPIO12→IN4; 5V y GND del L298N a la ESP32-CAM; baterías 2×18650 (7.4 V) al borne 12V; jumpers ENA/ENB puestos; capacitor 470 µF entre 5V y GND cerca de la ESP32. Si no arranca al encender, desconecta GPIO12 un momento.
 
## 7) Correr con el carro
```
python analizador_yolo.py --model modelo/best.pt --url http://IP_DEL_CARRO
```
Primero con las ruedas en el aire. Luego a la maqueta.
 
## Calibración (arriba de `analizador_yolo.py`)
- `TURN_T`: tiempo de giro para 90°.
- `CERCA`: qué tan grande (altura relativa en la imagen) debe verse algo para reaccionar. Sube el valor para que reaccione más cerca.
- `STOP_T`, `COOL_STOP`, `COOL_TURN`, `PERSONA_LIBRE`.
- `--conf 0.5`: súbelo si hay falsos positivos, bájalo si no detecta.
## Consejos de maqueta
- Señales de frente a la cámara, bien iluminadas y sin reflejos; piso mate.
- Muñecos y señales del tamaño que usarás de verdad al entrenar.
- Si la imagen llega con retraso, usa QVGA, mejora la señal WiFi o acerca el router. El carro se detiene solo si pasan 800 ms sin comandos.
- Seguridad: usa 18650 protegidas y no las cortocircuites.
## 8) Enviar datos a robot_api (opcional)
1. Copia `.env.example` a `.env` y pon `API_URL`, `API_KEY` (la del admin de Django), `API_USER` y `API_PASSWORD`.
2. Agrega `--api` al comando:
```
python analizador_yolo.py --model modelo/best.pt --url http://IP_DEL_CARRO --api
```
Qué se envía (en segundo plano, sin frenar al carro):
- `POST /api/historial-decisiones/` cada vez que el carro decide: `alto`, `derecha`, `izquierda` o `avanzar`, con la imagen de la señal y la confianza promedio del modelo. Las personas no se envían (la tabla no tiene ese tipo).
- `POST /api/tiempos-reaccion/` un resumen cada 60 s (`--api-intervalo`): máximo y mínimo de tiempo de avance y de detenerse, y latencia promedio, todo en milisegundos.
Si la API no responde, reintenta unas veces y descarta el dato; el carro sigue funcionando igual. Sin `--api` todo se comporta como antes.
 



python generar_dataset.py --n 2500
python entrenar.py --epochs 60


python analizador_yolo.py --model runs/carro/weights/best.pt --url http://10.187.103.152  --api --cooldown 3.0

python analizador_yolo.py --model runs/carro/weights/best.pt --url http://192.168.4.1  --api --cooldown 3.0

python analizador_yolo.py --model runs/carro/weights/best.pt --url http://localhost  --api --cooldown 3.0


python analizador_yolo.py --model runs/carro/weights/best.pt --cam 0 --api --cooldown 3.0






  httpd_uri_t u1 = {"/capture", HTTP_GET, captureHandler, NULL};
  httpd_uri_t u2 = {"/cmd",     HTTP_GET, cmdHandler,     NULL};
  httpd_uri_t u3 = {"/status",  HTTP_GET, statusHandler,  NULL};
  httpd_uri_t u5 = {"/test",    HTTP_GET, testHandler,    NULL};
  httpd_uri_t u6 = {"/flip",    HTTP_GET, flipHandler,    NULL};
  httpd_uri_t u7 = {"/speed",   HTTP_GET, speedHandler,   NULL};





  python mock_carro.py
  python analizador_yolo.py --model runs/carro/weights/best.pt --url http://localhost  --api --cooldown 3.0
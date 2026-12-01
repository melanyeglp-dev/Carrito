# Parche: cámara de 1 fps a fluida

## Por qué iba a 1 fps
`analizador_yolo.py` pedía cada foto con `/capture` y una conexión nueva (`Connection: close`), y luego otra conexión para `/cmd`. En la ESP32 cada conexión nueva cuesta mucho (sobre todo con el hotspot del celular). El código base va a 20 fps porque manda **video continuo** por una sola conexión. Este parche hace lo mismo.

## Qué cambia
- `carro_esp32cam.ino`: agrega `/stream` en el puerto 81 (segundo servidor, para no bloquear `/cmd`). Siguen funcionando `/capture`, `/cmd` y `/status` en el puerto 80.
- `camara_stream.py` (nuevo): lee el stream en un hilo y entrega siempre el cuadro más nuevo.
- `analizador_yolo.py`: es TU versión con 3 cambios (usa el stream; opciones `--sin-stream` y `--puerto-stream`; muestra los fps de la cámara en la ventana). No toca nada de la API.

## Pasos
1. Abre `carro_esp32cam.ino`, pon tu `SSID` y `PASS` y súbelo.
2. En el Monitor Serie (115200) debe salir `Stream: http://IP:81/stream`.
3. **Prueba antes de usar Python:** abre esa dirección en el navegador. Si el video va fluido, la ESP32 está bien.
4. Copia `camara_stream.py` y `analizador_yolo.py` a tu carpeta (reemplaza el analizador).
5. Corre como siempre: `python analizador_yolo.py --model runs\carro\weights\best.pt --url http://IP_CARRO`
   En la ventana verás `NN fps (cámara MM)`: el segundo número es lo que entrega la ESP32.
6. Si algo falla, `--sin-stream` vuelve al modo anterior (`/capture`).

## Si la cámara sigue lenta (MM bajo)
- En el `.ino`, `FRAME_SIZE`: prueba `FRAMESIZE_HVGA` (480x320) o `FRAMESIZE_QVGA` (320x240). Con menos resolución YOLO ve peor las señales lejanas.
- Sube `jpeg_quality` de 12 a 15 (más número = más compresión = menos datos).
- Alimentación estable: si la ESP32 se reinicia o se calienta, baja el rendimiento.
- Red: acerca la ESP32 al router o al celular y evita canales saturados.

## Si la cámara va bien pero el analizador no (NN muy menor que MM)
Cada ciclo sigue mandando un `/cmd` con conexión nueva. Dime y lo cambiamos para mandarlo solo cuando cambia el comando o cada ~300 ms (el carro se frena a los 800 ms sin comandos).

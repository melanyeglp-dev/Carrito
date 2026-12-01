"""Lee el stream MJPEG de la ESP32-CAM (http://IP:81/stream) con OpenCV/FFmpeg en un hilo
y guarda solo el ÚLTIMO cuadro. La ESP32 solo manda video; la laptop decodifica y saca los frames.
Misma interfaz que antes: leer(), cerrar(), .fps, .ultimo_error, .url"""
import os, threading, time
# baja la latencia del lector FFmpeg (sin buffer)
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "fflags;nobuffer|flags;low_delay")
import cv2


class CamaraStream:
    def __init__(self, url):
        self.url, self._frame, self._n, self._leido = url, None, 0, 0
        self._cv, self._parar, self.fps, self.ultimo_error = threading.Condition(), False, 0.0, None
        self.hilo = threading.Thread(target=self._run, daemon=True)
        self.hilo.start()

    def _run(self):
        while not self._parar:
            cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG)
            if not cap.isOpened():
                self.ultimo_error = "no se pudo abrir el stream"
                cap.release(); time.sleep(2); continue
            self.ultimo_error = None
            t0, cuenta = time.time(), 0
            while not self._parar:
                ok, frame = cap.read()
                if not ok or frame is None:
                    self.ultimo_error = "se perdió el stream"
                    break
                with self._cv:
                    self._frame, self._n = frame, self._n + 1
                    self._cv.notify_all()
                cuenta += 1
                if time.time() - t0 >= 2:
                    self.fps, t0, cuenta = cuenta / (time.time() - t0), time.time(), 0
            cap.release()
            time.sleep(2)                    # espera antes de reconectar (no saturar la ESP32)

    def leer(self, timeout=2.0):
        """Devuelve el cuadro MÁS NUEVO (espera si aún no llega uno nuevo). None si pasa el timeout."""
        with self._cv:
            if not self._cv.wait_for(lambda: self._n != self._leido, timeout):
                return None
            self._leido = self._n
            return self._frame.copy()

    def cerrar(self):
        self._parar = True
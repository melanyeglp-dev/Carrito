"""
Cliente que corre en la LAPTOP (fuente: donde va la IA) y manda los datos
a la API Django de la OTRA COMPU (destino: donde esta PostgreSQL).

Configura con variables de entorno (o edita los valores por defecto):
    API_BASE = http://IP_DE_LA_OTRA_COMPU:8000   (o el enlace del tunel https://xxxx.app.lhr.life)
    API_USER, API_PASS, API_KEY
"""
import os
import queue
import threading
import time

import requests

API_BASE = os.environ.get("API_BASE", "http://172.16.19.105:8000").rstrip("/")
API_USER = os.environ.get("API_USER", "admin")
API_PASS = os.environ.get("API_PASS", "12345")
API_KEY = os.environ.get("API_KEY", "3hFCIfys.jO8CFl5rM0LAS8a45JjDKptD35hvJIxA")


class Enviador:
    """Manda en segundo plano para no frenar el video. Reintenta si la otra compu no responde."""

    def __init__(self):
        self.cola = queue.Queue(maxsize=500)
        self.access = None
        self.expira = 0
        threading.Thread(target=self._bucle, daemon=True).start()

    def _login(self):
        r = requests.post(
            f"{API_BASE}/api/auth/token/",
            json={"username": API_USER, "password": API_PASS},
            timeout=5,
        )
        r.raise_for_status()
        self.access = r.json()["access"]
        self.expira = time.time() + 25 * 60  # el token dura 30 min

    def _headers(self):
        if not self.access or time.time() > self.expira:
            self._login()
        return {"Authorization": f"Bearer {self.access}", "X-API-Key": API_KEY}

    def _bucle(self):
        while True:
            ruta, payload = self.cola.get()
            for _ in range(3):
                try:
                    r = requests.post(
                        f"{API_BASE}/api/{ruta}/", json=payload,
                        headers=self._headers(), timeout=5,
                    )
                    if r.status_code == 401:      # token vencido
                        self.access = None
                        continue
                    if r.status_code >= 400:
                        print(f"[API] {r.status_code}: {r.text[:200]}")
                    break
                except requests.RequestException as e:
                    print(f"[API] sin conexion con {API_BASE}: {e}")
                    time.sleep(2)

    def _poner(self, ruta, payload):
        try:
            self.cola.put_nowait((ruta, payload))
        except queue.Full:
            pass  # si la otra compu esta caida mucho rato, se descartan los mas nuevos

    # ---- lo que guarda tu base ----
    def decision(self, tipo, senaleticas, confianza):
        """tipo: 'derecha' | 'izquierda' | 'alto' | 'avanzar'"""
        self._poner("historial-decisiones", {
            "tipo": tipo,
            "senaleticas": senaleticas,
            "indice_confianza": round(float(confianza), 3),
        })

    def tiempos(self, avance_max, avance_min, detener_max, detener_min, latencia_ms):
        self._poner("tiempos-reaccion", {
            "t_avance_maximo": avance_max, "t_avance_minimo": avance_min,
            "t_detenerse_maximo": detener_max, "t_detenerse_minimo": detener_min,
            "latencia_ms": latencia_ms,
        })


enviador = Enviador()
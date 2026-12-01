"""Abre el simulador en http://localhost:8000 (necesario para que el navegador deje usar la cámara)."""
import http.server, os, socketserver, webbrowser
os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), "simulador"))
PORT = 8000
socketserver.TCPServer.allow_reuse_address = True
with socketserver.TCPServer(("", PORT), http.server.SimpleHTTPRequestHandler) as s:
    url = f"http://localhost:{PORT}/simulador_webcam.html"
    print("Simulador en", url, "(Ctrl+C para salir)")
    webbrowser.open(url)
    s.serve_forever()

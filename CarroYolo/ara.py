import time
import os

def limpiar():
    os.system('cls' if os.name == 'nt' else 'clear')

def semaforo():
    estados = [
        ("🔴 ROJO", 5, "DETENERSE"),
        ("🟡 AMARILLO", 2, "PRECAUCIÓN"),
        ("🟢 VERDE", 5, "AVANZAR"),
    ]
    
    while True:
        for color, duracion, accion in estados:
            limpiar()
            print("=" * 40)
            print(f"   {color}")
            print("=" * 40)
            print(f"   Acción: {accion}")
            print("=" * 40)
            
            # Cuenta regresiva
            for i in range(duracion, 0, -1):
                print(f"\r   ⏱  Cambiando en {i} segundos...", end="", flush=True)
                time.sleep(1)
            
            print("\n")

if __name__ == "__main__":
    try:
        print("🚦 Iniciando simulador de semáforo...")
        time.sleep(1)
        semaforo()
    except KeyboardInterrupt:
        print("\n\n🛑 Simulador detenido por el usuario.")
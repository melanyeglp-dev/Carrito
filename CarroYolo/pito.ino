#include <WiFi.h>
#include "esp_wifi.h"

const char* ssid = "POCO_F6";
const char* password = "123456789"; // <-- Pon tu contraseña real

void setup() {
  Serial.begin(115200);
  delay(1000);

  Serial.println("\n=== INICIANDO ===");
  
  // 1. Configurar modo Estación
  WiFi.mode(WIFI_STA);
  
  // 2. Forzar protocolo estándar (evita que se quede en modos raros de ESP-NOW)
  esp_wifi_set_protocol(WIFI_IF_STA, WIFI_PROTOCOL_11B | WIFI_PROTOCOL_11G | WIFI_PROTOCOL_11N);
  
  // 3. Bajar potencia (el ajuste que ya teníamos)
  esp_wifi_set_max_tx_power(WIFI_POWER_8_5dBm); 
  Serial.println("Potencia reducida y protocolo estándar configurado.");

  // 4. Intentar conectar
  Serial.print("Conectando a: ");
  Serial.println(ssid);
  WiFi.begin(ssid, password);

  int intentos = 0;
  // Damos hasta 30 segundos
  while (WiFi.status() != WL_CONNECTED && intentos < 60) {
    delay(500);
    Serial.print(".");
    intentos++;
  }

  Serial.println("");
  
  // 5. Revisar resultado
  if (WiFi.status() == WL_CONNECTED) {
    Serial.println("¡WIFI CONECTADO!");
    Serial.print("IP: ");
    Serial.println(WiFi.localIP());
  } else {
    Serial.print("FALLÓ. Status: ");
    Serial.println(WiFi.status());
    Serial.println("El ESP32 no pudo completar el handshake.");
  }
}

void loop() {
  // NO HACER NADA AQUÍ.
  // Dejar el loop vacío evita que el ESP32 se sature intentando reconectar.
}
// Carro 4 RUEDAS ESP32-CAM (AI Thinker) + L298N — versión CORREGIDA v5 (PWM)
// Cableado: 2 motores IZQUIERDOS en paralelo a OUT1/OUT2, 2 DERECHOS en paralelo a OUT3/OUT4.
// Puerto 80:  GET /cmd?d=F|B|L|R|S    -> F adelante, B atrás, L izquierda, R derecha, S alto
//             GET /status             -> "ok"
//             GET /capture            -> una foto JPEG
//             GET /test               -> prueba secuencial de motores (diagnóstico)
//             GET /flip?v=0|1         -> corrige orientación de cámara en caliente
//             GET /speed?p=0..255     -> cambia la velocidad en caliente (0 = parado, 255 = tope)
// Puerto 81:  GET /stream             -> video MJPEG continuo (SOLO UN cliente a la vez)
// Si no llega ningún comando en FAILSAFE_MS, el carro se detiene solo.
#include "esp_camera.h"
#include <WiFi.h>
#include <string.h>
#include "esp_http_server.h"
#include "esp_system.h"
#include "soc/soc.h"
#include "soc/rtc_cntl_reg.h"

// ===== MODO DE RED =====
// 1 = la ESP32 crea SU PROPIA red WiFi (access point). Conecta la laptop a "CARRO" -> menor latencia.
//     IP del carro fija: 192.168.4.1   -> usa --url http://192.168.4.1
// 0 = se conecta a tu hotspot/router (como antes).
#define MODO_AP 1

const char* SSID = "POCOF3";         // red de 2.4 GHz (solo si MODO_AP 0)
const char* PASS = "1234567891";
const char* AP_SSID = "CARRO";       // red que crea la ESP32 (solo si MODO_AP 1)
const char* AP_PASS = "12345678";    // minimo 8 caracteres

#define FRAME_SIZE    FRAMESIZE_QVGA // 320x240: más rápido y estable
#define JPEG_QUALITY  18             // 10 = mejor calidad, 63 = peor (18: frames mas chicos = menos latencia)
#define CAM_VFLIP     1              // imagen de cabeza
#define CAM_HMIRROR   1              // imagen de cabeza
#define FAILSAFE_MS   3000           // 3s para que no pare entre comandos
#define STREAM_PORT   81

// ===== VELOCIDAD (PWM) =====
// 0 = parado, 255 = tope. Ajusta estos valores hasta que el carro vaya a la velocidad que quieras.
// Empieza con 140-160. Si sigue muy rápido, baja. Si no arranca (se queda zumbando), sube.
#define VEL_AVANCE   80   // velocidad para F (adelante)
#define VEL_GIRO     70   // velocidad para L/R (giro)
#define VEL_ATRAS    70   // velocidad para B (atrás)

// ===== L298N — PINES IGUALES AL PROYECTO QUE SÍ FUNCIONA =====
#define IN1 13   // LEFT_M0  -> lado izquierdo
#define IN2 12   // LEFT_M1  -> lado izquierdo
#define IN3 14   // RIGHT_M0 -> lado derecho
#define IN4 15   // RIGHT_M1 -> lado derecho

// El proyecto que funciona pone IN1=LOW, IN2=HIGH para avanzar.
// Mi función lado() por defecto pone IN1=HIGH, IN2=LOW. Por eso invertimos aquí.
#define INVERT_LEFT   1
#define INVERT_RIGHT  1

// Cámara AI Thinker
#define PWDN_GPIO_NUM 32
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 0
#define SIOD_GPIO_NUM 26
#define SIOC_GPIO_NUM 27
#define Y9_GPIO_NUM 35
#define Y8_GPIO_NUM 34
#define Y7_GPIO_NUM 39
#define Y6_GPIO_NUM 36
#define Y5_GPIO_NUM 21
#define Y4_GPIO_NUM 19
#define Y3_GPIO_NUM 18
#define Y2_GPIO_NUM 5
#define VSYNC_GPIO_NUM 25
#define HREF_GPIO_NUM 23
#define PCLK_GPIO_NUM 22

#if MODO_AP
#define IP_CARRO() WiFi.softAPIP()
#else
#define IP_CARRO() WiFi.localIP()
#endif

volatile unsigned long lastCmd = 0;
volatile int velGlobal = 255;   // multiplicador global (0-255). Se puede cambiar con /speed?p=

// dir: 1 adelante, -1 atrás, 0 alto. vel: 0-255 (duty cycle PWM)
static void lado(int pinA, int pinB, int dir, bool invertir, int vel) {
  if (invertir) dir = -dir;
  int v = (vel * velGlobal) / 255;   // aplica multiplicador global
  if (v < 0) v = 0; if (v > 255) v = 255;
  ledcWrite(pinA, dir > 0 ? v : 0);
  ledcWrite(pinB, dir < 0 ? v : 0);
}

void drive(char c) {
  int izq = 0, der = 0;
  int vel = VEL_AVANCE;
  switch (c) {
    case 'F': izq =  1; der =  1; vel = VEL_AVANCE; break;
    case 'B': izq = -1; der = -1; vel = VEL_ATRAS;  break;
    case 'L': izq = -1; der =  1; vel = VEL_GIRO;   break;
    case 'R': izq =  1; der = -1; vel = VEL_GIRO;   break;
    default:  izq =  0; der =  0; vel = 0;          break;  // 'S' u otro: alto
  }
  lado(IN1, IN2, izq, INVERT_LEFT,  vel);
  lado(IN3, IN4, der, INVERT_RIGHT, vel);
  lastCmd = millis();
}

static esp_err_t captureHandler(httpd_req_t* req) {
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) { httpd_resp_send_500(req); return ESP_FAIL; }
  httpd_resp_set_type(req, "image/jpeg");
  esp_err_t r = httpd_resp_send(req, (const char*)fb->buf, fb->len);
  esp_camera_fb_return(fb);
  return r;
}

#define PART_BOUNDARY "123456789000000000000987654321"
static const char* STREAM_CT = "multipart/x-mixed-replace;boundary=" PART_BOUNDARY;
static const char* STREAM_BOUNDARY = "\r\n--" PART_BOUNDARY "\r\n";
static const char* STREAM_PART = "Content-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n";

static esp_err_t streamHandler(httpd_req_t* req) {
  esp_err_t res = httpd_resp_set_type(req, STREAM_CT);
  if (res != ESP_OK) return res;
  char part[64];
  while (true) {
    camera_fb_t* fb = esp_camera_fb_get();
    if (!fb) { res = ESP_FAIL; break; }
    size_t hlen = snprintf(part, sizeof(part), STREAM_PART, (unsigned)fb->len);
    res = httpd_resp_send_chunk(req, STREAM_BOUNDARY, strlen(STREAM_BOUNDARY));
    if (res == ESP_OK) res = httpd_resp_send_chunk(req, part, hlen);
    if (res == ESP_OK) res = httpd_resp_send_chunk(req, (const char*)fb->buf, fb->len);
    esp_camera_fb_return(fb);
    if (res != ESP_OK) break;
  }
  return res;
}

static esp_err_t cmdHandler(httpd_req_t* req) {
  char q[32], v[4];
  if (httpd_req_get_url_query_str(req, q, sizeof(q)) == ESP_OK &&
      httpd_query_key_value(q, "d", v, sizeof(v)) == ESP_OK) {
    char c = v[0];
    if (c == 'F' || c == 'B' || c == 'L' || c == 'R' || c == 'S') {
      drive(c);
      Serial.printf("CMD: %c (vel=%d)\n", c, velGlobal);
    }
  }
  httpd_resp_send(req, "ok", 2);
  return ESP_OK;
}

static esp_err_t statusHandler(httpd_req_t* req) {
  char buf[32];
  snprintf(buf, sizeof(buf), "ok vel=%d", velGlobal);
  httpd_resp_send(req, buf, strlen(buf));
  return ESP_OK;
}

// Cambia la velocidad global en caliente: /speed?p=0..255
static esp_err_t speedHandler(httpd_req_t* req) {
  char q[32], v[8];
  if (httpd_req_get_url_query_str(req, q, sizeof(q)) == ESP_OK &&
      httpd_query_key_value(q, "p", v, sizeof(v)) == ESP_OK) {
    int p = atoi(v);
    if (p < 0) p = 0; if (p > 255) p = 255;
    velGlobal = p;
    Serial.printf("SPEED: %d\n", p);
  }
  char buf[32];
  snprintf(buf, sizeof(buf), "ok vel=%d", velGlobal);
  httpd_resp_send(req, buf, strlen(buf));
  return ESP_OK;
}

// Diagnóstico: mueve cada lado 1s para verificar cableado
static esp_err_t testHandler(httpd_req_t* req) {
  Serial.println("TEST: izquierda adelante");
  lado(IN1, IN2, 1, INVERT_LEFT, VEL_AVANCE); lado(IN3, IN4, 0, INVERT_RIGHT, 0);
  delay(1000);
  Serial.println("TEST: derecha adelante");
  lado(IN1, IN2, 0, INVERT_LEFT, 0); lado(IN3, IN4, 1, INVERT_RIGHT, VEL_AVANCE);
  delay(1000);
  Serial.println("TEST: ambas atrás");
  lado(IN1, IN2, -1, INVERT_LEFT, VEL_ATRAS); lado(IN3, IN4, -1, INVERT_RIGHT, VEL_ATRAS);
  delay(1000);
  Serial.println("TEST: alto");
  lado(IN1, IN2, 0, INVERT_LEFT, 0); lado(IN3, IN4, 0, INVERT_RIGHT, 0);
  lastCmd = millis();
  httpd_resp_send(req, "test ok", 7);
  return ESP_OK;
}

// Corrige orientación de cámara en caliente sin recompilar
static esp_err_t flipHandler(httpd_req_t* req) {
  char q[32], v[4];
  sensor_t* s = esp_camera_sensor_get();
  if (httpd_req_get_url_query_str(req, q, sizeof(q)) == ESP_OK &&
      httpd_query_key_value(q, "v", v, sizeof(v)) == ESP_OK) {
    if (v[0] == '1') { s->set_vflip(s, 1); s->set_hmirror(s, 1); }
    else             { s->set_vflip(s, 0); s->set_hmirror(s, 0); }
  }
  httpd_resp_send(req, "ok", 2);
  return ESP_OK;
}

void setup() {
  Serial.begin(115200);
  Serial.printf("\nMotivo del ultimo reinicio: %d\n", (int)esp_reset_reason());

  // Configurar PWM en los 4 pines de motor
  // Arduino core 3.x: ledcAttach(pin, freq, resolucion)
  // Arduino core 2.x: ledcSetup(canal, freq, resolucion) + ledcAttachPin(pin, canal)
  int pins[] = {IN1, IN2, IN3, IN4};
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  for (int p : pins) {
    ledcAttach(p, 2000, 8);   // 2 kHz, 8 bits (0-255)
    ledcWrite(p, 0);
  }
#else
  ledcSetup(0, 2000, 8); ledcAttachPin(IN1, 0); ledcWrite(0, 0);
  ledcSetup(1, 2000, 8); ledcAttachPin(IN2, 1); ledcWrite(1, 0);
  ledcSetup(2, 2000, 8); ledcAttachPin(IN3, 2); ledcWrite(2, 0);
  ledcSetup(3, 2000, 8); ledcAttachPin(IN4, 3); ledcWrite(3, 0);
#endif
  lastCmd = millis();

  camera_config_t c;
  memset(&c, 0, sizeof(c));
  c.ledc_channel = LEDC_CHANNEL_0; c.ledc_timer = LEDC_TIMER_0;
  c.pin_d0 = Y2_GPIO_NUM; c.pin_d1 = Y3_GPIO_NUM; c.pin_d2 = Y4_GPIO_NUM; c.pin_d3 = Y5_GPIO_NUM;
  c.pin_d4 = Y6_GPIO_NUM; c.pin_d5 = Y7_GPIO_NUM; c.pin_d6 = Y8_GPIO_NUM; c.pin_d7 = Y9_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM; c.pin_pclk = PCLK_GPIO_NUM; c.pin_vsync = VSYNC_GPIO_NUM;
  c.pin_href = HREF_GPIO_NUM;
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  c.pin_sccb_sda = SIOD_GPIO_NUM; c.pin_sccb_scl = SIOC_GPIO_NUM;
#else
  c.pin_sscb_sda = SIOD_GPIO_NUM; c.pin_sscb_scl = SIOC_GPIO_NUM;
#endif
  c.pin_pwdn = PWDN_GPIO_NUM; c.pin_reset = RESET_GPIO_NUM;
  c.xclk_freq_hz = 20000000; c.pixel_format = PIXFORMAT_JPEG;
  c.frame_size = FRAME_SIZE; c.jpeg_quality = JPEG_QUALITY;
  c.fb_count = 2; c.grab_mode = CAMERA_GRAB_LATEST; c.fb_location = CAMERA_FB_IN_PSRAM;
  if (esp_camera_init(&c) != ESP_OK) {
    Serial.println("Error camara. Revisa cable plano y alimentacion. Reiniciando...");
    delay(3000);
    ESP.restart();
  }
  sensor_t* s = esp_camera_sensor_get();
  s->set_vflip(s, CAM_VFLIP); s->set_hmirror(s, CAM_HMIRROR);

#if MODO_AP
  WiFi.mode(WIFI_AP);
  WiFi.setSleep(false);
  WiFi.setTxPower(WIFI_POWER_19_5dBm);
  WiFi.softAP(AP_SSID, AP_PASS, 1, 0, 2);   // canal 1, visible, max 2 clientes
  Serial.print("\nRed del carro: "); Serial.print(AP_SSID);
  Serial.print("  |  IP del carro: "); Serial.println(WiFi.softAPIP());
#else
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.setAutoReconnect(true);
  WiFi.setTxPower(WIFI_POWER_19_5dBm);
  WiFi.begin(SSID, PASS);
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED) {
    delay(400); Serial.print(".");
    if (millis() - t0 > 20000) {
      Serial.println("\nNo conecto WiFi. Reiniciando...");
      ESP.restart();
    }
  }
  Serial.print("\nIP del carro: "); Serial.println(IP_CARRO());
#endif

  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  cfg.max_open_sockets = 4;
  cfg.lru_purge_enable = true;
  cfg.recv_wait_timeout = 3;
  cfg.send_wait_timeout = 3;
  httpd_handle_t srv = NULL;
  httpd_uri_t u1 = {"/capture", HTTP_GET, captureHandler, NULL};
  httpd_uri_t u2 = {"/cmd",     HTTP_GET, cmdHandler,     NULL};
  httpd_uri_t u3 = {"/status",  HTTP_GET, statusHandler,  NULL};
  httpd_uri_t u5 = {"/test",    HTTP_GET, testHandler,    NULL};
  httpd_uri_t u6 = {"/flip",    HTTP_GET, flipHandler,    NULL};
  httpd_uri_t u7 = {"/speed",   HTTP_GET, speedHandler,   NULL};
  if (httpd_start(&srv, &cfg) == ESP_OK) {
    httpd_register_uri_handler(srv, &u1);
    httpd_register_uri_handler(srv, &u2);
    httpd_register_uri_handler(srv, &u3);
    httpd_register_uri_handler(srv, &u5);
    httpd_register_uri_handler(srv, &u6);
    httpd_register_uri_handler(srv, &u7);
  } else Serial.println("No se pudo iniciar servidor 80");

  httpd_config_t cfg2 = HTTPD_DEFAULT_CONFIG();
  cfg2.server_port = STREAM_PORT;
  cfg2.ctrl_port += 1;
  cfg2.max_open_sockets = 3;
  cfg2.lru_purge_enable = true;
  cfg2.recv_wait_timeout = 3;
  cfg2.send_wait_timeout = 3;
  httpd_handle_t srv2 = NULL;
  httpd_uri_t u4 = {"/stream", HTTP_GET, streamHandler, NULL};
  if (httpd_start(&srv2, &cfg2) == ESP_OK) httpd_register_uri_handler(srv2, &u4);
  else Serial.println("No se pudo iniciar servidor stream");
  Serial.print("Stream: http://"); Serial.print(IP_CARRO()); Serial.println(":81/stream");
  Serial.print("Prueba motores: http://"); Serial.print(IP_CARRO()); Serial.println("/test");
  Serial.print("Cambiar velocidad: http://"); Serial.print(IP_CARRO()); Serial.println("/speed?p=150");
  Serial.print("Corregir camara: http://"); Serial.print(IP_CARRO()); Serial.println("/flip?v=0  (o ?v=1)");
}

void loop() {
  if (millis() - lastCmd > FAILSAFE_MS) drive('S');
#if !MODO_AP
  static unsigned long lastTry = 0;
  if (WiFi.status() != WL_CONNECTED && millis() - lastTry > 5000) {
    lastTry = millis(); drive('S'); WiFi.reconnect();
  }
#endif
  delay(20);
}
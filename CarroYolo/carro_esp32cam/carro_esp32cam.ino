// Carro ESP32-CAM (AI Thinker) + L298N  — versión para YOLOv8
// Endpoints:  GET /capture            -> foto JPEG (VGA 640x480)
//             GET /cmd?d=F|B|L|R|S    -> F adelante, B atrás, L izquierda, R derecha, S alto
//             GET /status             -> "ok"
// Si no llega ningún comando en FAILSAFE_MS, el carro se detiene solo.
#include "esp_camera.h"
#include <WiFi.h>
#include <string.h>
#include "esp_http_server.h"
#include "soc/soc.h"
#include "soc/rtc_cntl_reg.h"

const char* SSID = "TU_WIFI";        // red de 2.4 GHz
const char* PASS = "TU_PASSWORD";

#define FRAME_SIZE   FRAMESIZE_VGA   // FRAMESIZE_QVGA (320x240) si la red va lenta
#define CAM_VFLIP    0               // pon 1 si la imagen sale de cabeza
#define CAM_HMIRROR  0
#define FAILSAFE_MS  800

// L298N (ENA y ENB con sus jumpers puestos)
#define IN1 14   // motor izquierdo
#define IN2 15
#define IN3 13   // motor derecho
#define IN4 12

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

unsigned long lastCmd = 0;

void drive(char c) {
  bool a1 = 0, a2 = 0, b1 = 0, b2 = 0;
  switch (c) {
    case 'F': a1 = 1; b1 = 1; break;
    case 'B': a2 = 1; b2 = 1; break;
    case 'L': a2 = 1; b1 = 1; break;   // gira en su eje a la izquierda
    case 'R': a1 = 1; b2 = 1; break;   // gira en su eje a la derecha
  }
  digitalWrite(IN1, a1); digitalWrite(IN2, a2);
  digitalWrite(IN3, b1); digitalWrite(IN4, b2);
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

static esp_err_t cmdHandler(httpd_req_t* req) {
  char q[32], v[4];
  if (httpd_req_get_url_query_str(req, q, sizeof(q)) == ESP_OK &&
      httpd_query_key_value(q, "d", v, sizeof(v)) == ESP_OK) {
    drive(v[0]);
  }
  httpd_resp_send(req, "ok", 2);
  return ESP_OK;
}

static esp_err_t statusHandler(httpd_req_t* req) {
  httpd_resp_send(req, "ok", 2);
  return ESP_OK;
}

void setup() {
  WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, 0);   // evita reinicios por caídas de voltaje
  Serial.begin(115200);
  int pins[] = {IN1, IN2, IN3, IN4};
  for (int p : pins) { pinMode(p, OUTPUT); digitalWrite(p, LOW); }

  camera_config_t c;
  memset(&c, 0, sizeof(c));
  c.ledc_channel = LEDC_CHANNEL_0; c.ledc_timer = LEDC_TIMER_0;
  c.pin_d0 = Y2_GPIO_NUM; c.pin_d1 = Y3_GPIO_NUM; c.pin_d2 = Y4_GPIO_NUM; c.pin_d3 = Y5_GPIO_NUM;
  c.pin_d4 = Y6_GPIO_NUM; c.pin_d5 = Y7_GPIO_NUM; c.pin_d6 = Y8_GPIO_NUM; c.pin_d7 = Y9_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM; c.pin_pclk = PCLK_GPIO_NUM; c.pin_vsync = VSYNC_GPIO_NUM;
  c.pin_href = HREF_GPIO_NUM;
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  c.pin_sccb_sda = SIOD_GPIO_NUM; c.pin_sccb_scl = SIOC_GPIO_NUM;   // core 3.x
#else
  c.pin_sscb_sda = SIOD_GPIO_NUM; c.pin_sscb_scl = SIOC_GPIO_NUM;   // core 2.x
#endif
  c.pin_pwdn = PWDN_GPIO_NUM; c.pin_reset = RESET_GPIO_NUM;
  c.xclk_freq_hz = 20000000; c.pixel_format = PIXFORMAT_JPEG;
  c.frame_size = FRAME_SIZE; c.jpeg_quality = 12;
  c.fb_count = 2; c.grab_mode = CAMERA_GRAB_LATEST; c.fb_location = CAMERA_FB_IN_PSRAM;
  if (esp_camera_init(&c) != ESP_OK) { Serial.println("Error al iniciar la camara"); return; }
  sensor_t* s = esp_camera_sensor_get();
  s->set_vflip(s, CAM_VFLIP); s->set_hmirror(s, CAM_HMIRROR);

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);   // menos latencia
  WiFi.begin(SSID, PASS);
  while (WiFi.status() != WL_CONNECTED) { delay(400); Serial.print("."); }
  Serial.print("\nIP del carro: "); Serial.println(WiFi.localIP());

  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  httpd_handle_t srv = NULL;
  httpd_uri_t u1 = {"/capture", HTTP_GET, captureHandler, NULL};
  httpd_uri_t u2 = {"/cmd", HTTP_GET, cmdHandler, NULL};
  httpd_uri_t u3 = {"/status", HTTP_GET, statusHandler, NULL};
  if (httpd_start(&srv, &cfg) == ESP_OK) {
    httpd_register_uri_handler(srv, &u1);
    httpd_register_uri_handler(srv, &u2);
    httpd_register_uri_handler(srv, &u3);
  }
}

void loop() {
  if (millis() - lastCmd > FAILSAFE_MS) drive('S');          // failsafe
  static unsigned long lastTry = 0;
  if (WiFi.status() != WL_CONNECTED && millis() - lastTry > 5000) {   // reconexión
    lastTry = millis(); drive('S'); WiFi.reconnect();
  }
  delay(20);
}

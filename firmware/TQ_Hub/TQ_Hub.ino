// ============================================================================
// TABLE QUEST - HUB  (ESP32-S3 DevKit; any ESP32 works)
//
// A radio link between the computer (USB) and the handheld controllers
// (ESP-NOW). No game logic: the Python program on the computer runs the game.
//
// USB serial lines, fields separated by TAB. In text, the two characters \n
// mean a new line. Controllers are addressed by MAC, 12 hex digits, or ALL.
//
// Computer -> hub
//   HELLO                                     answer: @HUB, then @CTRL for each controller
//   SCREEN mac kind buzz flags a b title text answer: @SEQ mac seq
//   BUZZ mac pattern
//   FORGET mac                                drop a controller from the list
//
// Hub -> computer (lines starting with @; anything else is log text)
//   @HUB fw protocol
//   @CTRL mac here(0/1) battery_mV shown_seq  (new controller, and every 2 s)
//   @SEQ mac seq
//   @SHOWN mac seq                            the controller is showing it
//   @RESP mac seq value hub_ms                an answer (sent again if it changes)
//   @ERR message
//
// Arduino IDE: "ESP32S3 Dev Module" (not Octal), LEFT USB port. Works with USB CDC
// On Boot either Enabled or Disabled.
// No extra libraries.
// ============================================================================
#include <Arduino.h>
#include <WiFi.h>
#include <esp_now.h>
#include <esp_random.h>
#include <esp_wifi.h>

#include "tq_protocol.h"

// Always talk over the native USB port, whatever "USB CDC On Boot" is set to.
#if ARDUINO_USB_CDC_ON_BOOT
#define LINK Serial
#elif defined(ARDUINO_USB_MODE) && ARDUINO_USB_MODE
#include "HWCDC.h"
static HWCDC usbLink;  // the core only makes one when CDC On Boot is enabled
#define LINK usbLink
#else
#define LINK Serial
#endif

static const uint8_t HUB_FW = 1;
static const int PIN_LED = 6;          // optional activity LED (-1 = none)
static const uint8_t MAX_CTRL = 12;
static const uint32_t ABSENT_MS = 5000;
static const uint8_t BCAST[6] = {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};

struct Ctrl {
  bool used;
  uint8_t mac[6];
  uint32_t lastSeen;
  uint16_t battMv, shown, bootId;
  uint8_t pkt[250];
  uint8_t len;            // 0 = no screen
  uint16_t seq;
  uint32_t lastSend;
  bool haveResp;
  uint16_t respSeq;
  int16_t respValue;
  uint8_t buzzId, buzzPattern, buzzLeft;
  uint32_t buzzAt;
};
static Ctrl ctrls[MAX_CTRL];

struct RxItem { uint8_t mac[6]; tq::Hello h; uint32_t at; };
static QueueHandle_t rxQueue;
static uint16_t nextSeq = 1;  // starts random in setup(), so a restarted hub never repeats an old number
static uint32_t pingSeq = 0, lastPing = 0, lastStatus = 0, ledOff = 0;
static char line[800];
static uint16_t lineLen = 0;

// ---------------------------------------------------------------- helpers
static void macStr(const uint8_t *m, char *out) {
  sprintf(out, "%02X%02X%02X%02X%02X%02X", m[0], m[1], m[2], m[3], m[4], m[5]);
}
static bool parseMac(const char *s, uint8_t *m) {
  if (strlen(s) != 12) return false;
  for (int i = 0; i < 6; i++) {
    char b[3] = {s[i * 2], s[i * 2 + 1], 0};
    char *end;
    m[i] = (uint8_t)strtoul(b, &end, 16);
    if (*end) return false;
  }
  return true;
}
static Ctrl *findCtrl(const uint8_t *m) {
  for (auto &c : ctrls) if (c.used && !memcmp(c.mac, m, 6)) return &c;
  return nullptr;
}
static void blink() {
  if (PIN_LED < 0) return;
  digitalWrite(PIN_LED, HIGH);
  ledOff = millis() + 15;
}
static void printCtrl(Ctrl &c, uint32_t now) {
  char m[13];
  macStr(c.mac, m);
  LINK.printf("@CTRL\t%s\t%d\t%u\t%u\n", m, now - c.lastSeen < ABSENT_MS ? 1 : 0, c.battMv, c.shown);
}

// ---------------------------------------------------------------- radio
static void onRecv(const esp_now_recv_info_t *info, const uint8_t *data, int len) {
  if (!tq::header(data, len, tq::MSG_HELLO, sizeof(tq::Hello))) return;
  RxItem it;
  memcpy(it.mac, info->src_addr, 6);
  memcpy(&it.h, data, sizeof(it.h));
  it.at = millis();
  xQueueSend(rxQueue, &it, 0);
}

static Ctrl *addCtrl(const uint8_t *m, uint32_t now) {
  Ctrl *slot = nullptr;
  for (auto &c : ctrls) if (!c.used) { slot = &c; break; }
  if (!slot) {  // full: reuse the one silent the longest
    for (auto &c : ctrls) if (!slot || now - c.lastSeen > now - slot->lastSeen) slot = &c;
    esp_now_del_peer(slot->mac);
  }
  memset(slot, 0, sizeof(*slot));
  slot->used = true;
  memcpy(slot->mac, m, 6);
  esp_now_peer_info_t p = {};
  memcpy(p.peer_addr, m, 6);
  p.channel = 0;
  p.ifidx = WIFI_IF_STA;
  esp_now_add_peer(&p);
  return slot;
}

static void handleHello(const RxItem &it) {
  Ctrl *c = findCtrl(it.mac);
  bool isNew = !c;
  if (!c) c = addCtrl(it.mac, it.at);
  c->lastSeen = it.at;
  c->battMv = it.h.battMv;
  if (it.h.bootId != c->bootId) {  // rebooted: it lost its screen, send it again
    c->bootId = it.h.bootId;
    c->lastSend = 0;
  }
  char m[13];
  macStr(c->mac, m);
  if (isNew) printCtrl(*c, it.at);
  if (it.h.screenSeq != c->shown) {
    c->shown = it.h.screenSeq;
    if (c->shown && c->shown == c->seq) LINK.printf("@SHOWN\t%s\t%u\n", m, c->shown);
  }
  if (it.h.respSeq &&
      (!c->haveResp || it.h.respSeq != c->respSeq || it.h.respValue != c->respValue)) {
    c->haveResp = true;
    c->respSeq = it.h.respSeq;
    c->respValue = it.h.respValue;
    LINK.printf("@RESP\t%s\t%u\t%d\t%lu\n", m, c->respSeq, c->respValue, (unsigned long)it.at);
  }
  blink();
}

// ---------------------------------------------------------------- commands
static int split(char *s, char *f[], int maxf) {
  int n = 0;
  f[n++] = s;
  for (char *c = s; *c && n < maxf; c++)
    if (*c == '\t') { *c = 0; f[n++] = c + 1; }
  return n;
}

static size_t decodeText(const char *in, char *out, size_t max) {
  size_t o = 0;
  for (const char *c = in; *c && o < max; c++) {
    if (c[0] == '\\' && c[1] == 'n') { out[o++] = '\n'; c++; }
    else if ((uint8_t)*c >= 32 && (uint8_t)*c < 127) out[o++] = *c;
  }
  return o;
}

static void setScreen(Ctrl &c, uint16_t seq, char *f[]) {
  tq::ScreenHdr h = {};
  h.magic0 = tq::MAGIC0; h.magic1 = tq::MAGIC1; h.version = tq::VERSION; h.type = tq::MSG_SCREEN;
  h.seq = seq;
  h.kind = (uint8_t)atoi(f[2]);
  h.buzz = (uint8_t)atoi(f[3]);
  h.flags = (uint8_t)atoi(f[4]);
  h.a = (int16_t)atoi(f[5]);
  h.b = (int16_t)atoi(f[6]);
  decodeText(f[7], h.title, tq::TITLE_LEN - 1);
  memcpy(c.pkt, &h, sizeof h);
  size_t tl = decodeText(f[8], (char *)c.pkt + sizeof h, tq::TEXT_MAX);
  c.len = sizeof h + tl;
  c.seq = seq;
  c.lastSend = 0;
}

static void handleLine(char *ln, uint32_t now) {
  char *f[12];
  int n = split(ln, f, 12);
  uint8_t m[6];
  bool all = n >= 2 && !strcmp(f[1], "ALL");
  if (!strcmp(f[0], "HELLO")) {
    LINK.printf("@HUB\t%u\t%u\n", HUB_FW, tq::VERSION);
    for (auto &c : ctrls) if (c.used) printCtrl(c, now);
  } else if (!strcmp(f[0], "SCREEN") && n >= 9) {
    if (!all && !parseMac(f[1], m)) { LINK.println("@ERR\tbad mac"); return; }
    Ctrl *c = all ? nullptr : findCtrl(m);
    if (!all && !c) { LINK.printf("@ERR\tunknown controller %s\n", f[1]); return; }
    uint16_t seq = nextSeq++;
    if (!nextSeq) nextSeq = 1;
    if (all) { for (auto &x : ctrls) if (x.used) setScreen(x, seq, f); }
    else setScreen(*c, seq, f);
    LINK.printf("@SEQ\t%s\t%u\n", f[1], seq);
  } else if (!strcmp(f[0], "BUZZ") && n >= 3) {
    if (!all && !parseMac(f[1], m)) { LINK.println("@ERR\tbad mac"); return; }
    for (auto &x : ctrls) {
      if (!x.used || (!all && memcmp(x.mac, m, 6))) continue;
      x.buzzId++;
      x.buzzPattern = (uint8_t)atoi(f[2]);
      x.buzzLeft = 3;
      x.buzzAt = 0;
    }
  } else if (!strcmp(f[0], "FORGET") && n >= 2 && parseMac(f[1], m)) {
    Ctrl *c = findCtrl(m);
    if (c) { esp_now_del_peer(c->mac); c->used = false; }
  } else if (f[0][0]) {
    LINK.printf("@ERR\tunknown command %s\n", f[0]);
  }
}

// ---------------------------------------------------------------- setup / loop
void setup() {
  LINK.setRxBufferSize(4096);
  LINK.begin(115200);
  if (PIN_LED >= 0) pinMode(PIN_LED, OUTPUT);
  rxQueue = xQueueCreate(32, sizeof(RxItem));
  nextSeq = 1 + esp_random() % 60000;

  WiFi.mode(WIFI_STA);
  WiFi.disconnect();
  WiFi.setSleep(false);
  esp_wifi_set_promiscuous(true);
  esp_wifi_set_channel(tq::CHANNEL, WIFI_SECOND_CHAN_NONE);
  esp_wifi_set_promiscuous(false);
  esp_wifi_set_max_tx_power(60);  // 15 dBm is plenty indoors
  if (esp_now_init() != ESP_OK) LINK.println("@ERR\tESP-NOW failed to start");
  esp_now_register_recv_cb(onRecv);
  esp_now_peer_info_t p = {};
  memcpy(p.peer_addr, BCAST, 6);
  p.ifidx = WIFI_IF_STA;
  esp_now_add_peer(&p);
  delay(200);
  LINK.printf("@HUB\t%u\t%u\n", HUB_FW, tq::VERSION);
}

void loop() {
  uint32_t now = millis();

  RxItem it;
  while (xQueueReceive(rxQueue, &it, 0) == pdTRUE) handleHello(it);

  while (LINK.available()) {
    int ch = LINK.read();
    if (ch == '\r') continue;
    if (ch == '\n') { line[lineLen] = 0; if (lineLen) handleLine(line, now); lineLen = 0; }
    else if (lineLen < sizeof(line) - 1) line[lineLen++] = (char)ch;
  }

  if (now - lastPing >= 500) {
    lastPing = now;
    tq::HubPing hp = {tq::MAGIC0, tq::MAGIC1, tq::VERSION, tq::MSG_HUBPING, HUB_FW, pingSeq++};
    esp_now_send(BCAST, (uint8_t *)&hp, sizeof hp);
  }

  for (auto &c : ctrls) {
    if (!c.used) continue;
    bool here = now - c.lastSeen < ABSENT_MS;
    if (c.len && c.shown != c.seq) {  // repeat until the controller shows it
      uint32_t every = here ? 200 : 1000;
      if (!c.lastSend || now - c.lastSend >= every) { c.lastSend = now; esp_now_send(c.mac, c.pkt, c.len); }
    }
    if (c.buzzLeft && (!c.buzzAt || now - c.buzzAt >= 60)) {
      c.buzzAt = now;
      c.buzzLeft--;
      tq::Buzz b = {tq::MAGIC0, tq::MAGIC1, tq::VERSION, tq::MSG_BUZZ, c.buzzId, c.buzzPattern};
      esp_now_send(c.mac, (uint8_t *)&b, sizeof b);
    }
  }

  if (now - lastStatus >= 2000) {
    lastStatus = now;
    for (auto &c : ctrls) if (c.used) printCtrl(c, now);
  }
  if (ledOff && (int32_t)(now - ledOff) >= 0) { digitalWrite(PIN_LED, LOW); ledOff = 0; }
  delay(1);
}

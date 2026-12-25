// ============================================================================
// TABLE QUEST - HANDHELD CONTROLLER (XIAO ESP32C3, the Crash Landing scanners)
//
// Shows whatever the computer sends through the hub: text, menus, dice,
// letter and number pickers, buzzer. Sends back the player's answers.
//
// Controls (depend on the screen)
//   UP / DOWN     move in a menu, scroll text, +/-5 letters, +/-10 numbers
//   LEFT / RIGHT  previous / next letter, -/+1 number
//   CENTER        choose / OK
//   TRIGGER       roll dice / buzz in
//
// Same wiring as the scanners: TRIG 4, CENTER 5, UP 20, DOWN 9, LEFT 2,
// RIGHT 21, OLED SDA 6 / SCL 7, haptic 10, battery divider on 3.
// Arduino IDE: board XIAO_ESP32C3, USB CDC On Boot: Enabled. Library: U8g2.
// Keep tq_protocol.h next to this file.
// ============================================================================
#include <Arduino.h>
#include <U8g2lib.h>
#include <WiFi.h>
#include <Wire.h>
#include <esp_now.h>
#include <esp_random.h>
#include <esp_wifi.h>

#include "tq_protocol.h"

static const uint8_t FW = 1;
static const uint8_t PIN_SDA = 6, PIN_SCL = 7, PIN_HAPTIC = 10, PIN_BATT = 3;
enum Btn : uint8_t { B_TRIG, B_CENTER, B_UP, B_DOWN, B_LEFT, B_RIGHT, NUM_BTN };
static const uint8_t BTN_PIN[NUM_BTN] = {4, 5, 20, 9, 2, 21};
static const uint8_t HAPTIC_MAX = 255;  // lower if the motor is too strong
static const uint32_t HUB_TIMEOUT_MS = 3000;
static const uint8_t COLS = 21;         // 6x10 font characters per line
static const uint8_t MAX_LINES = 24;

// ---------------------------------------------------------------- types
struct BtnState { bool down, last, evt; uint32_t changed, pressedAt, repeatAt; };

// ---------------------------------------------------------------- globals
U8G2_SSD1306_128X64_NONAME_F_HW_I2C oled(U8G2_R0, U8X8_PIN_NONE);
static BtnState btn[NUM_BTN];

static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
static uint8_t rxScreen[250];
static volatile int rxScreenLen = 0;
static volatile uint8_t rxBuzzId = 0, rxBuzzPat = 0;
static volatile bool rxBuzzNew = false;
static volatile uint32_t hubSeenMs = 0;
static uint8_t hubMac[6];
static volatile bool hubMacNew = false;
static bool hubPeer = false;

static uint8_t myMac[6];
static uint16_t bootId;
static uint16_t battMv = 0;

// current screen
static tq::ScreenHdr scr = {};
static char text[tq::TEXT_MAX + 1];
static char lines[MAX_LINES][COLS + 1];
static uint8_t nLines = 0;
static uint32_t screenAt = 0;
static int cursor = 0, scroll = 0;
static bool answered = false;
static uint16_t respSeq = 0;
static int16_t respValue = 0;
static uint8_t lastBuzzId = 0;
static bool helloNow = true;
static uint32_t lastHello = 0;

// dice
static uint32_t rollAt = 0;
static int dice[4], diceTotal = 0;
static const uint32_t ROLL_MS = 1200;

// haptics
static uint8_t pat = tq::PAT_NONE;
static uint32_t patAt = 0;

// ---------------------------------------------------------------- buttons
static void readButtons() {
  uint32_t now = millis();
  for (uint8_t i = 0; i < NUM_BTN; i++) {
    BtnState &b = btn[i];
    bool r = digitalRead(BTN_PIN[i]) == LOW;
    if (r != b.last) { b.last = r; b.changed = now; }
    if (now - b.changed > 20 && r != b.down) {
      b.down = r;
      if (r) { b.evt = true; b.pressedAt = now; b.repeatAt = now + 400; }
    }
    // held direction keys repeat
    if (b.down && i >= B_UP && now >= b.repeatAt) { b.evt = true; b.repeatAt = now + 120; }
  }
}
static bool pressed(uint8_t i) { bool e = btn[i].evt; btn[i].evt = false; return e; }
static void clearButtons() { for (auto &b : btn) b.evt = false; }

// ---------------------------------------------------------------- haptics
static void motor(uint8_t v) { analogWrite(PIN_HAPTIC, (uint16_t)v * HAPTIC_MAX / 255); }
static void play(uint8_t p) { pat = p; patAt = millis(); }

static void updateHaptics() {
  uint32_t t = millis() - patAt;
  uint8_t v = 0;
  bool done = false;
  switch (pat) {
    case tq::PAT_BLIP: v = t < 40 ? 255 : 0; done = t >= 40; break;
    case tq::PAT_DOUBLE: v = (t < 60 || (t >= 140 && t < 200)) ? 255 : 0; done = t >= 200; break;
    case tq::PAT_LONG: v = t < 600 ? 255 : 0; done = t >= 600; break;
    case tq::PAT_TRIPLE: v = (t < 480 && (t / 80) % 2 == 0) ? 255 : 0; done = t >= 480; break;
    case tq::PAT_UP: v = t < 500 ? 90 + 165 * t / 500 : 0; done = t >= 600; break;
    case tq::PAT_DOWN: v = t < 500 ? 255 - 165 * t / 500 : 0; done = t >= 600; break;
    case tq::PAT_DICE: {  // rattle: random clicks, slowing down
      uint32_t slot = t / 35;
      uint32_t h = (slot * 2654435761u) >> 16;
      bool click = (h % (2 + t / 300)) == 0;
      v = (t < ROLL_MS && click && (t % 35) < 18) ? 255 : 0;
      done = t >= ROLL_MS;
      break;
    }
    case tq::PAT_HEARTBEAT: {
      uint32_t b = t % 700;
      v = (t < 2100 && (b < 50 || (b >= 150 && b < 200))) ? 200 : 0;
      done = t >= 2100;
      break;
    }
    default: done = true; break;
  }
  motor(v);
  if (done) pat = tq::PAT_NONE;
}

// ---------------------------------------------------------------- text layout
static void wrapText() {
  nLines = 0;
  const char *p = text;
  while (*p && nLines < MAX_LINES) {
    const char *end = p;
    while (*end && *end != '\n' && end - p < COLS) end++;
    const char *cut = end;
    if (*end && *end != '\n') {  // too long: break at the last space
      const char *sp = end;
      while (sp > p && *sp != ' ') sp--;
      if (sp > p) cut = sp;
    }
    size_t n = cut - p;
    memcpy(lines[nLines], p, n);
    lines[nLines][n] = 0;
    nLines++;
    p = cut;
    if (*p == ' ' || *p == '\n') p++;
  }
}

// options are one per line, cut to fit
static void splitOptions() {
  nLines = 0;
  const char *p = text;
  while (*p && nLines < MAX_LINES) {
    const char *end = strchr(p, '\n');
    size_t n = end ? (size_t)(end - p) : strlen(p);
    size_t keep = n > COLS - 2 ? COLS - 2 : n;
    memcpy(lines[nLines], p, keep);
    lines[nLines][keep] = 0;
    nLines++;
    p += n;
    if (*p == '\n') p++;
  }
}

// ---------------------------------------------------------------- radio
static void onRecv(const esp_now_recv_info_t *info, const uint8_t *d, int len) {
  if (tq::header(d, len, tq::MSG_HUBPING, sizeof(tq::HubPing))) {
    portENTER_CRITICAL(&mux);
    if (memcmp(hubMac, info->src_addr, 6)) { memcpy(hubMac, info->src_addr, 6); hubMacNew = true; }
    hubSeenMs = millis();
    portEXIT_CRITICAL(&mux);
  } else if (tq::header(d, len, tq::MSG_SCREEN, sizeof(tq::ScreenHdr))) {
    portENTER_CRITICAL(&mux);
    memcpy(rxScreen, d, len);
    rxScreenLen = len;
    hubSeenMs = millis();
    portEXIT_CRITICAL(&mux);
  } else if (tq::header(d, len, tq::MSG_BUZZ, sizeof(tq::Buzz))) {
    const tq::Buzz *b = (const tq::Buzz *)d;
    portENTER_CRITICAL(&mux);
    rxBuzzId = b->id;
    rxBuzzPat = b->pattern;
    rxBuzzNew = true;
    portEXIT_CRITICAL(&mux);
  }
}

static void radioBegin() {
  WiFi.mode(WIFI_STA);
  WiFi.disconnect();
  esp_wifi_set_promiscuous(true);
  esp_wifi_set_channel(tq::CHANNEL, WIFI_SECOND_CHAN_NONE);
  esp_wifi_set_promiscuous(false);
  esp_wifi_get_mac(WIFI_IF_STA, myMac);
  if (esp_now_init() != ESP_OK) Serial.println("ESP-NOW failed");
  esp_now_register_recv_cb(onRecv);
}

static void sendHello() {
  if (!hubPeer) return;
  tq::Hello h = {tq::MAGIC0, tq::MAGIC1, tq::VERSION, tq::MSG_HELLO, bootId, scr.seq, respSeq,
                 respValue, battMv, FW};
  esp_now_send(hubMac, (uint8_t *)&h, sizeof h);
}

static void answer(int16_t v) {
  if (answered && (scr.flags & tq::FLAG_LOCK)) return;
  answered = true;
  respSeq = scr.seq;
  respValue = v;
  helloNow = true;
}

// new screen arrived (copied out of the radio buffer)
static void takeScreen(const uint8_t *d, int len) {
  const tq::ScreenHdr *h = (const tq::ScreenHdr *)d;
  if (h->seq == scr.seq) return;  // a repeat
  memcpy(&scr, h, sizeof scr);
  scr.title[tq::TITLE_LEN - 1] = 0;
  int tl = len - (int)sizeof(tq::ScreenHdr);
  memcpy(text, d + sizeof(tq::ScreenHdr), tl);
  text[tl] = 0;
  if (scr.kind == tq::SK_CHOICE || scr.kind == tq::SK_LETTERS) splitOptions();
  else wrapText();
  screenAt = millis();
  cursor = 0;
  scroll = 0;
  answered = false;
  rollAt = 0;
  if (scr.kind == tq::SK_NUMBER) cursor = scr.a;
  clearButtons();
  if (scr.buzz) play(scr.buzz);
  helloNow = true;
}

static void pollRadio() {
  static uint8_t buf[250];
  int len = 0;
  bool newMac = false, buzz = false;
  uint8_t bid = 0, bpat = 0;
  portENTER_CRITICAL(&mux);
  if (rxScreenLen) { len = rxScreenLen; memcpy(buf, rxScreen, len); rxScreenLen = 0; }
  if (hubMacNew) { newMac = true; hubMacNew = false; }
  if (rxBuzzNew) { buzz = true; bid = rxBuzzId; bpat = rxBuzzPat; rxBuzzNew = false; }
  portEXIT_CRITICAL(&mux);
  if (newMac) {
    if (hubPeer) esp_now_del_peer(hubMac);
    esp_now_peer_info_t p = {};
    memcpy(p.peer_addr, hubMac, 6);
    p.ifidx = WIFI_IF_STA;
    hubPeer = esp_now_add_peer(&p) == ESP_OK;
    helloNow = true;
  }
  if (len) takeScreen(buf, len);
  if (buzz && bid != lastBuzzId) { lastBuzzId = bid; play(bpat); }
}
static bool hubHere() { return hubSeenMs && millis() - hubSeenMs < HUB_TIMEOUT_MS; }

// ---------------------------------------------------------------- battery
static void updateBattery() {
  static uint32_t last = 0;
  if (last && millis() - last < 3000) return;
  last = millis();
  uint32_t sum = 0;
  for (int i = 0; i < 8; i++) sum += analogReadMilliVolts(PIN_BATT);
  uint16_t mv = (uint16_t)(sum / 8 * 2);
  battMv = mv < 2500 ? 0 : mv;
}

// ---------------------------------------------------------------- input per screen
static void handleInput() {
  uint32_t now = millis();
  int maxScroll = 0;
  switch (scr.kind) {
    case tq::SK_WAIT:
    case tq::SK_TEXT: {
      int visible = (scr.kind == tq::SK_TEXT && (scr.flags & tq::FLAG_ACK)) ? 3 : 4;
      maxScroll = nLines > visible ? nLines - visible : 0;
      if (pressed(B_UP) && scroll > 0) scroll--;
      if (pressed(B_DOWN) && scroll < maxScroll) scroll++;
      if (scr.kind == tq::SK_TEXT && (scr.flags & tq::FLAG_ACK) && pressed(B_CENTER) && !answered) {
        answer(1);
        play(tq::PAT_BLIP);
      }
      break;
    }
    case tq::SK_CHOICE:
      if (!nLines) break;
      if (answered && (scr.flags & tq::FLAG_LOCK)) break;
      if (pressed(B_UP)) { cursor = (cursor + nLines - 1) % nLines; play(tq::PAT_BLIP); }
      if (pressed(B_DOWN)) { cursor = (cursor + 1) % nLines; play(tq::PAT_BLIP); }
      if (pressed(B_CENTER)) { answer(cursor); play(tq::PAT_DOUBLE); }
      break;
    case tq::SK_DICE:
      if (!rollAt && !answered && pressed(B_TRIG)) {
        int sides = scr.a > 1 ? scr.a : 20, count = constrain(scr.b, 1, 4);
        diceTotal = 0;
        for (int i = 0; i < count; i++) { dice[i] = 1 + esp_random() % sides; diceTotal += dice[i]; }
        rollAt = now;
        play(tq::PAT_DICE);
      }
      if (rollAt && !answered && now - rollAt >= ROLL_MS) {
        answer(diceTotal);
        int sides = scr.a > 1 ? scr.a : 20, count = constrain(scr.b, 1, 4);
        if (count == 1 && sides == 20 && diceTotal == 20) play(tq::PAT_UP);
        else if (count == 1 && sides == 20 && diceTotal == 1) play(tq::PAT_DOWN);
        else play(tq::PAT_BLIP);
      }
      break;
    case tq::SK_LETTERS: {
      int n = strlen(text);
      if (!n || (answered && (scr.flags & tq::FLAG_LOCK))) break;
      if (pressed(B_LEFT)) { cursor = (cursor + n - 1) % n; play(tq::PAT_BLIP); }
      if (pressed(B_RIGHT)) { cursor = (cursor + 1) % n; play(tq::PAT_BLIP); }
      if (pressed(B_UP)) { cursor = (cursor + n - 5 % n) % n; play(tq::PAT_BLIP); }
      if (pressed(B_DOWN)) { cursor = (cursor + 5) % n; play(tq::PAT_BLIP); }
      if (pressed(B_CENTER)) { answer((uint8_t)text[cursor]); play(tq::PAT_DOUBLE); }
      break;
    }
    case tq::SK_NUMBER: {
      if (answered && (scr.flags & tq::FLAG_LOCK)) break;
      int lo = scr.a, hi = scr.b > scr.a ? scr.b : scr.a;
      if (pressed(B_LEFT)) cursor--;
      if (pressed(B_RIGHT)) cursor++;
      if (pressed(B_DOWN)) cursor -= 10;
      if (pressed(B_UP)) cursor += 10;
      cursor = constrain(cursor, lo, hi);
      if (pressed(B_CENTER)) { answer(cursor); play(tq::PAT_DOUBLE); }
      break;
    }
    case tq::SK_BUZZER:
      if (!answered && pressed(B_TRIG)) { answer(1); play(tq::PAT_LONG); }
      break;
  }
  clearButtons();  // nothing carries over to the next screen
}

// ---------------------------------------------------------------- drawing
static void centerStr(int y, const char *s) { oled.drawStr((128 - oled.getStrWidth(s)) / 2, y, s); }

static void drawTitle(const char *right) {
  oled.setFont(u8g2_font_7x14B_tr);
  oled.drawStr(0, 12, scr.title);
  if (right) {
    oled.setFont(u8g2_font_6x10_tr);
    oled.drawStr(128 - oled.getStrWidth(right), 11, right);
  }
}

static void drawLines(int first, int count, int y0) {
  oled.setFont(u8g2_font_6x10_tr);
  for (int i = 0; i < count && first + i < nLines; i++) oled.drawStr(0, y0 + i * 11, lines[first + i]);
  if (first + count < nLines) oled.drawTriangle(122, y0 + (count - 1) * 11 - 6, 127, y0 + (count - 1) * 11 - 6, 124, y0 + (count - 1) * 11 - 2);
}

static void drawWaiting() {
  oled.setFont(u8g2_font_7x14B_tr);
  oled.drawStr(0, 12, "TABLE QUEST");
  oled.setFont(u8g2_font_6x10_tr);
  static const char *dots[] = {"", ".", "..", "..."};
  char b[32];
  if (!hubHere()) snprintf(b, sizeof b, "Looking for hub%s", dots[(millis() / 400) % 4]);
  else snprintf(b, sizeof b, "Ready%s", dots[(millis() / 400) % 4]);
  oled.drawStr(0, 32, b);
  oled.setFont(u8g2_font_5x7_tr);
  snprintf(b, sizeof b, "ID %02X%02X", myMac[4], myMac[5]);
  oled.drawStr(0, 50, b);
  if (battMv) { snprintf(b, sizeof b, "batt %d%%", constrain((battMv - 3300) / 9, 0, 100)); oled.drawStr(70, 50, b); }
  oled.drawStr(0, 62, hubHere() ? "Waiting for the game" : "Is the hub plugged in?");
}

static void draw() {
  uint32_t now = millis();
  char b[40];
  oled.clearBuffer();
  if (!scr.seq) { drawWaiting(); oled.sendBuffer(); return; }

  switch (scr.kind) {
    case tq::SK_WAIT:
      drawTitle(nullptr);
      drawLines(scroll, 4, 27);
      break;
    case tq::SK_TEXT:
      drawTitle(answered ? "OK" : nullptr);
      if (scr.flags & tq::FLAG_ACK) {
        drawLines(scroll, 3, 27);
        oled.setFont(u8g2_font_5x7_tr);
        centerStr(63, answered ? "- waiting -" : "CENTER = OK");
      } else drawLines(scroll, 4, 27);
      break;
    case tq::SK_CHOICE: {
      char right[8] = "";
      if (scr.a > 0) {
        uint32_t left = (uint32_t)scr.a * 1000, el = now - screenAt;
        uint32_t s = el < left ? (left - el + 999) / 1000 : 0;
        snprintf(right, sizeof right, "%lu", (unsigned long)s);
      }
      drawTitle(right[0] ? right : nullptr);
      int top = cursor < 2 ? 0 : cursor - 2;
      if (top > nLines - 4) top = nLines > 4 ? nLines - 4 : 0;
      oled.setFont(u8g2_font_6x10_tr);
      for (int i = 0; i < 4 && top + i < nLines; i++) {
        int idx = top + i, y = 27 + i * 12;
        bool chosen = answered && respValue == idx;
        if (idx == cursor) { oled.drawBox(0, y - 9, 128, 11); oled.setDrawColor(0); }
        snprintf(b, sizeof b, "%c %s", chosen ? '*' : ' ', lines[idx]);
        oled.drawStr(0, y, b);
        oled.setDrawColor(1);
      }
      break;
    }
    case tq::SK_DICE: {
      int sides = scr.a > 1 ? scr.a : 20, count = constrain(scr.b, 1, 4);
      snprintf(b, sizeof b, count > 1 ? "%dd%d" : "d%d", count > 1 ? count : sides, sides);
      drawTitle(b);
      if (!rollAt) {
        drawLines(0, 2, 27);
        oled.setFont(u8g2_font_7x14B_tr);
        centerStr(58, "PULL TRIGGER");
      } else {
        bool rolling = now - rollAt < ROLL_MS;
        int shown = rolling ? 1 + (int)((now / 60 * 2654435761u) >> 8) % (sides * count) : diceTotal;
        if (rolling && shown < count) shown = count;
        oled.setFont(u8g2_font_logisoso28_tn);
        snprintf(b, sizeof b, "%d", shown);
        centerStr(52, b);
        oled.setFont(u8g2_font_5x7_tr);
        if (!rolling) {
          if (count > 1) {
            int o = 0;
            for (int i = 0; i < count; i++) o += snprintf(b + o, sizeof b - o, i ? "+%d" : "%d", dice[i]);
            centerStr(63, b);
          } else if (sides == 20 && diceTotal == 20) centerStr(63, "NATURAL 20!");
          else if (sides == 20 && diceTotal == 1) centerStr(63, "CRITICAL FAIL");
        }
      }
      break;
    }
    case tq::SK_LETTERS: {
      int n = strlen(text);
      drawTitle(answered ? "SENT" : nullptr);
      if (!n) break;
      oled.setFont(u8g2_font_6x10_tr);
      for (int d = -3; d <= 3; d++) {
        if (!d) continue;
        char c[2] = {text[(cursor + d + n * 4) % n], 0};
        oled.drawStr(61 + d * 17, 42, c);
      }
      oled.drawFrame(48, 18, 32, 32);
      oled.setFont(u8g2_font_logisoso22_tr);
      char c[2] = {text[cursor], 0};
      oled.drawStr(64 - oled.getStrWidth(c) / 2, 45, c);
      oled.setFont(u8g2_font_5x7_tr);
      if (answered) { snprintf(b, sizeof b, "You picked %c", (char)respValue); centerStr(62, b); }
      else centerStr(62, "< > move   CENTER pick");
      break;
    }
    case tq::SK_NUMBER:
      drawTitle(answered ? "SENT" : nullptr);
      drawLines(0, 1, 27);
      oled.setFont(u8g2_font_logisoso22_tr);
      snprintf(b, sizeof b, "%d", cursor);
      centerStr(54, b);
      oled.setFont(u8g2_font_5x7_tr);
      centerStr(63, answered ? "sent - change & CENTER" : "<>  1   ^v  10   CENTER");
      break;
    case tq::SK_BUZZER:
      if (answered) {
        oled.drawBox(0, 0, 128, 64);
        oled.setDrawColor(0);
        oled.setFont(u8g2_font_logisoso22_tr);
        centerStr(44, "BUZZED!");
        oled.setDrawColor(1);
      } else {
        drawTitle(nullptr);
        drawLines(0, 2, 27);
        oled.setFont(u8g2_font_7x14B_tr);
        centerStr(60, "TRIGGER TO BUZZ");
      }
      break;
  }
  if (!hubHere()) {  // lost contact: small "!" top right
    oled.setFont(u8g2_font_5x7_tr);
    oled.drawStr(123, 22, "!");
  }
  oled.sendBuffer();
}

// ---------------------------------------------------------------- setup / loop
void setup() {
  Serial.begin(115200);
  pinMode(PIN_HAPTIC, OUTPUT);
  analogWrite(PIN_HAPTIC, 0);
  for (uint8_t i = 0; i < NUM_BTN; i++) pinMode(BTN_PIN[i], INPUT_PULLUP);
  analogReadResolution(12);
  bootId = (uint16_t)(esp_random() | 1);
  Wire.begin(PIN_SDA, PIN_SCL);
  oled.setBusClock(400000);
  oled.begin();
  radioBegin();
  play(tq::PAT_BLIP);
  Serial.printf("\n=== TABLE QUEST CONTROLLER fw %u  ID %02X%02X%02X%02X%02X%02X ===\n", FW, myMac[0],
                myMac[1], myMac[2], myMac[3], myMac[4], myMac[5]);
}

void loop() {
  uint32_t now = millis();
  readButtons();
  pollRadio();
  updateBattery();
  if (scr.seq) handleInput(); else clearButtons();
  updateHaptics();

  if (helloNow || now - lastHello >= 1000) {
    helloNow = false;
    lastHello = now;
    sendHello();
  }
  static uint32_t lastDraw = 0;
  if (now - lastDraw >= 40) { lastDraw = now; draw(); }
}

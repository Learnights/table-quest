// ============================================================================
// TABLE QUEST - radio protocol between the hub and the handheld controllers
// (keep this file identical in TQ_Hub and TQ_Controller)
//
// ESP-NOW on channel 1. Every message starts with 'T','Q', version, type.
//
//   HUBPING  hub -> all (broadcast), twice a second: "I'm here".
//   HELLO    controller -> hub, once a second and at once when something
//            changes: what it's showing, its latest answer, its battery.
//   SCREEN   hub -> one controller: what to show (text, menu, dice...).
//            The hub repeats it until the controller's HELLO says it's up.
//   BUZZ     hub -> one controller: play a haptic pattern.
//
// Every message carries complete state, so a lost packet is fixed by the next.
// ============================================================================
#pragma once
#include <stdint.h>
#include <string.h>

namespace tq {

constexpr uint8_t MAGIC0 = 'T';
constexpr uint8_t MAGIC1 = 'Q';
constexpr uint8_t VERSION = 1;
constexpr uint8_t CHANNEL = 1;

enum MsgType : uint8_t { MSG_HUBPING = 1, MSG_HELLO = 2, MSG_SCREEN = 3, MSG_BUZZ = 4 };

struct __attribute__((packed)) HubPing {
  uint8_t magic0, magic1, version, type;
  uint8_t hubFw;
  uint32_t seq;
};

struct __attribute__((packed)) Hello {
  uint8_t magic0, magic1, version, type;
  uint16_t bootId;     // random at power-on
  uint16_t screenSeq;  // screen being shown (0 = none yet)
  uint16_t respSeq;    // screen the answer belongs to (0 = no answer yet)
  int16_t respValue;   // menu index / dice total / letter code / number / 1
  uint16_t battMv;     // 0 = unknown
  uint8_t fw;
};

enum ScreenKind : uint8_t {
  SK_WAIT = 0,     // title + text, no answer (UP/DOWN scroll long text)
  SK_TEXT = 1,     // title + text; with FLAG_ACK, CENTER answers 1
  SK_CHOICE = 2,   // title + one option per line; CENTER answers the index (0 = first)
                   //   a = countdown seconds shown (0 = none)
  SK_DICE = 3,     // title + text; TRIGGER rolls b dice with a sides; answers the total
  SK_LETTERS = 4,  // title + allowed characters as text; CENTER answers the character code
  SK_NUMBER = 5,   // title + text; pick a number from a to b; CENTER answers it
  SK_BUZZER = 6,   // title + text; TRIGGER answers 1 straight away
};
constexpr uint8_t FLAG_ACK = 0x01;    // SK_TEXT: wait for CENTER
constexpr uint8_t FLAG_LOCK = 0x02;   // first answer is final

enum Pattern : uint8_t {
  PAT_NONE = 0, PAT_BLIP, PAT_DOUBLE, PAT_LONG, PAT_TRIPLE, PAT_UP, PAT_DOWN, PAT_DICE,
  PAT_HEARTBEAT,  // "your turn": two soft beats, three times
};

constexpr uint8_t TITLE_LEN = 18;  // incl. NUL: 17 characters fit the top strip
struct __attribute__((packed)) ScreenHdr {
  uint8_t magic0, magic1, version, type;
  uint16_t seq;        // never 0; new for every screen
  uint8_t kind;        // ScreenKind
  uint8_t buzz;        // Pattern played when it appears
  uint8_t flags;       // FLAG_*
  int16_t a, b;
  char title[TITLE_LEN];
  // then up to TEXT_MAX bytes of text (not NUL-terminated); '\n' = new line
};
constexpr uint8_t TEXT_MAX = 250 - sizeof(ScreenHdr);

struct __attribute__((packed)) Buzz {
  uint8_t magic0, magic1, version, type;
  uint8_t id;          // new for each buzz so repeats play once
  uint8_t pattern;
};

inline bool header(const uint8_t *d, int len, uint8_t type, int minLen) {
  return len >= minLen && d[0] == MAGIC0 && d[1] == MAGIC1 && d[2] == VERSION && d[3] == type;
}

}  // namespace tq

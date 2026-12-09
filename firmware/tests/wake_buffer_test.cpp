#include "../components/belle_command_mic/microphone/wake_buffer.h"
#include <array>
#include <cassert>
#include <string>
using esphome::belle_command_mic::WakeBuffer;

struct Fixture {
  WakeBuffer b;
  std::array<uint8_t, 16> memory{};
  Fixture() { b.initialise(memory.data(), memory.size(), 3); }
  void audio(std::string s) { b.append(reinterpret_cast<const uint8_t *>(s.data()), s.size()); }
  std::string get(size_t max = 32) {
    uint8_t out[32]; auto n = b.pull(out, max); return std::string(reinterpret_cast<char *>(out), n);
  }
};

int main() {
  Fixture f;
  f.audio("television"); assert(!f.b.arm());
  f.b.enable(true); f.audio("long television line"); f.audio("hey"); assert(f.get().empty());
  assert(f.b.arm()); f.audio(" first"); assert(f.get().empty());
  // The previous Assist microphone can stop while a new request is queued.
  f.b.stop_stream(); assert(f.b.claim()); f.audio(" word");
  assert(!f.b.arm()); assert(f.get().empty()); f.b.release();
  assert(f.get(4) == "hey "); assert(f.get(4) == "firs"); f.audio("s");
  assert(f.get() == "t words"); f.b.stop_stream(); assert(f.get().empty());
  f.audio("s"); f.audio("t"); f.audio("a"); f.audio("rt");
  assert(std::all_of(f.memory.begin() + 3, f.memory.end(), [](uint8_t v){ return v == 0; }));
  assert(f.b.arm()); f.audio("disconnected"); f.b.enable(false);
  assert(std::all_of(f.memory.begin(), f.memory.end(), [](uint8_t v){ return v == 0; }));
  f.audio("private"); assert(!f.b.claim()); f.b.release(); assert(f.get().empty());
  f.b.enable(true); f.audio("new"); assert(f.b.arm()); assert(f.b.claim()); f.b.release();
  assert(f.get() == "new"); f.b.stop_stream();
  // A stalled handover drops the entire queued command if it cannot fit.
  assert(f.b.arm()); f.audio("too long for this pending command"); assert(f.b.overrun());
  assert(!f.b.claim()); assert(f.get().empty()); f.b.cancel();
  f.audio("prefix"); assert(f.b.arm()); f.audio(" OK"); assert(f.b.claim()); f.b.release();
  assert(f.get() == "fix OK"); f.b.stop_stream();
}

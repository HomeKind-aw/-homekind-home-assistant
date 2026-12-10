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
  // Speech beginning before or during the short control acknowledgement is
  // delivered exactly once, after native Assist opens and releases the mic.
  f.audio("old");
  f.b.observe_follow_up(1000);
  f.audio("silence"); f.audio("dim"); f.b.hear_speech(); f.audio(" them");
  assert(f.get().empty());
  f.b.acknowledge(3000); f.audio(" both"); f.b.stop_stream();
  assert(f.b.claim_follow_up(4000)); assert(f.get().empty());
  f.b.release(); assert(f.get() == "dim them both"); assert(f.get().empty()); f.b.stop_stream();

  // Even a voiced candidate belongs only to an acknowledged, continued turn.
  f.b.observe_follow_up(1); f.audio("yes"); f.b.hear_speech();
  assert(!f.b.claim_follow_up(900)); assert(f.get().empty());
  f.b.observe_follow_up(1000); f.b.acknowledge(1001); f.audio("echo");
  assert(!f.b.claim_follow_up(1100)); // echo-cancelled input never indicated speech
  f.b.observe_follow_up(1200); f.b.acknowledge(1201); f.audio("new");
  f.b.hear_speech(); f.b.discard_follow_up(); assert(!f.b.claim_follow_up(1280));
  f.b.observe_follow_up(1300); f.b.acknowledge(1301); f.audio("private"); f.b.hear_speech();
  f.b.enable(false); assert(!f.b.claim_follow_up(1310)); assert(!f.b.arm());
  assert(std::all_of(f.memory.begin(), f.memory.end(), [](uint8_t v){ return v == 0; }));
  f.b.enable(true);

  // A different explicit wake never inherits old speculative speech.
  f.b.observe_follow_up(1400); f.audio("old"); f.b.hear_speech(); f.b.acknowledge(1450);
  assert(f.b.arm()); f.audio("new"); assert(f.b.claim()); f.b.release(); assert(f.get() == "new");
  f.b.stop_stream();
  // Long processing and stalled playback expire on wall time, even with no frames.
  f.b.observe_follow_up(1500); f.audio("old"); f.b.hear_speech(); f.b.acknowledge(5500);
  assert(!f.b.claim_follow_up(5600));
  f.b.observe_follow_up(5700); f.b.acknowledge(5750); f.audio("old"); f.b.hear_speech();
  assert(!f.b.claim_follow_up(8750));
  f.b.observe_follow_up(0xfffffff0U); f.b.acknowledge(0xfffffff5U); f.audio("now"); f.b.hear_speech();
  assert(f.b.claim_follow_up(64)); f.b.release(); assert(f.get() == "now"); f.b.stop_stream();
  f.b.observe_follow_up(10000); f.audio("new"); f.b.hear_speech(); f.b.acknowledge(10100);
  f.audio("overflowing follow-up"); assert(f.b.overrun()); assert(!f.b.claim_follow_up(10200));
  f.b.cancel();
}

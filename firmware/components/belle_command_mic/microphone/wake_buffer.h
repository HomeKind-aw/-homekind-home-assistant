#pragma once
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace esphome::belle_command_mic {

// Single utterance, mono PCM. Callers serialise access from the ESP audio and
// main tasks. Before a wake, only the short rolling detector tail is retained.
class WakeBuffer {
 public:
  void initialise(uint8_t *memory, size_t capacity, size_t tail) {
    data_ = memory; capacity_ = capacity; tail_ = std::min(tail, capacity);
  }
  void enable(bool enabled) {
    if (data_) std::memset(data_, 0, capacity_);
    size_ = read_ = 0;
    acknowledged_ = false;
    mode_ = enabled && data_ ? Mode::IDLE : Mode::DISABLED;
  }
  void cancel() { if (mode_ != Mode::DISABLED) enable(true); }
  bool arm() {
    if (monitoring()) cancel();  // An explicit new wake always takes priority.
    if (mode_ != Mode::IDLE) return false;
    // Unwrap the short idle ring before using the larger command storage.
    if (read_) std::rotate(data_, data_ + read_, data_ + tail_);
    read_ = 0;
    mode_ = Mode::QUEUED;
    return true;
  }
  bool claim() {
    if (mode_ != Mode::QUEUED) return false;
    mode_ = Mode::WAITING;
    return true;
  }
  // The previous utterance has ended. Until new speech is detected on the
  // echo-cancelled input, retain only the same short tail used by the wake word.
  void observe_follow_up(uint32_t now) {
    if (mode_ != Mode::IDLE && mode_ != Mode::PLAYING) return;
    cancel();
    mode_ = Mode::PROBING;
    window_start_ = now;
  }
  bool monitoring() const { return mode_ == Mode::PROBING || mode_ == Mode::FOLLOW_UP; }
  void hear_speech() {
    if (mode_ != Mode::PROBING) return;
    if (read_) std::rotate(data_, data_ + read_, data_ + tail_);
    read_ = 0;
    mode_ = Mode::FOLLOW_UP;
  }
  void expire(uint32_t now) {
    // Bound both the wait for the action receipt and the wait for Assist to
    // start a continued turn. Unsigned subtraction also handles clock rollover.
    if (monitoring() && now - window_start_ >= (acknowledged_ ? 3000U : 4000U)) cancel();
  }
  void acknowledge(uint32_t now) {
    expire(now);
    if (mode_ == Mode::IDLE) observe_follow_up(now);
    if (!monitoring() || acknowledged_) return;
    acknowledged_ = true;
    window_start_ = now;
  }
  bool claim_follow_up(uint32_t now) {
    expire(now);
    if (mode_ == Mode::FOLLOW_UP && acknowledged_) {
      mode_ = Mode::WAITING;
      acknowledged_ = false;
      return true;
    }
    discard_follow_up();
    return false;
  }
  void discard_follow_up() { if (monitoring()) cancel(); }
  void release() { if (mode_ == Mode::WAITING) mode_ = Mode::PLAYING; }
  void stop_stream() {
    // A microphone stop from the previous turn must preserve the new utterance.
    if (mode_ == Mode::PLAYING || mode_ == Mode::WAITING) cancel();
  }
  bool waiting() const { return mode_ == Mode::WAITING; }
  bool overrun() const { return mode_ == Mode::OVERFLOW; }
  void append(const uint8_t *data, size_t len) {
    if (mode_ == Mode::DISABLED || mode_ == Mode::OVERFLOW || len == 0) return;
    const bool rolling = mode_ == Mode::IDLE || mode_ == Mode::PROBING;
    size_t limit = rolling ? tail_ : capacity_;
    if (len > limit || size_ > limit - len) {
      if (!rolling) { mode_ = Mode::OVERFLOW; size_ = 0; return; }
      if (len >= limit) { data += len - limit; len = limit; size_ = read_ = 0; }
      else if (auto excess = size_ + len - limit) { read_ = (read_ + excess) % limit; size_ -= excess; }
    }
    const auto write = (read_ + size_) % limit;
    const auto first = std::min(len, limit - write);
    std::memcpy(data_ + write, data, first);
    std::memcpy(data_, data + first, len - first);
    size_ += len;
  }
  size_t pull(uint8_t *dest, size_t limit) {
    if (mode_ != Mode::PLAYING) return 0;
    size_t len = std::min(size_, limit), first = std::min(len, capacity_ - read_);
    std::memcpy(dest, data_ + read_, first);
    std::memcpy(dest + first, data_, len - first);
    read_ = (read_ + len) % capacity_; size_ -= len;
    return len;
  }

 private:
  enum class Mode : uint8_t { DISABLED, IDLE, QUEUED, WAITING, PLAYING, PROBING, FOLLOW_UP, OVERFLOW };
  Mode mode_{Mode::DISABLED};
  bool acknowledged_{false};
  uint32_t window_start_{0};
  uint8_t *data_{nullptr};
  size_t capacity_{0}, tail_{0}, read_{0}, size_{0};
};

}  // namespace esphome::belle_command_mic

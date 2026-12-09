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
    mode_ = enabled && data_ ? Mode::IDLE : Mode::DISABLED;
  }
  void cancel() { if (mode_ != Mode::DISABLED) enable(true); }
  bool arm() {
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
  void release() { if (mode_ == Mode::WAITING) mode_ = Mode::PLAYING; }
  void stop_stream() {
    // A microphone stop from the previous turn must preserve the new utterance.
    if (mode_ == Mode::PLAYING || mode_ == Mode::WAITING) cancel();
  }
  bool waiting() const { return mode_ == Mode::WAITING; }
  bool overrun() const { return mode_ == Mode::OVERFLOW; }
  void append(const uint8_t *data, size_t len) {
    if (mode_ == Mode::DISABLED || mode_ == Mode::OVERFLOW || len == 0) return;
    size_t limit = mode_ == Mode::IDLE ? tail_ : capacity_;
    if (len > limit || size_ > limit - len) {
      if (mode_ != Mode::IDLE) { mode_ = Mode::OVERFLOW; size_ = 0; return; }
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
  enum class Mode : uint8_t { DISABLED, IDLE, QUEUED, WAITING, PLAYING, OVERFLOW };
  Mode mode_{Mode::DISABLED};
  uint8_t *data_{nullptr};
  size_t capacity_{0}, tail_{0}, read_{0}, size_{0};
};

}  // namespace esphome::belle_command_mic

#include "belle_command_mic.h"
#include "esphome/core/log.h"

namespace esphome::belle_command_mic {

void BelleCommandMic::setup() {
  // Eight seconds of a single explicitly addressed request fit in 256 kB
  // of VoiceS3R PSRAM. No recordings are persisted.
  constexpr size_t bytes_per_ms = 32;
  constexpr size_t capacity = 8000 * bytes_per_ms;
  RAMAllocator<uint8_t> allocator(RAMAllocator<uint8_t>::ALLOC_EXTERNAL);
  auto *memory = allocator.allocate(capacity);
  live_fallback_ = memory == nullptr;
  if (live_fallback_) ESP_LOGW("belmelo.capture", "PSRAM unavailable, using live microphone");
  buffer_.initialise(memory, capacity, 192 * bytes_per_ms);
  input_->add_data_callback([this](const microphone::AudioCapture &capture) {
    if (capture.stream_info.get_bits_per_sample() != 16 || capture.stream_info.get_channels() != 1 ||
        capture.stream_info.get_sample_rate() != 16000) return;
    LockGuard lock(mutex_);
    buffer_.append(capture.data.data(), capture.data.size());
    // Other Home Assistant entry points retain their normal live audio path.
    if (state_ == microphone::STATE_RUNNING && !buffered_turn_)
      data_callbacks_.call(capture);
  });
}

void BelleCommandMic::enable_capture(bool enabled) { LockGuard lock(mutex_); enabled_ = enabled; buffer_.enable(enabled); }
bool BelleCommandMic::arm() { LockGuard lock(mutex_); return enabled_ && (live_fallback_ || buffer_.arm()); }
bool BelleCommandMic::claim() { LockGuard lock(mutex_); return enabled_ && (live_fallback_ || buffer_.claim()); }
void BelleCommandMic::listening() { LockGuard lock(mutex_); if (buffered_turn_) buffer_.release(); }
void BelleCommandMic::cancel() { LockGuard lock(mutex_); buffer_.cancel(); }

void BelleCommandMic::start() {
  LockGuard lock(mutex_);
  if (state_ != microphone::STATE_STOPPED) return;
  buffered_turn_ = buffer_.waiting();
  input_->start();
  state_ = microphone::STATE_RUNNING;
}
void BelleCommandMic::stop() {
  LockGuard lock(mutex_);
  if (state_ == microphone::STATE_STOPPED) return;
  if (buffered_turn_) buffer_.stop_stream();
  buffered_turn_ = false;
  state_ = microphone::STATE_STOPPED;
  input_->stop();
}
void BelleCommandMic::loop() {
  size_t count;
  {
    LockGuard lock(mutex_);
    if (buffer_.overrun()) {
      buffer_.cancel();
      ESP_LOGW("belmelo.capture", "Expired command discarded");
    }
    count = buffered_turn_ && state_ == microphone::STATE_RUNNING ? buffer_.pull(output_, sizeof(output_)) : 0;
  }
  // Publish in 64 ms blocks so the native 512 ms Assist ring is not flooded
  // or overwritten by an entire pending utterance at the moment it connects.
  if (count) publish_audio_({output_, count}, audio_stream_info_);
}

}  // namespace esphome::belle_command_mic

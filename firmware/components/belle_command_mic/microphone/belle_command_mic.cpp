#include "belle_command_mic.h"
#include "esphome/core/log.h"
#include "esphome/core/hal.h"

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

void BelleCommandMic::enable_capture(bool enabled) {
  LockGuard lock(mutex_);
  enabled_ = enabled;
  belle_session_ = intent_finished_ = false;
  buffer_.enable(enabled);
}
bool BelleCommandMic::arm() {
  LockGuard lock(mutex_);
  if (!enabled_ || (!live_fallback_ && !buffer_.arm())) return false;
  belle_session_ = intent_finished_ = false;
  return true;
}
bool BelleCommandMic::claim() {
  LockGuard lock(mutex_);
  return enabled_ && (live_fallback_ || buffer_.claim());
}
void BelleCommandMic::listening() {
  LockGuard lock(mutex_);
  if (buffered_turn_) buffer_.release();
}
void BelleCommandMic::cancel() {
  LockGuard lock(mutex_);
  belle_session_ = intent_finished_ = false;
  buffer_.cancel();
}

void BelleCommandMic::utterance_finished() {
  LockGuard lock(mutex_);
  if (belle_session_ && echo_cancelled_ && echo_cancelled_()) buffer_.observe_follow_up(millis());
}
void BelleCommandMic::intent_finished() {
  LockGuard lock(mutex_);
  intent_finished_ = belle_session_;
}
void BelleCommandMic::response_started(const std::string &text) {
  LockGuard lock(mutex_);
  // Only accepted controls carry this display caption. The satellite plays
  // a short "Okay." clip; questions, general replies and announcements use
  // native listening after playback. Pure TTS/announce has no intent event.
  if (belle_session_ && intent_finished_ && text.size() > 6 && text.compare(0, 6, "Okay. ") == 0 &&
      echo_cancelled_ && echo_cancelled_()) {
    buffer_.acknowledge(millis());
  } else {
    buffer_.discard_follow_up();
  }
  intent_finished_ = false;
}
void BelleCommandMic::end_follow_up() {
  LockGuard lock(mutex_);
  belle_session_ = intent_finished_ = false;
  buffer_.discard_follow_up();
}

void BelleCommandMic::start() {
  LockGuard lock(mutex_);
  if (state_ != microphone::STATE_STOPPED) return;
  buffered_turn_ = buffer_.waiting();
  if (buffered_turn_) {
    belle_session_ = true;  // Only belle_take_turn can claim an explicit wake.
  } else if (belle_session_ && enabled_ && session_running_ && session_running_() &&
             echo_cancelled_ && echo_cancelled_()) {
    // Native Assist opens this microphone only if continuation was granted
    // and playback completed. An unvoiced window takes the usual live path.
    buffered_turn_ = buffer_.claim_follow_up(millis());
  } else {
    buffer_.discard_follow_up();
  }
  intent_finished_ = false;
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
    if (belle_session_ && (!session_running_ || !session_running_())) {
      belle_session_ = intent_finished_ = false;
      buffer_.discard_follow_up();
    }
    if (buffer_.monitoring()) {
      buffer_.expire(millis());
      if (!echo_cancelled_ || !echo_cancelled_()) buffer_.discard_follow_up();
      else if (speech_detected_ && speech_detected_()) buffer_.hear_speech();
    }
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

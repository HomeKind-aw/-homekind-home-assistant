#pragma once
#include "esphome/components/microphone/microphone.h"
#include "esphome/core/component.h"
#include "esphome/core/helpers.h"
#include "wake_buffer.h"

namespace esphome::belle_command_mic {

class BelleCommandMic : public Component, public microphone::Microphone {
 public:
  void set_input(microphone::Microphone *input) { input_ = input; }
  void setup() override;
  void loop() override;
  void start() override;
  void stop() override;
  void enable_capture(bool enabled);
  bool arm();
  bool claim();
  void listening();
  void cancel();
 private:
  microphone::Microphone *input_{nullptr};
  WakeBuffer buffer_;
  Mutex mutex_;
  // The physical input is shared with microWakeWord.
  bool buffered_turn_{false};
  bool live_fallback_{false};
  bool enabled_{false};
  uint8_t output_[2048];
};

}  // namespace esphome::belle_command_mic

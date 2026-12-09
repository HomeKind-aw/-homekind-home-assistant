import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import audio, microphone
from esphome.const import CONF_ID, CONF_MICROPHONE

AUTO_LOAD = ["microphone"]
BelleCommandMic = cg.esphome_ns.namespace("belle_command_mic").class_(
    "BelleCommandMic", cg.Component, microphone.Microphone
)
def _set_limits(config):
    audio.set_stream_limits(16, 16, 1, 1, 16000, 16000)(config)
    return config


CONFIG_SCHEMA = cv.All(
    microphone.MICROPHONE_SCHEMA.extend({
        cv.GenerateID(): cv.declare_id(BelleCommandMic),
        cv.Required(CONF_MICROPHONE): cv.use_id(microphone.Microphone),
    }).extend(cv.COMPONENT_SCHEMA),
    _set_limits,
)

async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    await microphone.register_microphone(var, config)
    cg.add(var.set_input(await cg.get_variable(config[CONF_MICROPHONE])))

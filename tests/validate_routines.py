"""Import the local blueprints using the pinned Core release in CI.

The instance has an empty configuration and no devices, service calls or MQTT
broker. Validate the real blueprint, automation and trigger schemas without
starting integrations that require hardware.
"""
import asyncio
from pathlib import Path
import shutil
import tempfile

from homeassistant.components.automation.config import PLATFORM_SCHEMA
from homeassistant.components.automation.helpers import async_get_blueprints
from homeassistant.components.homeassistant.triggers import homeassistant, state, time_pattern
from homeassistant.components.mqtt import device_trigger
from homeassistant.const import __version__
from homeassistant.core import HomeAssistant


SCHEMAS = {
    "device": device_trigger.TRIGGER_SCHEMA,
    "homeassistant": homeassistant.TRIGGER_SCHEMA,
    "state": state.TRIGGER_STATE_SCHEMA,
    "time_pattern": time_pattern.TRIGGER_SCHEMA,
}
SELECTIONS = {
    "button_light.yaml": {"button": "a" * 32},
    "leak_light.yaml": {"detector": "binary_sensor.test_water"},
    "path_light.yaml": {"detector": "binary_sensor.test_motion", "marker": "input_text.test_record"},
}


async def validate(folder):
    # Core's automation template validators expect a running HA event loop.
    hass = HomeAssistant(folder)
    manager = async_get_blueprints(hass)
    for file, chosen in SELECTIONS.items():
        inputs = {"permission": "input_boolean.test", "lamp": "light.test", **chosen}
        instance = await manager.async_inputs_from_config({
            "alias": "Test " + file,
            "use_blueprint": {"path": "belmelo/" + file, "input": inputs},
        })
        if errors := instance.blueprint.validate():
            raise ValueError(f"{file} requires a different Core version: {errors}")
        config = PLATFORM_SCHEMA(instance.async_substitute())
        for trigger in config["triggers"]:
            SCHEMAS[trigger["platform"]](trigger)
        print(f"Core {__version__}: {file} loaded, expanded and validated")


if __name__ == "__main__":
    routines = Path(__file__).resolve().parents[1] / "local_routines"
    if {file.name for file in routines.glob("*.yaml")} != set(SELECTIONS):
        raise ValueError("Each blueprint must have a test selection")
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory) / "blueprints" / "automation" / "belmelo"
        target.mkdir(parents=True)
        for name in SELECTIONS:
            shutil.copyfile(routines / name, target / name)
        asyncio.run(validate(directory))

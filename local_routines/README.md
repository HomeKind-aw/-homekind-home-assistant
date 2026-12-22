# Local lighting routines

22 December 2026 · Pilot for Home Assistant Core 2026.12 or later

The resident can choose these routines independently. They run on the Green with local devices while the internet is down. Power, the Green, the relevant radio and the local network must still work. Importing a blueprint does not create a routine or select equipment.

| Blueprint | What happens |
| --- | --- |
| [Pathway](path_light.yaml) | Motion turns on an unlit lamp. Once the path clears, the routine checks each minute and switches the lamp off after the chosen interval. A lamp already on stays under manual control. |
| [Button](button_light.yaml) | An Aqara button with a discovered Zigbee2MQTT single or double press sets a light on or off. Use one gesture for each choice. A repeated event sets the same state. |
| [Water sensor](leak_light.yaml) | A sensor reporting water lights a dedicated indicator. Check the area and reset the light by hand. Belmelo continues to handle household alerts and acknowledgements separately. Remote delivery requires connectivity. |

## Set up at home

1. Agree on the lamp, inputs and behaviour with the resident. Check each device works locally. Use one lamp per output and a dedicated light for water alerts. Keep switches, essential appliances and access devices outside these routines. A cloud-dependent lamp cannot provide offline lighting.
2. In **Settings → Devices & services → Helpers**, create a **Toggle** for each routine. Leave it off. Add it to a dashboard the resident can reach. For a pathway also create a dedicated **Text** helper with a maximum length of at least 80 characters. It stores only the time of the last recognised lamp setting or the word `released`.
3. In **Settings → Automations & scenes → Blueprints → Import blueprint**, paste the GitHub file link from the reviewed release. Alternatively, copy the YAML files to `/config/blueprints/automation/belmelo/` and reload automations when no other routine is running. Create one automation from each chosen blueprint. For a button, perform the gesture first and confirm its MQTT action is exactly `single` or `double`.
4. Pause any overlapping lamp actions in Belmelo or Home Assistant and let pending commands finish. Keep the sensor and family alert rules enabled. Turn on the local Toggle with the resident. Test the actual input, as **Run actions** skips the physical trigger.
5. To stop, turn the Toggle off. It prevents new actions, and a command already sent may finish. Local choices are independent of app sharing. Disable the local automation before restoring any previous lamp routine or handing over the Green.

## Check before handover

- Test with the household's agreement. Isolate the internet on the test network while keeping the Green, Wi-Fi and Zigbee powered. Use an installer or spare kit if disconnecting the home would interrupt another service.
- Walk the path twice. Confirm the light stays on while occupied and that the clear interval starts again. Try a manual brightness change. The routine should leave the new setting alone. If the lamp cannot confirm a command's origin, or a restart changes the recorded lamp state, it stays on for manual control. Verify both directions on the chosen hardware.
- Press the button twice with a pause. Check the selected action each time. Use the water sensor's approved test method. Confirm the indicator lights, stays on after the sensor clears and resets manually. No valve or appliance is controlled.
- On a test Green, restart across the clear interval. The pathway uses current conditions and the stored setting. The water routine rechecks a current wet reading on startup and device reconnection. No button action should replay. Reconnect the internet and confirm each outcome once in Home Assistant traces. Switch off each Toggle and repeat the input to confirm control has stopped.
- Record the devices, versions, result and any lost readings locally. Leave an unverified routine off. An unavailable reading cannot establish a clear path or a dry sensor.

## Software checks

Run `python3 -m unittest discover -s tests -p 'test_local_routines.py' -v` with PyYAML and Jinja2. The tests render real templates with simulated local service responses. The [workflow](../.github/workflows/local-routines.yml) also loads each blueprint in an isolated Home Assistant 2026.12.2 container and validates its expanded automation and trigger schemas. Household import, physical trigger dispatch, lamp feedback and offline behaviour still require the checks above.

References — [Blueprints](https://www.home-assistant.io/docs/automation/using_blueprints/), [state and context](https://www.home-assistant.io/docs/configuration/state_object/), [restart behaviour](https://www.home-assistant.io/docs/automation/modes/) and [Zigbee2MQTT device triggers](https://www.zigbee2mqtt.io/guide/usage/integrations/home_assistant.html).

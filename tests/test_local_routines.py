"""Exercise the published blueprint conditions against a synthetic home.

This checks the actual YAML and Jinja, not Home Assistant's trigger engine or
any hardware. Run with PyYAML and Jinja2 in the template test environment.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest

try:
    import yaml
    from jinja2 import StrictUndefined
    from jinja2.sandbox import ImmutableSandboxedEnvironment
except ImportError:
    yaml = None

ROUTINES = Path(__file__).resolve().parents[1] / "local_routines"
PILOT = {"permission": "input_boolean.local", "lamp": "light.test",
         "detector": "binary_sensor.test", "marker": "input_text.marker",
         "button": "f" * 32}


def blueprint(name, **choices):
    class Reader(yaml.SafeLoader):
        pass

    # Resolve !input tags using the file's own defaults and fictional entities.
    Reader.add_constructor("!input", lambda loader, node: loader.construct_scalar(node))
    text = (ROUTINES / (name + "_light.yaml")).read_text(encoding="utf-8")
    definitions = yaml.load(text, Loader=Reader)["blueprint"]["input"]
    values = {key: desc.get("default") for key, desc in definitions.items()}
    values.update({k: v for k, v in PILOT.items() if k in definitions})
    values.update(choices)
    Reader.add_constructor("!input", lambda loader, node: values[loader.construct_scalar(node)])
    return yaml.load(text, Loader=Reader)


class States(dict):
    def __call__(self, entity):
        return self[entity].state


@unittest.skipUnless(yaml, "Install PyYAML and Jinja2 in the template test environment")
class Routines(unittest.TestCase):
    def setUp(self):
        self.at = datetime(2026, 12, 22, 10, 15, tzinfo=timezone.utc)
        self.states = States()
        self.jinja = ImmutableSandboxedEnvironment(undefined=StrictUndefined)
        for key, value in (("permission", "on"), ("lamp", "off"),
                           ("detector", "on"), ("marker", "")):
            self.set_state(key, value, age=600)
        self.globals = {
            "states": self.states,
            "is_state": lambda entity, value: self.states(entity) == value,
            "state_attr": lambda entity, name: self.states[entity].attributes.get(name),
            "now": lambda: self.at, "as_timestamp": datetime.timestamp,
        }

    def set_state(self, key, value, *, age=0, parent=None, **attrs):
        stamp = self.at - timedelta(seconds=age)
        self.states[PILOT[key]] = SimpleNamespace(
            state=value, last_updated=stamp, last_changed=stamp, attributes=attrs,
            context=SimpleNamespace(id="motion-event", parent_id=parent))

    def run_case(self, name, event, *, reply="motion-event", after_release=None, **choices):
        """Walk actual actions, mocking only the local services and their replies."""
        doc = blueprint(name, **choices)
        ctx = {**self.globals, **doc["variables"]}
        if event:
            self.assertIn(event, [t["id"] for t in doc["triggers"]])
            ctx["trigger"] = SimpleNamespace(id=event, to_state=self.states[PILOT["detector"]])
        calls = []

        def render(source):
            return self.jinja.from_string(source).render(**ctx).strip()

        def execute(steps):
            for step in steps:
                if "condition" in step:
                    self.assertEqual(step["condition"], "template")
                    if render(step["value_template"]) != "True":
                        return
                elif "choose" in step:
                    for branch in step["choose"]:
                        if render(branch["conditions"]) == "True":
                            execute(branch["sequence"])
                            break
                elif "variables" in step:
                    ctx.update({k: render(v) for k, v in step["variables"].items()})
                elif "wait_template" in step:
                    self.assertFalse(step["continue_on_timeout"])
                    if render(step["wait_template"]) != "True":
                        return
                elif step["action"] == "input_text.set_value":
                    self.assertEqual(step["target"], {"entity_id": PILOT["marker"]})
                    value = render(step["data"]["value"])
                    self.set_state("marker", value)
                    if value == "released" and after_release:
                        after_release()
                else:
                    self.assertIn(step["action"], {"light.turn_on", "light.turn_off"})
                    self.assertEqual(step["target"], {"entity_id": PILOT["lamp"]})
                    calls.append(step["action"])
                    if reply is not None:
                        self.set_state("lamp", step["action"][11:], parent=reply)

        # HA's Run actions command skips the automation's conditions.
        if not event or all(render(c["value_template"]) == "True"
                            for c in doc.get("conditions", [])):
            execute(doc["actions"])
        return calls

    def test_local_choice_and_editor_bypass(self):
        for name, event in (("path", "arrival"), ("button", "press"), ("leak", "wet")):
            self.set_state("permission", "on")
            self.assertEqual(self.run_case(name, None), [])
            for value in ("off", "unknown", "unavailable"):
                self.set_state("permission", value)
                self.assertEqual(self.run_case(name, event), [])

    def test_no_command_to_an_unavailable_or_assumed_light(self):
        for name, event in (("path", "arrival"), ("button", "press"), ("leak", "wet")):
            self.set_state("lamp", "unavailable")
            self.assertEqual(self.run_case(name, event), [])
            self.set_state("lamp", "off", assumed_state=True)
            self.assertEqual(self.run_case(name, event), [])

    def test_path_uses_fresh_edge_and_recalculates_after_reload(self):
        triggers = blueprint("path")["triggers"]
        self.assertEqual((triggers[0]["from"], triggers[0]["to"]), ("off", "on"))
        self.assertEqual(triggers[1]["trigger"], "time_pattern")
        self.assertEqual(self.run_case("path", "arrival"), ["light.turn_on"])
        self.assertEqual(self.run_case("path", "review"), [])
        self.set_state("detector", "off")
        self.at += timedelta(seconds=179)
        self.assertEqual(self.run_case("path", "review"), [])
        self.at += timedelta(seconds=1)
        self.assertEqual(self.run_case("path", "review", reply=None), ["light.turn_off"])
        # A missing acknowledgement cannot lead to a retry.
        self.at += timedelta(minutes=1)
        self.assertEqual(self.run_case("path", "review"), [])

    def test_path_manual_control_and_lost_feedback(self):
        self.set_state("lamp", "on")
        self.assertEqual(self.run_case("path", "arrival"), [])
        for reply in (None, "unrelated", "motion-event"):
            self.set_state("lamp", "off")
            self.set_state("detector", "on")
            self.assertEqual(self.run_case("path", "arrival", reply=reply), ["light.turn_on"])
            self.set_state("detector", "off")
            self.at += timedelta(minutes=10)
            if reply == "motion-event":
                # Manual brightness change or a device rejoining after restart.
                self.states[PILOT["lamp"]].last_updated = self.at
            self.assertEqual(self.run_case("path", "review"), [])

    def test_path_never_turns_off_on_lost_signal_or_withdrawal(self):
        self.run_case("path", "arrival")
        self.at += timedelta(minutes=10)
        for value in ("unavailable", "unknown", "on"):
            self.set_state("detector", value, age=500)
            self.assertEqual(self.run_case("path", "review"), [])
        self.set_state("detector", "off", age=500)
        revoke = lambda: self.set_state("permission", "off")
        self.assertEqual(self.run_case("path", "review", after_release=revoke), [])
        self.set_state("permission", "on")
        self.assertEqual(self.run_case("path", "review"), [])

    def test_button_discrete_gestures_no_toggle_or_replay(self):
        self.assertEqual(blueprint("button")["triggers"], [{
            "trigger": "device", "device_id": PILOT["button"], "domain": "mqtt",
            "type": "action", "subtype": "single", "id": "press"}])
        self.assertEqual(self.run_case("button", "press"), ["light.turn_on"])
        self.assertEqual(self.run_case("button", "press"), [])
        self.assertEqual(self.run_case("button", "press", gesture="double", requested="off"),
                         ["light.turn_off"])

    def test_leak_rechecks_on_restart_and_late_join(self):
        doc = blueprint("leak")
        self.assertIn({"trigger": "homeassistant", "event": "start", "id": "startup"},
                      doc["triggers"])
        self.assertEqual(next(t for t in doc["triggers"] if t["id"] == "reconnected")
                         ["not_from"], "on")
        for event in ("wet", "enabled", "startup", "reconnected"):
            self.set_state("lamp", "off")
            for value in ("off", "unavailable", "unknown"):
                self.set_state("detector", value)
                self.assertEqual(self.run_case("leak", event), [])
            self.set_state("detector", "on", restored=True)
            self.assertEqual(self.run_case("leak", event), [])
            self.set_state("detector", "on")
            self.assertEqual(self.run_case("leak", event), ["light.turn_on"])
            self.assertEqual(self.run_case("leak", event), [])

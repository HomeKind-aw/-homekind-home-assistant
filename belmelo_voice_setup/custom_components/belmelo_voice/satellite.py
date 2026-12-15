"""Report and test only the explicitly paired satellite, using public HA APIs."""
import asyncio
from dataclasses import replace
from datetime import timedelta
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID
from homeassistant.components import assist_pipeline, persistent_notification
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_interval
from .const import DOMAIN

# Signed setup protocol version, independent of the integration release.
VERSION = '0.3.0'
HEY_BELLE = 'belmelo_hey_belle_pilot_v1'
WAKE_SETUP_FINISHED = 'wake_setup_finished'
PREPARE_MARKER = Path(__file__).with_name('prepare_hey_belle')

def pipeline_selector(hass, registry, microphone, pipeline):
    """Match Home Assistant's primary ESPHome slot and name-to-ID resolution."""
    chosen = next((p for p in assist_pipeline.async_get_pipelines(hass)
                   if p.name == pipeline.name), None)
    if chosen is None or chosen.id != pipeline.id:
        return None
    candidates = []
    for entry in er.async_entries_for_device(registry, microphone):
        if entry.domain != "select" or entry.disabled_by:
            continue
        if entry.platform != "esphome" or not entry.unique_id.endswith("-pipeline"):
            continue
        state = hass.states.get(entry.entity_id)
        if state and pipeline.name in state.attributes.get("options", []):
            candidates.append(entry.entity_id)
    return candidates[0] if len(candidates) == 1 else None


class SatelliteConnection:
    def __init__(self, hass, entry, client):
        self.hass, self.entry, self.client = hass, entry, client
        self.events = []
        self.test_id = None
        self.watcher = None
        self.initial = None
        self.cancel_interval = None
        self.lock = asyncio.Lock()
        self.closed = False
        self.connection_id = None
        self.auto_wake_enabled = None
        self.wake_setup_polls = 0
        self.wake_attempts = 0
        self.wake_setup_notice = False

    @property
    def wake_notice_id(self):
        return f'{DOMAIN}_wake_{self.entry.entry_id}'

    def finish_wake_setup(self):
        if not self.entry.data.get(WAKE_SETUP_FINISHED):
            self.hass.config_entries.async_update_entry(
                self.entry, data={**self.entry.data, WAKE_SETUP_FINISHED: True}
            )
        if self.wake_setup_notice:
            persistent_notification.async_dismiss(self.hass, self.wake_notice_id)
            self.wake_setup_notice = False

    async def prepare_wake(self, runtime, *, requested=False):
        """Wait for the device and retry a delayed model download with backoff."""
        if not requested:
            if self.entry.data.get(WAKE_SETUP_FINISHED):
                return
            if self.auto_wake_enabled is None:
                self.auto_wake_enabled = await self.hass.async_add_executor_job(PREPARE_MARKER.is_file)
            if not self.auto_wake_enabled:
                return
        if self.closed:
            return
        satellite = self.satellite()
        if not satellite or not satellite.available:
            self.wake_attempts = 0
            message = "Home Assistant cannot reach the paired microphone. Check its power and Wi-Fi."
        elif not self.pipeline_ready():
            message = "This microphone is using a different assistant. Open Room microphones in Belmelo and choose Connect to Belle."
        elif runtime['active_wake_word'] == HEY_BELLE:
            self.wake_attempts = 0
            self.wake_setup_polls = 0
            self.finish_wake_setup()
            return
        elif not any(word['id'] == HEY_BELLE for word in runtime['wake_words']):
            message = "The microphone has yet to offer Hey Belle. Check that its ESPHome firmware supports custom wake phrases."
        else:
            message = "The microphone hasn't confirmed Hey Belle. Check that it can reach Home Assistant on the home network."
            if self.wake_attempts < 3 and self.wake_setup_polls >= 8 * self.wake_attempts:
                self.wake_attempts += 1
                self.wake_setup_polls = 0
                try:
                    await self.select_word(HEY_BELLE)
                except Exception:
                    # A lost acknowledgement is resolved from the next device report.
                    pass
                return
        self.wake_setup_polls += 1
        if self.wake_setup_polls >= 5 and self.wake_setup_notice != message:
            self.wake_setup_notice = message
            persistent_notification.async_create(
                self.hass, message, title=f'Hey Belle · {self.entry.title}', notification_id=self.wake_notice_id
            )

    async def connect(self, request):
        """One explicit, expiring choice; select only this entry's Belle pipeline."""
        if self.closed or not isinstance(request, dict) or set(request) != {'id', 'expires_at'}:
            return False
        try:
            ident = str(UUID(request['id']))
            expiry = datetime.fromisoformat(request['expires_at'].replace('Z', '+00:00'))
            remaining = (expiry - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, AttributeError):
            return False
        if not 0 < remaining <= 90 or ident == self.connection_id:
            return False
        # Remember before dispatch. An uncertain service result is not replayed.
        self.connection_id = ident
        pipeline = next((p for p in assist_pipeline.async_get_pipelines(self.hass)
            if p.id == self.entry.data.get('pipeline_id')), None)
        if not pipeline or pipeline.prefer_local_intents:
            return False
        registry = er.async_get(self.hass)
        for kind in ('stt', 'conversation', 'tts'):
            expected = registry.async_get_entity_id(kind, DOMAIN, self.client.endpoint + '_' + kind)
            if not expected or getattr(pipeline, kind + '_engine') != expected:
                return False
        selector = pipeline_selector(self.hass, registry, self.client.microphone, pipeline)
        if not selector:
            return False
        await self.hass.services.async_call('select', 'select_option',
            {'entity_id':selector, 'option':pipeline.name}, blocking=True)
        return self.pipeline_ready()

    def satellite(self):
        registry = er.async_get(self.hass)
        entries = [r for r in er.async_entries_for_device(registry, self.client.microphone)
            if r.domain == 'assist_satellite' and not r.disabled_by]
        component = self.hass.data.get('assist_satellite')
        return component.get_entity(entries[0].entity_id) if component and len(entries) == 1 else None

    def pipeline_ready(self):
        pipeline = next((p for p in assist_pipeline.async_get_pipelines(self.hass)
            if p.id == self.entry.data.get('pipeline_id')), None)
        if not pipeline or pipeline.prefer_local_intents:
            return False
        registry = er.async_get(self.hass)
        for kind in ('stt','conversation','tts'):
            expected = registry.async_get_entity_id(kind, DOMAIN, self.client.endpoint + '_' + kind)
            if not expected or getattr(pipeline, kind + '_engine') != expected:
                return False
        selector = pipeline_selector(self.hass, registry, self.client.microphone, pipeline)
        return bool(selector and self.hass.states.get(selector).state == pipeline.name)

    def runtime(self):
        satellite = self.satellite()
        words, active, supported = [], None, False
        if satellite and satellite.available:
            try:
                config = satellite.async_get_configuration()
                words = [{'id':w.id,'wake_word':w.wake_word} for w in config.available_wake_words][:16]
                active = config.active_wake_words[0] if len(config.active_wake_words) == 1 else None
                supported = callable(getattr(satellite, 'async_intercept_wake_word', None))
            except (NotImplementedError, AttributeError, ValueError):
                pass
        return {'version':VERSION,'pipeline_ready':self.pipeline_ready(),
            'test_supported':supported,'wake_words':words,'active_wake_word':active}

    async def select_word(self, word):
        satellite = self.satellite()
        if not satellite or not satellite.available:
            return False
        config = satellite.async_get_configuration()
        # A label, remote URL or uninstalled Hey Belle model can never become a model ID.
        if word not in {w.id for w in config.available_wake_words}:
            return False
        if config.active_wake_words != [word]:
            await satellite.async_set_configuration(replace(config, active_wake_words=[word]))
        return True

    async def poll(self, _now=None):
        if self.closed or self.lock.locked():
            return
        async with self.lock:
            event = self.events[0] if self.events else None
            try:
                runtime = self.runtime()
                response = await self.client.sync(runtime, event)
            except Exception:
                # No audio, tokens, transcripts or provider responses in logs.
                return
            if self.closed:
                return
            if event and self.events and self.events[0] is event:
                self.events.pop(0)
            if response.get('connection_request'):
                try:
                    await self.connect(response['connection_request'])
                except Exception:
                    pass
            test = response.get('test')
            if self.watcher and not self.watcher.done() and (not test or test.get('id') != self.test_id):
                self.watcher.cancel()
            word = response.get('wake_word')
            if word and word != HEY_BELLE and not test and response.get('enabled', True):
                try:
                    if await self.select_word(word):
                        self.finish_wake_setup()
                except Exception:
                    pass
            elif not test and response.get('enabled', True):
                try:
                    await self.prepare_wake(self.runtime(), requested=word == HEY_BELLE)
                except (AttributeError, NotImplementedError, TimeoutError, ValueError):
                    pass
            if test and test.get('mode') != 'single_phrase' and test.get('status') == 'waiting' and test.get('id') != self.test_id:
                self.test_id = test['id']
                self.watcher = asyncio.create_task(self.watch(test))

    async def watch(self, test):
        intercept = None
        try:
            if not self.pipeline_ready():
                self.events.append({'test_id':test['id'],'type':'failed','error':'pipeline_mismatch'})
                return
            satellite = self.satellite()
            if not satellite or not satellite.available:
                self.events.append({'test_id':test['id'],'type':'failed','error':'satellite_unavailable'})
                return
            # This consumes the FIRST physical wake. The app then asks for a
            # second wake + 'test Belle', which follows the real Belle pipeline.
            intercept = asyncio.create_task(satellite.async_intercept_wake_word())
            await asyncio.sleep(0)
            if intercept.done() and intercept.exception():
                raise intercept.exception()
            self.events.append({'test_id':test['id'],'type':'armed'})
            await self.poll()
            word = await asyncio.wait_for(intercept, timeout=45)
            if not self.pipeline_ready():
                self.events.append({'test_id':test['id'],'type':'failed','error':'pipeline_mismatch'})
            elif isinstance(word, str) and word:
                self.events.append({'test_id':test['id'],'type':'wake','wake_word':word[:80]})
            else:
                self.events.append({'test_id':test['id'],'type':'failed','error':'wake_timeout'})
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            self.events.append({'test_id':test['id'],'type':'failed','error':'wake_timeout'})
        except Exception:
            self.events.append({'test_id':test['id'],'type':'failed','error':'satellite_unavailable'})
        finally:
            if intercept and not intercept.done():
                intercept.cancel()
            if not self.closed:
                await self.poll()

    def start(self):
        self.cancel_interval = async_track_time_interval(self.hass, self.poll, timedelta(seconds=8))
        self.initial = asyncio.create_task(self.poll())

    async def close(self):
        self.closed = True
        if self.cancel_interval:
            self.cancel_interval()
        tasks = [t for t in (self.initial,self.watcher) if t and not t.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.events.clear()

#!/usr/bin/env python3
"""Load the integration in a real Home Assistant core instance and test it.

This is a lab smoke test, not part of the HACS integration. It starts an
in-process Home Assistant, adds a Xiaozhi Cloud config entry with a device
token, then exercises the conversation, TTS and STT entities against the real
cloud.

Example:
    PATH=/tmp/opencode/bin:$PATH \
    python scripts/ha_smoke.py \
        --device-id 02:42:e3:d7:70:0e \
        --client-id 30285328-5d9a-4ecf-a09f-45a6da9f6146 \
        --token test-token \
        --stt-wav /tmp/opencode/probe1.wav
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from types import MappingProxyType

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from homeassistant import auth, bootstrap, loader
from homeassistant.components import conversation, stt, tts
from homeassistant.components.stt import (
    AudioBitRates,
    AudioChannels,
    AudioCodecs,
    AudioFormats,
    AudioSampleRates,
    SpeechMetadata,
)
from homeassistant.config_entries import ConfigEntries, ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Context, CoreState, HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
)
from homeassistant.helpers import (
    device_registry as dr,
)
from homeassistant.helpers import (
    entity,
    translation,
)
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.helpers import (
    floor_registry as fr,
)
from homeassistant.helpers import (
    issue_registry as ir,
)
from homeassistant.helpers import (
    label_registry as lr,
)
from homeassistant.helpers import (
    restore_state as rs,
)
from homeassistant.setup import async_setup_component

from custom_components.xiaozhi_cloud.const import (
    CONF_ACCESS_TOKEN,
    CONF_CLIENT_ID,
    CONF_DEVICE_ID,
    CONF_FFMPEG_PATH,
    CONF_LANGUAGE,
    CONF_OTA_URL,
    CONF_PIPELINE_TIMEOUT,
    CONF_RESPONSE_TIMEOUT,
    CONF_SERVER_URL,
    DEFAULT_OTA_URL,
    DEFAULT_SERVER_URL,
    DOMAIN,
    NAME,
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wav_to_pcm16(path: Path, ffmpeg: str) -> bytes:
    result = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-f",
            "s16le",
            "-ac",
            "1",
            "-ar",
            "16000",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    )
    return result.stdout


async def _pcm_stream(data: bytes) -> AsyncIterator[bytes]:
    for offset in range(0, len(data), 3200):
        yield data[offset : offset + 3200]
        await asyncio.sleep(0)


async def _wait_for_entities(hass: HomeAssistant, timeout: float = 20) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        states = [
            state.entity_id
            for state in hass.states.async_all()
            if state.entity_id.startswith(("conversation.", "stt.", "tts."))
            and ("xiaozhi" in state.entity_id or "dkora" in state.entity_id)
        ]
        if len(states) >= 3:
            print("entities:", sorted(states))
            return
        await asyncio.sleep(0.5)
    raise TimeoutError("Xiaozhi entities did not appear")


async def _converse(hass: HomeAssistant, text: str):
    entity_id = "conversation.dkora_assistant"
    agent = conversation.async_get_agent(hass, entity_id)
    if agent is None:
        raise RuntimeError(f"Conversation agent not found: {entity_id}")
    user_input = conversation.ConversationInput(
        text=text,
        context=Context(),
        conversation_id=None,
        device_id=None,
        satellite_id=None,
        language="vi",
        agent_id=entity_id,
    )
    result = await agent.async_process(user_input)
    speech = result.response.speech.get("plain", {}).get("speech", "")
    print("conversation response:", speech)
    return speech


async def _tts(hass: HomeAssistant, text: str, out: Path) -> None:
    engine = "tts.dkora_assistant_text_to_speech"
    stream = tts.async_create_stream(
        hass,
        engine=engine,
        language="vi",
        options={},
    )
    stream.async_set_message(text)
    data = b"".join([chunk async for chunk in stream.async_stream_result()])
    print("tts:", stream.extension, len(data), "bytes")
    if data:
        (out.parent / (out.stem + "." + stream.extension)).write_bytes(data)
    stream.delete()


async def _stt(hass: HomeAssistant, wav_path: Path, ffmpeg: str) -> str:
    entity_id = "stt.dkora_assistant_speech_to_text"
    stt_entity = stt.async_get_speech_to_text_entity(hass, entity_id)
    if stt_entity is None:
        raise RuntimeError(f"STT entity not found: {entity_id}")
    pcm = _wav_to_pcm16(wav_path, ffmpeg)
    metadata = SpeechMetadata(
        language="en",
        format=AudioFormats.WAV,
        codec=AudioCodecs.PCM,
        bit_rate=AudioBitRates.BITRATE_16,
        sample_rate=AudioSampleRates.SAMPLERATE_16000,
        channel=AudioChannels.CHANNEL_MONO,
    )
    result = await stt_entity.async_process_audio_stream(metadata, _pcm_stream(pcm))
    print("stt:", result.text, result.result)
    return result.text or ""


async def _async_main(args: argparse.Namespace) -> int:
    print("smoke: start", flush=True)
    resolved_ffmpeg = shutil.which(args.ffmpeg) or args.ffmpeg
    ffmpeg_bin = Path(resolved_ffmpeg).resolve()
    bin_dir = Path(tempfile.mkdtemp(prefix="xiaozhi-bin-"))
    (bin_dir / "ffmpeg").symlink_to(ffmpeg_bin)
    os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")

    config_dir = Path(tempfile.mkdtemp(prefix="xiaozhi-ha-"))
    shutil.copytree(
        ROOT / "custom_components",
        config_dir / "custom_components",
    )
    sys.path.insert(0, str(config_dir))
    print("smoke: config dir", config_dir, flush=True)

    hass = HomeAssistant(str(config_dir))
    print("smoke: hass created", flush=True)
    hass.config.skip_pip = True
    hass.config.language = "vi"
    await hass.config.async_set_time_zone("Asia/Ho_Chi_Minh")
    hass.config.location_name = "Xiaozhi smoke"
    hass.config.latitude = 21.0278
    hass.config.longitude = 105.8342
    hass.config.elevation = 0

    hass.config_entries = ConfigEntries(hass, {"_": "smoke"})
    hass.bus.async_listen_once(
        EVENT_HOMEASSISTANT_STOP, hass.config_entries._async_shutdown
    )
    await hass.config_entries.async_initialize()
    print("smoke: config entries initialized", flush=True)
    entity.async_setup(hass)
    loader.async_setup(hass)
    hass.data[translation.TRANSLATION_FLATTEN_CACHE] = translation._TranslationCache(
        hass
    )
    print("smoke: base helpers ready", flush=True)

    dr.async_setup(hass)
    print("smoke: dr setup", flush=True)
    await ar.async_load(hass, load_empty=True)
    print("smoke: area loaded", flush=True)
    await dr.async_load(hass, load_empty=True)
    print("smoke: device loaded", flush=True)
    try:
        await asyncio.wait_for(er.async_load(hass, load_empty=True), 10)
    except TimeoutError:
        print("smoke: entity load timeout; tasks:", flush=True)
        for task in asyncio.all_tasks():
            print("TASK", task, flush=True)
            task.print_stack()
        raise
    print("smoke: entity loaded", flush=True)
    await fr.async_load(hass, load_empty=True)
    print("smoke: floor loaded", flush=True)
    await ir.async_load(hass, load_empty=True)
    print("smoke: issue loaded", flush=True)
    await lr.async_load(hass, load_empty=True)
    print("smoke: label loaded", flush=True)
    await rs.async_load(hass, load_empty=True)
    print("smoke: restore loaded", flush=True)
    hass.data[bootstrap.DATA_REGISTRIES_LOADED] = None
    hass.auth = await auth.auth_manager_from_config(hass, [], [])
    hass.set_state(CoreState.running)
    print("smoke: registries ready", flush=True)

    for domain in ("homeassistant", "http", "lovelace", "conversation", "stt", "tts"):
        config = {"server_port": _free_port()} if domain == "http" else {}
        ok = await async_setup_component(hass, domain, config)
        print("setup", domain, ok, flush=True)
    await hass.async_block_till_done()
    print("smoke: components ready", flush=True)

    if args.test_flow:
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        print("flow menu:", flow["type"], flow.get("step_id"), flush=True)
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"next_step_id": "activate"}
        )
        print(
            "flow activate:",
            flow["type"],
            flow.get("step_id"),
            flow.get("description_placeholders"),
            flush=True,
        )
        hass.config_entries.flow.async_abort(flow["flow_id"])

    entry = ConfigEntry(
        data={
            CONF_SERVER_URL: args.server_url,
            CONF_ACCESS_TOKEN: args.token,
            CONF_DEVICE_ID: args.device_id,
            CONF_CLIENT_ID: args.client_id,
            CONF_OTA_URL: args.ota_url,
        },
        discovery_keys=MappingProxyType({}),
        domain=DOMAIN,
        minor_version=1,
        options={},
        source="user",
        subentries_data=[],
        title=NAME,
        unique_id=args.device_id,
        version=1,
    )
    await hass.config_entries.async_add(entry)
    await hass.async_block_till_done()
    print("entry state:", entry.state)
    try:
        from homeassistant.components.lovelace.const import LOVELACE_DATA

        lovelace_data = hass.data.get(LOVELACE_DATA)
        print(
            "dashboards:",
            list(lovelace_data.dashboards.keys()) if lovelace_data else None,
            flush=True,
        )
    except Exception as err:
        print("dashboard check failed:", err, flush=True)

    try:
        await _wait_for_entities(hass)

        if args.test_options:
            options_flow = await hass.config_entries.options.async_init(entry.entry_id)
            print(
                "options init:",
                options_flow["type"],
                options_flow.get("step_id"),
                flush=True,
            )
            options_flow = await hass.config_entries.options.async_configure(
                options_flow["flow_id"],
                {
                    CONF_RESPONSE_TIMEOUT: 30,
                    CONF_PIPELINE_TIMEOUT: 45,
                    CONF_FFMPEG_PATH: args.ffmpeg,
                    CONF_LANGUAGE: "vi",
                },
            )
            print(
                "options result:",
                options_flow["type"],
                options_flow.get("step_id"),
                flush=True,
            )
            await hass.async_block_till_done()
            await asyncio.sleep(0.5)
            print(
                "entry after options:",
                entry.state,
                dict(entry.options),
                flush=True,
            )
            await _wait_for_entities(hass)

        if args.test_reconnect:
            client = entry.runtime_data.client
            websocket = getattr(client, "_ws", None)
            if websocket is not None:
                print("closing WebSocket to test reconnect", flush=True)
                await websocket.close()
                loop = asyncio.get_running_loop()
                deadline = loop.time() + 25
                while not client.connected and loop.time() < deadline:
                    await asyncio.sleep(0.5)
                print("reconnected:", client.connected, flush=True)
                await _wait_for_entities(hass)

        response = await _converse(hass, args.text)
        await _tts(hass, response, Path(args.out))

        if args.stt_wav:
            transcript = await _stt(hass, Path(args.stt_wav), args.ffmpeg)
            if transcript:
                response = await _converse(hass, transcript)
                await _tts(hass, response, Path(args.out).with_name("stt_tts.wav"))
        return 0
    finally:
        await hass.async_stop()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--client-id", required=True)
    parser.add_argument("--token", default="test-token")
    parser.add_argument("--server-url", default=DEFAULT_SERVER_URL)
    parser.add_argument("--ota-url", default=DEFAULT_OTA_URL)
    parser.add_argument("--text", default="你好，请用越南语介绍你自己")
    parser.add_argument("--stt-wav", default=None)
    parser.add_argument("--test-flow", action="store_true")
    parser.add_argument("--test-options", action="store_true")
    parser.add_argument("--test-reconnect", action="store_true")
    parser.add_argument("--out", default="/tmp/xiaozhi_ha_smoke.wav")
    parser.add_argument(
        "--ffmpeg",
        default=os.environ.get("XIAOZHI_FFMPEG", "ffmpeg"),
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("custom_components.xiaozhi_cloud").setLevel(logging.DEBUG)
    raise SystemExit(asyncio.run(_async_main(args)))


if __name__ == "__main__":
    main()

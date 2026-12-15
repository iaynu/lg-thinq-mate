import asyncio
import json
import logging
from dataclasses import dataclass
from urllib.parse import urlencode
from uuid import uuid4

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import WebSocketException

from .agent import AGENT_INSTRUCTIONS, VoiceAgent
from .agent_tools import tool_definitions
from .config import Settings
from .events import EventInbox, utcnow
from .gilmok_assistant import GILMOK_INSTRUCTIONS, GilmokAssistant
from .realtime import VOICE_VAD
from .team_travel import TeamTravel

logger = logging.getLogger(__name__)


@dataclass
class AgentLink:
    voice: VoiceAgent
    socket: ClientConnection
    inbox: EventInbox | None


class AgentBridge:
    def __init__(self, settings: Settings, voice_instructions: str, client: httpx.AsyncClient):
        self.settings = settings
        self.instructions = voice_instructions + " " + AGENT_INSTRUCTIONS
        self.client = client
        self.tasks: dict[str, asyncio.Task] = {}
        self.links: dict[str, AgentLink] = {}

    async def attach(self, call_id: str, inbox: EventInbox | None = None, *, gilmok: GilmokAssistant | None = None) -> str | None:
        token = uuid4().hex
        socket = None
        try:
            async with asyncio.timeout(8):
                socket = await connect(
                    "wss://api.openai.com/v1/realtime?" + urlencode({"call_id": call_id}),
                    additional_headers={"Authorization": f"Bearer {self.settings.openai_api_key.get_secret_value().strip()}"},
                    open_timeout=5,
                    close_timeout=1,
                )
                event_id = "evt_tools_" + token
                await socket.send(json.dumps({
                    "event_id": event_id,
                    "type": "session.update",
                    "session": {
                        "type": "realtime",
                        "instructions": GILMOK_INSTRUCTIONS if gilmok else self.instructions,
                        "tools": gilmok.tools() if gilmok else tool_definitions(),
                        "tool_choice": "auto",
                        "audio": {"input": {"turn_detection": {**VOICE_VAD, "create_response": False}}},
                    },
                }))
                while True:
                    event = json.loads(await socket.recv())
                    if event.get("type") == "session.updated":
                        break
                    if event.get("type") == "error":
                        logger.warning("OpenAI rejected the tool session configuration: code=%s", event.get("error", {}).get("code", "-"))
                        return None

            voice = VoiceAgent(TeamTravel(
                self.client, str(self.settings.jarvis_travel_api_url),
                self.settings.jarvis_travel_api_token.get_secret_value().strip(), token,
            ) if self.settings.jarvis_travel_api_url and not gilmok else None, gilmok=gilmok)
            if inbox and inbox.last_location:
                voice.travel.location = inbox.last_location
            link = AgentLink(voice, socket, inbox)
            if inbox:
                inbox.links += 1
            self.links[token] = link
            self.tasks[token] = asyncio.create_task(self.run(token, link))
            return token
        except (TimeoutError, OSError, WebSocketException) as error:
            logger.warning("Could not attach Realtime tools: kind=%s", type(error).__name__)
            return None
        finally:
            if socket is not None and token not in self.tasks:
                await socket.close()

    async def run(self, token: str, link: AgentLink):
        try:
            async with asyncio.timeout(65 * 60):
                await link.voice.listen(link.socket)
        except (TimeoutError, WebSocketException) as error:
            logger.info("Realtime tool connection ended: kind=%s", type(error).__name__)
        finally:
            self.tasks.pop(token, None)
            self.links.pop(token, None)
            if link.inbox:
                link.inbox.links -= 1
            await link.socket.close()

    async def notify(self, token: str, event_id: str) -> int:
        link = self.links.get(token)
        if link is None or link.inbox is None:
            return 404
        inbox = link.inbox
        if not inbox.listeners or not link.voice.can_announce():
            return 409
        event = inbox.claim(event_id, utcnow())
        if event is None:
            return 409
        try:
            await link.voice.announce(link.socket, event, inbox)
        except (OSError, WebSocketException):
            return 502
        return 202

    def voice_for(self, inbox: EventInbox) -> VoiceAgent | None:
        return next((link.voice for link in reversed(self.links.values()) if link.inbox is inbox), None)

    async def close(self, token: str):
        task = self.tasks.get(token)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def shutdown(self):
        for task in list(self.tasks.values()):
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)

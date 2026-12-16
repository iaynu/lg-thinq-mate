"""엔진 목록. 엔진마다 파일 하나, 같은 모양: ENGINE(이름), VOICES(기본 음성), synth(...)."""
from . import azure, elevenlabs, google_chirp, openai_tts

ENGINES = {
    google_chirp.ENGINE: google_chirp,
    openai_tts.ENGINE: openai_tts,
    azure.ENGINE: azure,
    elevenlabs.ENGINE: elevenlabs,
}

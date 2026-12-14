/**
 * M1 JS 브리지 계약. Android 셸(WebView)과 contracts/fake-bridge.js가 같은 모양을 따른다.
 * 필드 기준: server/schemas.py의 BridgeEvent (이름이 같고, 정의 밖의 필드는 서버가 거부한다).
 * 손으로 관리하는 파일이다(자동 생성 아님). 사용법과 순서도: contracts/BRIDGE.md
 * 모든 t_* 값은 단말 시각(epoch ms, 정수)이다.
 */

/** pickVideo() 결과. [확인 필요] 업로드 API가 정해지면 확정한다. */
export interface PickedVideo {
  file_ref: string;
  title?: string;
}

/**
 * startListening 선택 인자(계약 1.5.2). 없으면 지금처럼 단말 STT로 듣는다(옛 화면 그대로).
 * stt_url이 있으면 셸은 녹음(WAV, 16kHz 모노)을 그 주소(POST /v1/sessions/{session_id}/stt)로 올리고,
 * SttResult가 ok면 stt_final(text, stt_id)을, 아니면 error(SttResult.error_code)를 보낸다.
 */
export interface ListenOptions {
  session_id?: string;
  /** 서버 STT 주소(전체 URL). 없으면 단말 STT. */
  stt_url?: string;
  /** true면 한 번 눌러 녹음 시작, 다시 눌러(stopListening) 끝내고 올린다. false·없음이면 지금 방식. */
  push_to_talk?: boolean;
}

/** speak 선택 인자(계약 1.5.2). speech_id가 있으면 셸은 GET /v1/speech/{speech_id}로 받은 소리를 재생하고,
 * 404거나 받지 못하면 내장 TTS로 text를 읽는다. 없으면 지금처럼 내장 TTS. */
export interface SpeakOptions {
  speech_id?: string;
}

export interface MateBridge {
  startListening(options?: ListenOptions): void;
  stopListening(): void;
  /** 재생 중이면 이전 발화를 멈추고(tts_stopped) 새로 말한다. */
  speak(text: string, turn_id: string, options?: SpeakOptions): void;
  /** 재생 중이면 멈추고 tts_stopped를 보낸다. 아니면 아무 일도 없다. */
  cancelSpeech(): void;
  /** 사용자가 선택을 취소하면 null. */
  pickVideo(): Promise<PickedVideo | null>;
}

interface Base {
  t_device: number;
}

export interface MateWakeEvent extends Base {
  name: "mate:wake";
}

export interface SttPartialEvent extends Base {
  name: "stt_partial";
  text: string;
}

export interface SttFinalEvent extends Base {
  name: "stt_final";
  text: string;
  t_speech_end: number;
  /** 서버 STT 결과면 SttResult.stt_id(1.5.2). 화면은 TurnCreate.stt_id에 그대로 넣는다. 단말 STT면 없음. */
  stt_id?: string;
}

export interface SpeechStartEvent extends Base {
  name: "speech_start";
  t_speech_start: number;
}

export interface TtsDoneEvent extends Base {
  name: "tts_done";
  turn_id: string;
}

export interface TtsStoppedEvent extends Base {
  name: "tts_stopped";
  turn_id: string;
  t_stopped: number;
}

export interface BridgeErrorEvent extends Base {
  name: "error";
  /**
   * 서버 STT 코드(1.5.2, SttResult.error_code 그대로): STT_NOISY(시끄러워 터치로), STT_EMPTY(다시 말해 달라),
   * STT_USE_TOUCH(연속 빈 결과라 터치로), STT_FAILED(서버 받아쓰기 실패, 단말 STT로 돌아갈 수 있다).
   * 그 밖의 셸 코드는 아직 임시 값이다(BRIDGE.md).
   */
  error_code: SttErrorCode | string;
  turn_id?: string;
}

export type SttErrorCode = "STT_NOISY" | "STT_EMPTY" | "STT_USE_TOUCH" | "STT_FAILED";

export type BridgeEvent =
  | MateWakeEvent
  | SttPartialEvent
  | SttFinalEvent
  | SpeechStartEvent
  | TtsDoneEvent
  | TtsStoppedEvent
  | BridgeErrorEvent;

export type BridgeEventName = BridgeEvent["name"];

declare global {
  interface Window {
    mateBridge: MateBridge;
  }
  /** 모든 이벤트는 window의 "mate:bridge" CustomEvent 하나로 온다. detail이 BridgeEvent다. */
  interface WindowEventMap {
    "mate:bridge": CustomEvent<BridgeEvent>;
  }
}

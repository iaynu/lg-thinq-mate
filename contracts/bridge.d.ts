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

export interface MateBridge {
  startListening(): void;
  stopListening(): void;
  /** 재생 중이면 이전 발화를 멈추고(tts_stopped) 새로 말한다. */
  speak(text: string, turn_id: string): void;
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
  /** [확인 필요] 코드 목록은 아직 정하지 않았다. */
  error_code: string;
  turn_id?: string;
}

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

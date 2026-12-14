package com.lgmate.travel.shell;

import org.json.JSONException;
import org.json.JSONObject;

/**
 * contracts/bridge.d.ts 의 BridgeEvent 를 만드는 곳. 필드 이름·종류는 d.ts 와 같다.
 * 모든 t_* 값은 단말 시각(epoch ms, 정수)이고, 만드는 순간에 찍는다.
 */
final class BridgeEvents {
    private BridgeEvents() {}

    static long now() {
        return System.currentTimeMillis();
    }

    private static JSONObject base(String name, long t) {
        JSONObject o = new JSONObject();
        try {
            o.put("name", name);
            o.put("t_device", t);
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        return o;
    }

    private static JSONObject with(JSONObject o, String key, Object value) {
        try {
            o.put(key, value);
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        return o;
    }

    static JSONObject wake() {
        return base("mate:wake", now());
    }

    static JSONObject sttPartial(String text) {
        return with(base("stt_partial", now()), "text", text);
    }

    static JSONObject sttFinal(String text, long tSpeechEnd) {
        return with(with(base("stt_final", now()), "text", text), "t_speech_end", tSpeechEnd);
    }

    /** 서버 STT 결과(계약 1.5.2). stt_id는 화면이 TurnCreate.stt_id에 그대로 넣는다. */
    static JSONObject sttFinal(String text, long tSpeechEnd, String sttId) {
        return with(sttFinal(text, tSpeechEnd), "stt_id", sttId);
    }

    static JSONObject speechStart(long tSpeechStart) {
        return with(base("speech_start", tSpeechStart), "t_speech_start", tSpeechStart);
    }

    static JSONObject ttsDone(String turnId) {
        return with(base("tts_done", now()), "turn_id", turnId);
    }

    static JSONObject ttsStopped(String turnId, long tStopped) {
        return with(with(base("tts_stopped", tStopped), "turn_id", turnId), "t_stopped", tStopped);
    }

    /** 서버 STT가 ok가 아닐 때(계약 1.5.2). say는 서버 안내 문장, 없으면 null. */
    static JSONObject sttError(String errorCode, String say) {
        JSONObject o = error(errorCode, null);
        if (say != null) with(o, "say", say);
        return o;
    }

    /** turnId 는 없으면 null. */
    static JSONObject error(String errorCode, String turnId) {
        JSONObject o = with(base("error", now()), "error_code", errorCode);
        if (turnId != null) with(o, "turn_id", turnId);
        return o;
    }
}

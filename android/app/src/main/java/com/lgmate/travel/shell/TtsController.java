package com.lgmate.travel.shell;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.util.Log;

import java.util.Locale;

/** 안드로이드 기본 TextToSpeech 로 읽는다. 메인 스레드에서만 부른다. */
final class TtsController {
    private static final String TAG = "MateTts";

    private final EventSink sink;
    private final Handler main = new Handler(Looper.getMainLooper());
    private TextToSpeech tts;
    private boolean ready;
    private boolean initFailed;

    // 재생 중인 발화. utteranceId 는 순번이라, 멈춘 발화의 늦은 콜백을 걸러 낸다.
    private long seq;
    private String currentUtterance;
    private String currentTurnId;

    // 엔진 준비 전에 온 speak 하나를 기억해 둔다.
    private String pendingText;
    private String pendingTurnId;

    TtsController(Context context, EventSink sink) {
        this.sink = sink;
        tts = new TextToSpeech(context.getApplicationContext(), status -> main.post(() -> onInit(status)));
        tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
            @Override public void onStart(String utteranceId) {}

            @Override public void onDone(String utteranceId) {
                main.post(() -> finished(utteranceId, false));
            }

            @Override @SuppressWarnings("deprecation")
            public void onError(String utteranceId) {
                main.post(() -> finished(utteranceId, true));
            }
        });
    }

    private void onInit(int status) {
        if (status != TextToSpeech.SUCCESS) {
            initFailed = true;
            Log.w(TAG, "TTS init failed: " + status);
            if (pendingTurnId != null) sink.emit(BridgeEvents.error("TTS_INIT_FAILED", pendingTurnId));
            pendingText = null;
            pendingTurnId = null;
            return;
        }
        int r = tts.setLanguage(Locale.KOREAN);
        if (r == TextToSpeech.LANG_MISSING_DATA || r == TextToSpeech.LANG_NOT_SUPPORTED) {
            Log.w(TAG, "Korean TTS voice not available (" + r + "), using engine default");
        }
        ready = true;
        if (pendingText != null) {
            String text = pendingText, turnId = pendingTurnId;
            pendingText = null;
            pendingTurnId = null;
            speak(text, turnId);
        }
    }

    /** 재생 중이면 이전 발화를 멈추고(tts_stopped) 새로 읽는다. */
    void speak(String text, String turnId) {
        if (initFailed) {
            sink.emit(BridgeEvents.error("TTS_INIT_FAILED", turnId));
            return;
        }
        cancel();
        if (!ready) {
            pendingText = text;
            pendingTurnId = turnId;
            return;
        }
        String id = "u" + (++seq);
        currentUtterance = id;
        currentTurnId = turnId;
        int r = tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, id);
        if (r != TextToSpeech.SUCCESS) {
            currentUtterance = null;
            currentTurnId = null;
            sink.emit(BridgeEvents.error("TTS_ERROR", turnId));
        }
    }

    /** 재생 중이면 멈추고 tts_stopped. 아니면 아무 일도 없다. */
    void cancel() {
        pendingText = null;
        pendingTurnId = null;
        if (currentUtterance == null) return;
        String turnId = currentTurnId;
        currentUtterance = null;
        currentTurnId = null;
        long t = BridgeEvents.now();
        tts.stop();
        sink.emit(BridgeEvents.ttsStopped(turnId, t));
    }

    boolean isSpeaking() {
        return currentUtterance != null;
    }

    private void finished(String utteranceId, boolean error) {
        if (!utteranceId.equals(currentUtterance)) return; // 이미 멈춘 발화
        String turnId = currentTurnId;
        currentUtterance = null;
        currentTurnId = null;
        sink.emit(error ? BridgeEvents.error("TTS_ERROR", turnId) : BridgeEvents.ttsDone(turnId));
    }

    void shutdown() {
        if (tts != null) {
            tts.stop();
            tts.shutdown();
            tts = null;
        }
    }
}

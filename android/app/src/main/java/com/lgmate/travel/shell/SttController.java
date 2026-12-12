package com.lgmate.travel.shell;

import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.util.Log;

import java.util.ArrayList;

/**
 * 안드로이드 기본 SpeechRecognizer 로 듣는다. 메인 스레드에서만 부른다.
 * stopListening() 전까지 한 번 끝나면 다시 듣는다. 호출어·반향 제거는 이번 범위가 아니다.
 */
final class SttController {
    private static final String TAG = "MateStt";

    interface SpeechStartListener {
        /** 발화 시작을 감지한 순간. 여기서 TTS 를 먼저 멈추고 speech_start 를 보낸다(K-03). */
        void onSpeechStart(long tSpeechStart);
    }

    private final Context context;
    private final EventSink sink;
    private final SpeechStartListener startListener;
    private final Handler main = new Handler(Looper.getMainLooper());

    private SpeechRecognizer recognizer;
    private boolean listening;
    private long tSpeechEnd;

    SttController(Context context, EventSink sink, SpeechStartListener startListener) {
        this.context = context;
        this.sink = sink;
        this.startListener = startListener;
    }

    boolean isListening() {
        return listening;
    }

    void start() {
        if (listening) return;
        if (!SpeechRecognizer.isRecognitionAvailable(context)) {
            sink.emit(BridgeEvents.error("STT_UNAVAILABLE", null));
            return;
        }
        listening = true;
        begin();
    }

    void stop() {
        listening = false;
        main.removeCallbacksAndMessages(null);
        destroy();
    }

    private void begin() {
        if (!listening) return;
        destroy();
        recognizer = SpeechRecognizer.createSpeechRecognizer(context);
        recognizer.setRecognitionListener(new Listener());
        Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ko-KR");
        i.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
        i.putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, context.getPackageName());
        recognizer.startListening(i);
    }

    private void restartSoon(long delayMs) {
        main.postDelayed(this::begin, delayMs);
    }

    private void destroy() {
        if (recognizer != null) {
            recognizer.setRecognitionListener(null);
            recognizer.cancel();
            recognizer.destroy();
            recognizer = null;
        }
    }

    private static String first(Bundle b) {
        ArrayList<String> list = b == null ? null : b.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
        return list == null || list.isEmpty() ? "" : list.get(0);
    }

    private final class Listener implements RecognitionListener {
        @Override public void onReadyForSpeech(Bundle params) {}
        @Override public void onRmsChanged(float rmsdB) {}
        @Override public void onBufferReceived(byte[] buffer) {}
        @Override public void onEvent(int eventType, Bundle params) {}

        @Override public void onBeginningOfSpeech() {
            tSpeechEnd = 0;
            startListener.onSpeechStart(BridgeEvents.now());
        }

        @Override public void onEndOfSpeech() {
            tSpeechEnd = BridgeEvents.now();
        }

        @Override public void onPartialResults(Bundle partialResults) {
            String text = first(partialResults);
            if (!text.isEmpty()) sink.emit(BridgeEvents.sttPartial(text));
        }

        @Override public void onResults(Bundle results) {
            String text = first(results);
            if (!text.isEmpty()) {
                sink.emit(BridgeEvents.sttFinal(text, tSpeechEnd != 0 ? tSpeechEnd : BridgeEvents.now()));
            }
            restartSoon(100);
        }

        @Override public void onError(int error) {
            Log.d(TAG, "recognizer error " + error);
            switch (error) {
                case SpeechRecognizer.ERROR_NO_MATCH:
                case SpeechRecognizer.ERROR_SPEECH_TIMEOUT:
                    restartSoon(100); // 말이 없었을 뿐이다
                    break;
                case SpeechRecognizer.ERROR_RECOGNIZER_BUSY:
                    restartSoon(500);
                    break;
                case SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS:
                    listening = false;
                    destroy();
                    sink.emit(BridgeEvents.error("MIC_DENIED", null));
                    break;
                default:
                    listening = false;
                    destroy();
                    sink.emit(BridgeEvents.error("STT_ERROR_" + error, null));
            }
        }
    }
}

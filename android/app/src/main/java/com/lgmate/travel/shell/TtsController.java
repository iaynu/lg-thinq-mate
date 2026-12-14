package com.lgmate.travel.shell;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.MediaDataSource;
import android.media.MediaPlayer;
import android.os.Handler;
import android.os.Looper;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * 안드로이드 기본 TextToSpeech 로 읽는다. 메인 스레드에서만 부른다.
 * speech_url(계약 1.5.2)이 있으면 그 주소의 소리를 먼저 재생하고, 404거나 받지 못하면(4초 안에 시작하지 못하면)
 * 내장 TTS 로 text 를 읽는다. 어느 쪽이든 tts_done·tts_stopped·끼어들기 규칙은 같다.
 */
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

    // speech_url 재생. 응답의 Content-Type대로 MediaPlayer가 연다.
    static final long SPEECH_URL_TIMEOUT_MS = 4000;
    static final int MAX_SPEECH_BYTES = 2 * 1024 * 1024;
    private final ExecutorService fetches = Executors.newSingleThreadExecutor();
    private MediaPlayer player;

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

    /**
     * speechUrl 이 있으면 그 소리를 받아 재생하고, 받지 못하면(404·200 아님·4초 시간 초과·네트워크) 바로 text 를
     * 내장 TTS 로 읽는다. 재생 중이면 이전 것을 멈춘다(tts_stopped). 소리는 메모리에만 두고 저장하지 않는다.
     */
    void speak(String text, String turnId, String speechUrl) {
        if (speechUrl == null || speechUrl.isEmpty()) {
            speak(text, turnId);
            return;
        }
        cancel();
        final String id = "u" + (++seq);
        currentUtterance = id;
        currentTurnId = turnId;
        Runnable fallback = () -> {
            if (!id.equals(currentUtterance)) return; // 이미 멈췄거나 다른 발화
            releasePlayer();
            currentUtterance = null; // 같은 턴을 내장 TTS 로 이어 읽는다(멈춤 이벤트 없이)
            currentTurnId = null;
            speak(text, turnId);
        };
        fetches.submit(() -> {
            byte[] audio = fetch(speechUrl);
            main.post(() -> {
                if (!id.equals(currentUtterance)) return;
                if (audio == null) fallback.run();
                else play(id, audio, fallback);
            });
        });
    }

    /** 200이면 본문, 아니면 null. 시간 제한은 연결·읽기 합쳐 SPEECH_URL_TIMEOUT_MS 안쪽으로 둔다. */
    private static byte[] fetch(String url) {
        HttpURLConnection c = null;
        long deadline = System.currentTimeMillis() + SPEECH_URL_TIMEOUT_MS;
        try {
            c = (HttpURLConnection) new URL(url).openConnection();
            c.setInstanceFollowRedirects(false);
            c.setConnectTimeout((int) SPEECH_URL_TIMEOUT_MS);
            c.setReadTimeout((int) SPEECH_URL_TIMEOUT_MS);
            if (c.getResponseCode() != 200) return null;
            try (InputStream in = c.getInputStream()) {
                ByteArrayOutputStream got = new ByteArrayOutputStream();
                byte[] buf = new byte[8192];
                int n;
                while ((n = in.read(buf)) > 0) {
                    got.write(buf, 0, n);
                    if (got.size() > MAX_SPEECH_BYTES || System.currentTimeMillis() > deadline) return null;
                }
                return got.size() > 0 ? got.toByteArray() : null;
            }
        } catch (IOException | RuntimeException e) {
            Log.w(TAG, "speech_url fetch failed: " + e.getClass().getSimpleName());
            return null;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    private void play(String id, byte[] audio, Runnable fallback) {
        MediaPlayer p = new MediaPlayer();
        player = p;
        try {
            p.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
            p.setDataSource(new BytesSource(audio));
            p.setOnPreparedListener(mp -> {
                if (player == mp && id.equals(currentUtterance)) mp.start();
            });
            p.setOnCompletionListener(mp -> {
                if (player != mp) return;
                releasePlayer();
                finished(id, false);
            });
            p.setOnErrorListener((mp, what, extra) -> {
                Log.w(TAG, "speech_url play failed " + what + "/" + extra);
                if (player == mp) fallback.run();
                return true;
            });
            p.prepareAsync();
        } catch (RuntimeException e) {
            Log.w(TAG, "speech_url open failed: " + e.getClass().getSimpleName());
            fallback.run();
        }
    }

    /** 받은 소리를 MediaPlayer 에 메모리로 넘긴다. 형식은 MediaPlayer 가 내용으로 알아본다. */
    private static final class BytesSource extends MediaDataSource {
        private final byte[] data;

        BytesSource(byte[] data) {
            this.data = data;
        }

        @Override public int readAt(long position, byte[] buffer, int offset, int size) {
            if (position >= data.length) return -1;
            int n = (int) Math.min(size, data.length - position);
            System.arraycopy(data, (int) position, buffer, offset, n);
            return n;
        }

        @Override public long getSize() {
            return data.length;
        }

        @Override public void close() {}
    }

    private void releasePlayer() {
        MediaPlayer p = player;
        player = null;
        if (p != null) {
            try {
                p.reset();
            } catch (RuntimeException ignored) {
                // 이미 풀렸다
            }
            p.release();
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
        releasePlayer();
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
        releasePlayer();
        fetches.shutdownNow();
        if (tts != null) {
            tts.stop();
            tts.shutdown();
            tts = null;
        }
    }
}

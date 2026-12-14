package com.lgmate.travel.shell;

import android.annotation.SuppressLint;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/**
 * 서버 STT(계약 1.5.2). startListening({stt_url})부터 stopListening()까지 녹음해(WAV, PCM 16bit, 모노, 16kHz)
 * stt_url로 그대로 올리고, 서버 답(SttResult)을 브리지 이벤트로 바꾼다. 메인 스레드에서 부른다.
 *
 * - 시작: 재생 중인 TTS를 먼저 멈추고 speech_start(t_speech_start = 녹음 시작 시각). stt_partial은 없다.
 * - 처음 0.15초는 버린다(버튼 누르는 소리). 15초가 되면 셸이 스스로 끝내고 올린다.
 * - 끝: t_speech_end = 녹음이 끝난 시각. ok면 stt_final {text, t_speech_end, stt_id}, 아니면 error {error_code, say}.
 * - 셸 쪽 실패(네트워크, 200 아님, 4초 시간 초과, 깨진 응답)는 say 없이 error STT_FAILED. 단말 STT로 자동 전환하지 않는다.
 * - 새 녹음을 시작하면 앞 녹음의 늦은 답은 버린다(서버도 새것을 받는다).
 * - 녹음·받아쓴 글은 저장하거나 로그에 남기지 않는다.
 */
final class ServerSttController {
    private static final String TAG = "MateServerStt";
    static final int SAMPLE_RATE = 16000;
    static final int BYTES_PER_SECOND = SAMPLE_RATE * 2;
    static final int SKIP_BYTES = BYTES_PER_SECOND * 150 / 1000;   // 처음 0.15초
    static final int MAX_BYTES = BYTES_PER_SECOND * 15;             // 15초
    static final long UPLOAD_TIMEOUT_MS = 4000;

    interface StartListener {
        /** 녹음을 시작한 순간. TTS를 먼저 멈추고 speech_start를 보낸다(K-03, BRIDGE.md 1.5.2). */
        void onSpeechStart(long tSpeechStart);
    }

    private final EventSink sink;
    private final StartListener startListener;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService uploads = Executors.newCachedThreadPool();

    private AudioRecord record;
    private Thread reader;
    private volatile boolean recording;
    private ByteArrayOutputStream pcm;
    private String sttUrl;
    private int generation;          // 녹음 순번. 늦게 온 앞 녹음의 답을 버린다

    ServerSttController(EventSink sink, StartListener startListener) {
        this.sink = sink;
        this.startListener = startListener;
    }

    boolean isRecording() {
        return recording;
    }

    /** 마이크 권한은 부르는 쪽이 확인했다. */
    @SuppressLint("MissingPermission")
    void start(String url) {
        if (recording) return;
        int min = AudioRecord.getMinBufferSize(SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
        if (min <= 0) {
            sink.emit(BridgeEvents.error("STT_FAILED", null));
            return;
        }
        AudioRecord r;
        try {
            r = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT, Math.max(min, BYTES_PER_SECOND / 2));
        } catch (RuntimeException e) {
            sink.emit(BridgeEvents.error("STT_FAILED", null));
            return;
        }
        if (r.getState() != AudioRecord.STATE_INITIALIZED) {
            r.release();
            sink.emit(BridgeEvents.error("STT_FAILED", null));
            return;
        }
        generation++;
        sttUrl = url;
        record = r;
        pcm = new ByteArrayOutputStream(MAX_BYTES);
        recording = true;
        startListener.onSpeechStart(BridgeEvents.now()); // TTS를 먼저 멈춘 뒤 녹음을 연다
        try {
            r.startRecording();
        } catch (RuntimeException e) {
            release();
            sink.emit(BridgeEvents.error("STT_FAILED", null));
            return;
        }
        final AudioRecord source = r;
        final ByteArrayOutputStream target = pcm;
        final int mine = generation;
        reader = new Thread(() -> read(source, target, mine), "mate-record");
        reader.start();
    }

    /** 녹음을 끝내고 올린다. 녹음 중이 아니면 아무 일도 없다. */
    void stop() {
        if (!recording) return;
        long tSpeechEnd = BridgeEvents.now();
        recording = false;
        Thread t = reader;
        try {
            if (t != null) t.join(500);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        byte[] data;
        synchronized (this) {
            data = pcm.toByteArray();
        }
        String url = sttUrl;
        release();
        upload(url, wav(data), tSpeechEnd, generation);
    }

    /** 올리지 않고 버린다(앱을 닫을 때). */
    void cancel() {
        recording = false;
        generation++;
        release();
    }

    void shutdown() {
        cancel();
        uploads.shutdownNow();
    }

    private void release() {
        AudioRecord r = record;
        record = null;
        reader = null;
        if (r != null) {
            try {
                r.stop();
            } catch (RuntimeException ignored) {
                // 이미 멈췄다
            }
            r.release();
        }
    }

    /** 녹음 스레드. 처음 0.15초를 버리고 15초가 되면 메인 스레드에 끝내기를 맡긴다. */
    private void read(AudioRecord source, ByteArrayOutputStream target, int mine) {
        byte[] buffer = new byte[BYTES_PER_SECOND / 10];
        int skipped = 0;
        while (recording) {
            int n = source.read(buffer, 0, buffer.length);
            if (n <= 0) {
                if (n < 0) break; // 오류. stop()이 지금까지 모은 것으로 끝낸다
                continue;
            }
            int from = 0;
            if (skipped < SKIP_BYTES) {
                from = Math.min(n, SKIP_BYTES - skipped);
                skipped += from;
            }
            boolean full;
            synchronized (this) {
                int room = MAX_BYTES - target.size();
                target.write(buffer, from, Math.max(0, Math.min(n - from, room)));
                full = target.size() >= MAX_BYTES;
            }
            if (full) {
                main.post(() -> {
                    if (recording && generation == mine) stop();
                });
                return;
            }
        }
    }

    /** PCM 16bit 모노 16kHz → WAV(RIFF 머리 44바이트). */
    static byte[] wav(byte[] pcm) {
        ByteBuffer b = ByteBuffer.allocate(44 + pcm.length).order(ByteOrder.LITTLE_ENDIAN);
        b.put("RIFF".getBytes(StandardCharsets.US_ASCII)).putInt(36 + pcm.length).put("WAVE".getBytes(StandardCharsets.US_ASCII));
        b.put("fmt ".getBytes(StandardCharsets.US_ASCII)).putInt(16).putShort((short) 1).putShort((short) 1)
                .putInt(SAMPLE_RATE).putInt(BYTES_PER_SECOND).putShort((short) 2).putShort((short) 16);
        b.put("data".getBytes(StandardCharsets.US_ASCII)).putInt(pcm.length).put(pcm);
        return b.array();
    }

    private void upload(String url, byte[] body, long tSpeechEnd, int mine) {
        final HttpURLConnection[] open = new HttpURLConnection[1];
        Future<JSONObject> sent = uploads.submit(() -> post(url, body, open));
        uploads.submit(() -> {
            JSONObject event;
            try {
                event = toEvent(sent.get(UPLOAD_TIMEOUT_MS, TimeUnit.MILLISECONDS), tSpeechEnd);
            } catch (TimeoutException e) {
                sent.cancel(true);
                HttpURLConnection c = open[0];
                if (c != null) c.disconnect();
                Log.w(TAG, "upload timeout");
                event = BridgeEvents.error("STT_FAILED", null);
            } catch (Exception e) {
                Log.w(TAG, "upload failed: " + e.getClass().getSimpleName()); // 내용은 남기지 않는다
                event = BridgeEvents.error("STT_FAILED", null);
            }
            final JSONObject result = event;
            main.post(() -> {
                if (generation == mine) sink.emit(result); // 새 녹음이 시작됐으면 늦은 답은 버린다
            });
            return null;
        });
    }

    private static JSONObject post(String url, byte[] body, HttpURLConnection[] open) throws IOException, JSONException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        open[0] = c;
        try {
            c.setInstanceFollowRedirects(false); // 다른 출처로 넘어가지 않는다
            c.setConnectTimeout((int) UPLOAD_TIMEOUT_MS);
            c.setReadTimeout((int) UPLOAD_TIMEOUT_MS);
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "audio/wav");
            c.setFixedLengthStreamingMode(body.length);
            try (OutputStream out = c.getOutputStream()) {
                out.write(body);
            }
            if (c.getResponseCode() != 200) throw new IOException("http " + c.getResponseCode());
            try (InputStream in = c.getInputStream()) {
                ByteArrayOutputStream got = new ByteArrayOutputStream();
                byte[] buf = new byte[4096];
                int n;
                while ((n = in.read(buf)) > 0) {
                    got.write(buf, 0, n);
                    if (got.size() > 64 * 1024) throw new IOException("too large");
                }
                return new JSONObject(got.toString("UTF-8"));
            }
        } finally {
            c.disconnect();
        }
    }

    /** SttResult → stt_final 또는 error. 모양이 틀리면 깨진 응답이라 STT_FAILED. */
    static JSONObject toEvent(JSONObject result, long tSpeechEnd) {
        String status = result.optString("status", "");
        String sttId = result.optString("stt_id", "");
        if ("ok".equals(status)) {
            String text = result.optString("text", "");
            if (text.isEmpty() || sttId.isEmpty()) return BridgeEvents.error("STT_FAILED", null);
            return BridgeEvents.sttFinal(text, tSpeechEnd, sttId);
        }
        String code = result.optString("error_code", "");
        if (!code.matches("STT_NOISY|STT_EMPTY|STT_USE_TOUCH|STT_FAILED")) return BridgeEvents.error("STT_FAILED", null);
        String say = result.isNull("say") ? null : result.optString("say", null);
        return BridgeEvents.sttError(code, say);
    }
}

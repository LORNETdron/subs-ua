from pathlib import Path
F = {}
F["settings.gradle.kts"] = '''pluginManagement { repositories { google(); mavenCentral(); gradlePluginPortal() } }
dependencyResolutionManagement { repositories { google(); mavenCentral() } }
include(":app")
'''
F["build.gradle.kts"] = '''plugins {
    id("com.android.application") version "8.7.3" apply false
    id("org.jetbrains.kotlin.android") version "2.0.21" apply false
}
'''
F["gradle.properties"] = "android.useAndroidX=true\norg.gradle.jvmargs=-Xmx3g\n"
F["app/build.gradle.kts"] = '''plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}
android {
    namespace = "ua.subs"
    compileSdk = 35
    defaultConfig { applicationId = "ua.subs"; minSdk = 33; targetSdk = 35; versionCode = 1; versionName = "0.1" }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
}
dependencies { implementation("com.google.mlkit:translate:17.0.3") }
'''
F["app/src/main/AndroidManifest.xml"] = '''<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <uses-permission android:name="android.permission.RECORD_AUDIO" />
    <uses-permission android:name="android.permission.INTERNET" />
    <uses-permission android:name="android.permission.SYSTEM_ALERT_WINDOW" />
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE" />
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_MEDIA_PROJECTION" />
    <queries><intent><action android:name="android.speech.RecognitionService" /></intent>
        <intent><action android:name="android.intent.action.TTS_SERVICE" /></intent></queries>
    <application android:label="Субтитри UA">
        <activity android:name=".MainActivity" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
        <service android:name=".CaptureService" android:foregroundServiceType="mediaProjection" />
    </application>
</manifest>
'''
F["app/src/main/java/ua/subs/MainActivity.kt"] = '''package ua.subs

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.widget.Button
import android.widget.LinearLayout

class MainActivity : Activity() {
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(48, 500, 48, 48) }
        box.addView(Button(this).apply { text = "Старт"; setOnClickListener { start() } })
        box.addView(Button(this).apply {
            text = "Стоп"
            setOnClickListener { stopService(Intent(this@MainActivity, CaptureService::class.java)) }
        })
        setContentView(box)
    }

    private fun start() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
        } else if (!Settings.canDrawOverlays(this)) {
            startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
        } else {
            val mpm = getSystemService(MediaProjectionManager::class.java)
            startActivityForResult(mpm.createScreenCaptureIntent(), 2)
        }
    }

    override fun onActivityResult(request: Int, result: Int, data: Intent?) {
        if (request == 2 && result == RESULT_OK && data != null) {
            startForegroundService(Intent(this, CaptureService::class.java).putExtra("data", data))
            moveTaskToBack(true)
        }
    }
}
'''
F["app/src/main/java/ua/subs/CaptureService.kt"] = '''package ua.subs

import android.app.*
import android.content.ComponentName
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.graphics.PixelFormat
import android.media.*
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.*
import android.speech.*
import android.speech.tts.TextToSpeech
import java.util.Locale
import android.view.Gravity
import android.view.WindowManager
import android.widget.TextView
import com.google.mlkit.nl.translate.*

class CaptureService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private var view: TextView? = null
    private var projection: MediaProjection? = null
    private var record: AudioRecord? = null
    private var recognizer: SpeechRecognizer? = null
    private var tts: TextToSpeech? = null
    private var voiceReady = false
    private var mode = 0
    private var fails = 0
    private val modes: List<Pair<ComponentName?, Boolean>> by lazy {
        val list = mutableListOf<ComponentName?>()
        if (SpeechRecognizer.isOnDeviceRecognitionAvailable(this)) list.add(null)
        list.addAll(packageManager.queryIntentServices(Intent(RecognitionService.SERVICE_INTERFACE), 0)
            .map { ComponentName(it.serviceInfo.packageName, it.serviceInfo.name) }
            .sortedByDescending { it.packageName.startsWith("com.google") })
        list.flatMap { listOf(it to true, it to false) }
    }
    private var readEnd: ParcelFileDescriptor? = null
    @Volatile private var out: ParcelFileDescriptor.AutoCloseOutputStream? = null
    @Volatile private var running = false
    private val translator = Translation.getClient(
        TranslatorOptions.Builder().setSourceLanguage(TranslateLanguage.ENGLISH)
            .setTargetLanguage(TranslateLanguage.UKRAINIAN).build())

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, id: Int): Int {
        if (running) return START_NOT_STICKY
        val data = intent?.getParcelableExtra("data", Intent::class.java) ?: return START_NOT_STICKY
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel("c", "Субтитри", NotificationManager.IMPORTANCE_LOW))
        startForeground(1, Notification.Builder(this, "c").setContentTitle("Субтитри працюють")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now).build(),
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
        running = true
        showOverlay()
        tts = TextToSpeech(this) { status ->
            val t = tts
            if (status == TextToSpeech.SUCCESS && t != null &&
                t.setLanguage(Locale("uk", "UA")) >= TextToSpeech.LANG_AVAILABLE) {
                // ASSISTANT не захоплюється, тому апка не чує власний голос
                t.setAudioAttributes(AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ASSISTANT)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                voiceReady = true
            } else show("Немає українського голосу. Встановіть його в налаштуваннях синтезу мовлення.")
        }
        projection = getSystemService(MediaProjectionManager::class.java)
            .getMediaProjection(Activity.RESULT_OK, data)
        projection?.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() { stopSelf() }
        }, main)
        show("Завантажую модель перекладу…")
        translator.downloadModelIfNeeded()
            .addOnSuccessListener { if (running) { capture(); listen() } }
            .addOnFailureListener { show("Не вдалося завантажити модель: " + it.message) }
        return START_NOT_STICKY
    }

    private fun showOverlay() {
        view = TextView(this).apply {
            setTextColor(Color.WHITE); setBackgroundColor(0xCC000000.toInt())
            textSize = 18f; maxLines = 3; setPadding(24, 16, 24, 16)
        }
        val p = WindowManager.LayoutParams(-1, -2, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE,
            PixelFormat.TRANSLUCENT)
        p.gravity = Gravity.BOTTOM; p.y = 200; p.alpha = 0.8f
        getSystemService(WindowManager::class.java).addView(view, p)
    }

    private fun show(s: String) { main.post { view?.text = s } }

    private fun capture() {
        val config = AudioPlaybackCaptureConfiguration.Builder(projection!!)
            .addMatchingUsage(AudioAttributes.USAGE_MEDIA)
            .addMatchingUsage(AudioAttributes.USAGE_GAME).build()
        val format = AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .setSampleRate(16000).setChannelMask(AudioFormat.CHANNEL_IN_MONO).build()
        val r = AudioRecord.Builder().setAudioFormat(format).setBufferSizeInBytes(32000)
            .setAudioPlaybackCaptureConfig(config).build()
        record = r
        r.startRecording()
        Thread {
            val buf = ByteArray(3200)
            while (running) {
                val n = r.read(buf, 0, buf.size)
                if (n > 0) try { out?.write(buf, 0, n) } catch (e: Exception) { }
            }
            r.release()
        }.start()
    }

    private fun closePipe() {
        try { readEnd?.close() } catch (e: Exception) { }
        try { out?.close() } catch (e: Exception) { }
    }

    private fun listen() {
        if (!running) return
        recognizer?.destroy()
        closePipe()
        val pipe = ParcelFileDescriptor.createPipe()
        readEnd = pipe[0]
        out = ParcelFileDescriptor.AutoCloseOutputStream(pipe[1])
        if (modes.isEmpty()) { show("На телефоні немає служби розпізнавання мови"); return }
        val (service, segmented) = modes[mode % modes.size]
        val rec = if (service == null) SpeechRecognizer.createOnDeviceSpeechRecognizer(this)
        else SpeechRecognizer.createSpeechRecognizer(this, service)
        recognizer = rec
        val request = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-US")
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, pipe[0])
            .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, 1)
            .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
            .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, 16000)
        if (segmented) request.putExtra(RecognizerIntent.EXTRA_SEGMENTED_SESSION, RecognizerIntent.EXTRA_AUDIO_SOURCE)
        rec.setRecognitionListener(object : RecognitionListener {
            override fun onPartialResults(b: Bundle) { fails = 0; translate(b) }
            override fun onSegmentResults(b: Bundle) = translate(b, true)
            override fun onResults(b: Bundle) { translate(b, true); again() }
            override fun onEndOfSegmentedSession() = again()
            override fun onError(error: Int) {
                if (rec !== recognizer) return
                if (error != SpeechRecognizer.ERROR_NO_MATCH && error != SpeechRecognizer.ERROR_SPEECH_TIMEOUT) {
                    show("Помилка $error, спосіб ${mode % modes.size + 1} з ${modes.size}: " +
                        (service?.packageName ?: "на пристрої"))
                    if (error == SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE) rec.triggerModelDownload(request)
                    if (++fails >= 2) { fails = 0; mode++ }
                }
                again()
            }
            override fun onReadyForSpeech(p: Bundle?) {}
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(v: Float) {}
            override fun onBufferReceived(b: ByteArray?) {}
            override fun onEndOfSpeech() {}
            override fun onEvent(t: Int, p: Bundle?) {}
        })
        rec.startListening(request)
    }

    private fun again() { main.removeCallbacksAndMessages("again"); main.postDelayed({ listen() }, "again", 500) }

    private fun translate(b: Bundle, speak: Boolean = false) {
        val text = b.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull() ?: return
        if (text.isNotBlank()) translator.translate(text.takeLast(500)).addOnSuccessListener {
            show(it)
            val t = tts
            if (speak && voiceReady && running && t != null) {
                t.setSpeechRate(if (t.isSpeaking) 1.4f else 1.1f)
                t.speak(it, TextToSpeech.QUEUE_ADD, null, "s")
            }
        }
    }

    override fun onDestroy() {
        running = false
        main.removeCallbacksAndMessages(null)
        recognizer?.destroy()
        closePipe()
        try { record?.stop() } catch (e: Exception) { }
        projection?.stop()
        view?.let { getSystemService(WindowManager::class.java).removeView(it) }
        view = null
        translator.close()
        tts?.shutdown()
    }
}
'''
for name, body in F.items():
    p = Path(name); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(body, encoding="utf-8")

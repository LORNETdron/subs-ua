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
    defaultConfig { applicationId = "ua.subs"; minSdk = 33; targetSdk = 35; versionCode = 1; versionName = "0.2"; ndk { abiFilters += "arm64-v8a" } }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
}
dependencies {
    implementation("com.google.mlkit:translate:17.0.3")
    implementation("com.alphacephei:vosk-android:0.3.47")
    implementation("net.java.dev.jna:jna:5.13.0@aar")
}
'''
F["app/src/main/AndroidManifest.xml"] = '''<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <uses-permission android:name="android.permission.RECORD_AUDIO" />
    <uses-permission android:name="android.permission.INTERNET" />
    <uses-permission android:name="android.permission.SYSTEM_ALERT_WINDOW" />
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE" />
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_MEDIA_PROJECTION" />
    <queries><intent><action android:name="android.speech.RecognitionService" /></intent>
        <intent><action android:name="android.intent.action.TTS_SERVICE" /></intent></queries>
    <application android:label="Субтитри UA" android:theme="@android:style/Theme.Material.NoActionBar">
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
import android.widget.TextView
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.speech.tts.TextToSpeech
import java.util.Locale

class MainActivity : Activity() {
    private var tts: TextToSpeech? = null

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; setPadding(64, 220, 64, 64)
            setBackgroundColor(0xFF101418.toInt())
        }
        fun label(t: String, size: Float, color: Int) = TextView(this).apply {
            text = t; textSize = size; setTextColor(color); setPadding(0, 0, 0, 32)
        }
        fun button(t: String, color: Int, action: () -> Unit) = Button(this).apply {
            text = t; isAllCaps = false; textSize = 18f; setTextColor(Color.WHITE); stateListAnimator = null
            background = GradientDrawable().apply { setColor(color); cornerRadius = 48f }
            setOnClickListener { action() }
            box.addView(this, LinearLayout.LayoutParams(-1, 170).apply { bottomMargin = 32 })
        }
        box.addView(label("Субтитри UA", 34f, Color.WHITE))
        box.addView(label("Переклад англійських відео українською. Натисніть «Почати» й увімкніть відео.", 16f, 0xFFA8B3BD.toInt()))
        val status = label("", 15f, 0xFFFFC857.toInt())
        button("▶  Почати", 0xFF1F8A5B.toInt()) { start() }
        button("■  Зупинити", 0xFFB23A48.toInt()) { stopService(Intent(this, CaptureService::class.java)) }
        button("🔊  Перевірити голос", 0xFF2D3640.toInt()) {
            tts?.shutdown()
            tts = TextToSpeech(this) { code ->
                val t = tts
                if (code != TextToSpeech.SUCCESS || t == null) status.text = "Синтезатор мовлення не запустився"
                else if (t.setLanguage(Locale("uk", "UA")) < TextToSpeech.LANG_AVAILABLE)
                    status.text = "Немає українського голосу. Відкрийте налаштування голосу."
                else {
                    status.text = "Зараз має прозвучати фраза. Движок: " + t.defaultEngine
                    t.speak("Привіт! Озвучка працює.", TextToSpeech.QUEUE_FLUSH, null, "test")
                }
                Unit
            }
        }
        button("⚙  Налаштування голосу", 0xFF2D3640.toInt()) {
            try { startActivity(Intent("com.android.settings.TTS_SETTINGS")) }
            catch (e: Exception) { status.text = "Знайдіть «Синтез мовлення» в налаштуваннях телефону" }
            Unit
        }
        box.addView(status)
        setContentView(box)
    }

    override fun onDestroy() { tts?.shutdown(); super.onDestroy() }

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
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import java.util.Locale
import java.io.File
import org.json.JSONObject
import org.vosk.Model
import org.vosk.Recognizer
import android.view.Gravity
import android.view.WindowManager
import android.widget.TextView
import com.google.mlkit.nl.translate.*

class CaptureService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private var view: TextView? = null
    private var projection: MediaProjection? = null
    private var record: AudioRecord? = null
    private var tts: TextToSpeech? = null
    private var utterance = 0
    private var done = 0
    private val speechAttrs = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
    // поки озвучуємо, Android робить відео тихішим
    private val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
        .setAudioAttributes(speechAttrs).build()
    @Volatile private var voiceReady = false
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
                t.setAudioAttributes(speechAttrs)
                t.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(id: String) {}
                    override fun onDone(id: String) = release(id)
                    @Deprecated("Deprecated in Java")
                    override fun onError(id: String) = release(id)
                })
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
            .addOnSuccessListener { if (running) capture() }
            .addOnFailureListener { show("Не вдалося завантажити модель: " + it.message) }
        return START_NOT_STICKY
    }

    private fun release(id: String) {
        main.post {
            done = id.drop(1).toIntOrNull() ?: done
            if (id == "s$utterance") getSystemService(AudioManager::class.java).abandonAudioFocusRequest(focus)
        }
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
            .addMatchingUsage(AudioAttributes.USAGE_GAME)
        tts?.defaultEngine?.let {
            try { config.excludeUid(packageManager.getPackageUid(it, 0)) } catch (e: Exception) { }
        }
        val format = AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .setSampleRate(16000).setChannelMask(AudioFormat.CHANNEL_IN_MONO).build()
        val r = AudioRecord.Builder().setAudioFormat(format).setBufferSizeInBytes(32000)
            .setAudioPlaybackCaptureConfig(config.build()).build()
        record = r
        r.startRecording()
        Thread {
            var model: Model? = null
            var rec: Recognizer? = null
            try {
                show("Готую розпізнавання (перший запуск довший)…")
                val dir = File(filesDir, "model")
                val ready = File(filesDir, "model.ok")
                if (!ready.exists()) { copyAsset("model", dir); ready.createNewFile() }
                model = Model(dir.absolutePath)
                rec = Recognizer(model, 16000f)
                show(if (voiceReady) "Готово. Увімкніть відео англійською." else "Готово, але без озвучки: перевірте голос в апці.")
                val buf = ByteArray(3200)
                var silent = 0
                var last = ""
                var changed = 0L
                while (running) {
                    val n = r.read(buf, 0, buf.size)
                    if (n <= 0) continue
                    silent = if ((0 until n).all { buf[it] == 0.toByte() }) silent + 1 else 0
                    if (silent == 100) show("Звуку не чути: відео без звуку або застосунок забороняє захоплення.")
                    val now = SystemClock.elapsedRealtime()
                    if (rec.acceptWaveForm(buf, n)) {
                        finish(JSONObject(rec.result).optString("text"))
                        last = ""
                    } else {
                        val part = JSONObject(rec.partialResult).optString("partial")
                        if (part != last) { last = part; changed = now; preview(part) }
                        // коротка пауза або довга фраза: не чекаємо Vosk
                        if (part.isNotBlank() && (now - changed > 700 || part.split(" ").size >= 9)) {
                            finish(JSONObject(rec.finalResult).optString("text"))
                            rec.reset()
                            last = ""
                        }
                    }
                }
            } catch (e: Exception) {
                show("Помилка: " + e.message)
            } finally {
                rec?.close()
                model?.close()
                r.release()
            }
        }.start()
    }

    private fun copyAsset(path: String, target: File) {
        val children = assets.list(path) ?: emptyArray()
        if (children.isEmpty()) {
            assets.open(path).use { input -> target.outputStream().use { input.copyTo(it) } }
        } else {
            target.mkdirs()
            children.forEach { copyAsset("$path/$it", File(target, it)) }
        }
    }

    @Volatile private var lastUk = ""
    @Volatile private var phrase = 0
    private var busy = false
    private var previewAt = 0L

    // англійський текст видно одразу, переклад не частіше ніж раз на 0,8 с
    private fun preview(text: String) {
        if (!running || text.isBlank()) return
        show(lastUk + "\\n" + text)
        val now = SystemClock.elapsedRealtime()
        if (busy || now - previewAt < 800 || !text.contains(" ")) return
        busy = true
        previewAt = now
        val started = phrase
        translator.translate(text)
            .addOnSuccessListener { if (started == phrase) show(it + "\\n" + text) }
            .addOnCompleteListener { busy = false }
    }

    private fun finish(text: String) {
        if (!running || !text.trim().contains(" ")) return
        phrase++
        translator.translate(text).addOnSuccessListener {
            lastUk = it
            show(it)
            val t = tts
            if (voiceReady && running && t != null) {
                t.setSpeechRate(if (t.isSpeaking) 1.6f else 1.2f)
                val queue = if (utterance - done >= 2) TextToSpeech.QUEUE_FLUSH else TextToSpeech.QUEUE_ADD
                getSystemService(AudioManager::class.java).requestAudioFocus(focus)
                t.speak(it, queue, null, "s${++utterance}")
            }
        }
    }

    override fun onDestroy() {
        running = false
        main.removeCallbacksAndMessages(null)
        try { record?.stop() } catch (e: Exception) { }
        projection?.stop()
        view?.let { getSystemService(WindowManager::class.java).removeView(it) }
        view = null
        translator.close()
        tts?.shutdown()
        getSystemService(AudioManager::class.java).abandonAudioFocusRequest(focus)
    }
}
'''
for name, body in F.items():
    p = Path(name); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(body, encoding="utf-8")

import io, urllib.request, zipfile
NAME = "vosk-model-small-en-us-0.15"
data = urllib.request.urlopen(f"https://alphacephei.com/vosk/models/{NAME}.zip", timeout=300).read()
assets = Path("app/src/main/assets/model")
with zipfile.ZipFile(io.BytesIO(data)) as z:
    for item in z.infolist():
        if item.is_dir():
            continue
        target = assets / item.filename.split("/", 1)[1]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(z.read(item))
print("Model ready")

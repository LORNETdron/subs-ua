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
    defaultConfig { applicationId = "ua.subs"; minSdk = 33; targetSdk = 35; versionCode = (System.getenv("GITHUB_RUN_NUMBER") ?: "1").toInt(); versionName = "0.3." + (System.getenv("GITHUB_RUN_NUMBER") ?: "0"); ndk { abiFilters += "arm64-v8a" } }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
}
dependencies {
    implementation("com.google.mlkit:translate:17.0.3")
    implementation("com.google.mlkit:text-recognition:16.0.1")
    implementation("com.alphacephei:vosk-android:0.3.47")
    implementation("net.java.dev.jna:jna:5.13.0@aar")
    implementation(files("libs/sherpa-onnx.aar"))
}
'''
F["app/src/main/AndroidManifest.xml"] = '''<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <uses-permission android:name="android.permission.RECORD_AUDIO" />
    <uses-permission android:name="android.permission.INTERNET" />
    <uses-permission android:name="android.permission.SYSTEM_ALERT_WINDOW" />
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE" />
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_MEDIA_PROJECTION" />
    <queries><package android:name="com.google.android.youtube" /><intent><action android:name="android.speech.RecognitionService" /></intent>
        <intent><action android:name="android.intent.action.TTS_SERVICE" /></intent></queries>
    <application android:allowAudioPlaybackCapture="false" android:label="Субтитри UA" android:theme="@android:style/Theme.Material.NoActionBar">
        <activity android:name=".MainActivity" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
        <service android:name=".CaptionService" android:exported="false"
            android:permission="android.permission.BIND_ACCESSIBILITY_SERVICE">
            <intent-filter><action android:name="android.accessibilityservice.AccessibilityService" /></intent-filter>
            <meta-data android:name="android.accessibilityservice" android:resource="@xml/probe" />
        </service>
        <service android:name=".CaptureService" android:foregroundServiceType="mediaProjection" />
    </application>
</manifest>
'''
F["app/src/main/java/ua/subs/Voice.kt"] = '''package ua.subs

import android.content.Context
import android.media.*
import com.k2fsa.sherpa.onnx.*
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

// Власний український голос (Piper), працює без інтернету
class Voice(context: Context, private val onState: (String) -> Unit) {
    private val app = context.applicationContext
    private val exec = Executors.newSingleThreadExecutor()
    private val latest = AtomicInteger()
    @Volatile private var stopAt = 0

    fun stop() { stopAt = latest.get() }
    @Volatile private var closed = false
    private var engine: OfflineTts? = null
    private var stress: Stress? = null
    private var held: AudioFocusRequest? = null
    private val audio = app.getSystemService(AudioManager::class.java)
    private val attrs = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
    private fun request() = AudioFocusRequest.Builder(
        if (app.getSharedPreferences("s", 0).getBoolean("pause", false)) AudioManager.AUDIOFOCUS_GAIN_TRANSIENT
        else AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK).setAudioAttributes(attrs).build()

    init {
        exec.execute {
            try {
                val dir = File(app.filesDir, "voice")
                val ok = File(app.filesDir, "voice3.ok")
                if (!ok.exists()) { copy("voice", dir); ok.createNewFile() }
                val vits = OfflineTtsVitsModelConfig(model = File(dir, "uk_UA-ukrainian_tts-medium.onnx").path,
                    tokens = File(dir, "tokens.txt").path, dataDir = File(dir, "espeak-ng-data").path)
                engine = OfflineTts(config = OfflineTtsConfig(model = OfflineTtsModelConfig(vits = vits, numThreads = 4)))
                val dict = File(app.filesDir, "stress.txt")
                if (!dict.exists()) {
                    val part = File(app.filesDir, "stress.part")
                    copy("stress.txt", part)
                    part.renameTo(dict)
                }
                stress = Stress(dict)
                onState("Український голос готовий")
            } catch (e: Throwable) { onState("Помилка голосу: " + e.message) }
        }
    }

    fun speak(text: String, female: Boolean? = null, force: Boolean = false) {
        if (closed) return
        val id = latest.incrementAndGet()
        exec.execute {
            // якщо вже є дві новіші фрази, цю пропускаємо
            val waits = app.getSharedPreferences("s", 0).getBoolean("pause", false)
            if (closed || id <= stopAt || latest.get() - id >= (if (waits) 6 else 2)) return@execute
            try {
                val low = Numbers.apply(text).replace(0x2019.toChar(), 39.toChar())
                val from = android.os.SystemClock.elapsedRealtime()
                val a = engine?.generate(stress?.apply(low) ?: low, app.getSharedPreferences("s", 0).getInt("voice", 0).let { if (it == 3 || force) (if (female == true) 0 else 1) else it },
                    // відстаємо: говоримо трохи швидше
                    app.getSharedPreferences("s", 0).getFloat("speed", 1.3f) .let { if (latest.get() > id) minOf(it + 0.2f, 1.6f) else minOf(it, 1.6f) })
                    ?: return@execute
                Translate.log.addLast("голос: " + (android.os.SystemClock.elapsedRealtime() - from) + " мс")
                play(a.samples, a.sampleRate, id)
            } catch (e: Throwable) { onState("Помилка озвучки: " + e.message) }
        }
    }

    private fun play(speech: FloatArray, rate: Int, id: Int) {
        if (speech.isEmpty() || closed) return
        // тиша на початку й у кінці, щоб Bluetooth не з'їдав склади
        val lead = rate / 5
        val samples = FloatArray(lead + speech.size + rate / 3)
        speech.copyInto(samples, lead)
        val track = AudioTrack.Builder().setAudioAttributes(attrs)
            .setAudioFormat(AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_FLOAT)
                .setSampleRate(rate).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
            .setBufferSizeInBytes(samples.size * 4).setTransferMode(AudioTrack.MODE_STATIC).build()
        // вирівнюємо й підсилюємо голос
        val peak = samples.maxOf { kotlin.math.abs(it) }
        if (peak > 0f) for (i in samples.indices) samples[i] = samples[i] * 0.98f / peak
        val boost = try {
            android.media.audiofx.LoudnessEnhancer(track.audioSessionId).apply { setTargetGain(900); enabled = true }
        } catch (e: Exception) { null }
        if (held == null && !app.getSharedPreferences("s", 0).getBoolean("normal", false)) held = request().also { audio.requestAudioFocus(it) }
        try {
            track.write(samples, 0, samples.size, AudioTrack.WRITE_BLOCKING)
            track.play()
            var left = samples.size * 1000L / rate + 1500
            // чекаємо, доки справді відтвориться все
            while (!closed && id > stopAt && left > 0 && track.playbackHeadPosition < samples.size) { Thread.sleep(30); left -= 30 }
        } finally {
            boost?.release()
            track.release()
            if (closed || id <= stopAt || latest.get() == id) held?.let { audio.abandonAudioFocusRequest(it); held = null }
        }
    }

    private fun copy(path: String, target: File) {
        val children = app.assets.list(path) ?: emptyArray()
        if (children.isEmpty()) {
            app.assets.open(path).use { i -> target.outputStream().use { i.copyTo(it) } }
        } else {
            target.mkdirs()
            children.forEach { copy("$path/$it", File(target, it)) }
        }
    }

    fun close() {
        closed = true
        exec.execute {
            held?.let { audio.abandonAudioFocusRequest(it) }
            engine?.release()
        }
        exec.shutdown()
    }
}
'''
F["app/src/main/java/ua/subs/CaptionTracker.kt"] = '''package ua.subs

// Вирішує, які нові слова субтитрів уже час озвучити
class CaptionTracker {
    private var words = listOf<String>()
    private var spoken = listOf<String>()
    private var changedAt = 0L

    private fun key(w: String) = w.lowercase().filter { it.isLetterOrDigit() }

    // OCR інколи плутає одну літеру
    private fun same(a: String, b: String) = a == b ||
        (a.length > 3 && a.length == b.length && a.indices.count { a[it] != b[it] } == 1)

    private fun overlap(old: List<String>, new: List<String>): Int {
        for (n in minOf(old.size, new.size) downTo 1)
            if ((0 until n).all { same(old[old.size - n + it], new[it]) }) return n
        return 0
    }

    private fun fresh(): List<String> {
        val keys = words.map { key(it) }
        val line = " " + spoken.takeLast(14).joinToString(" ") + " "
        if (line.contains(" " + keys.joinToString(" ") + " ")) return emptyList()
        return words.drop(overlap(spoken, keys))
    }

    private fun emit(): String? {
        val new = fresh()
        if (new.isEmpty() || (new.size < 2 && new[0].last() !in ".?!。？！")) return null
        spoken = (spoken + new.map { key(it) }).takeLast(40)
        return new.joinToString(" ")
    }

    fun update(text: String, now: Long): String? {
        val next = text.split(" ").filter { key(it).isNotEmpty() }
        var out: String? = null
        if (next.isEmpty() && now - changedAt > 2500 && fresh().isEmpty()) { spoken = emptyList(); words = emptyList() }
        if (next.isNotEmpty() && next.map { key(it) } != words.map { key(it) }) {
            // субтитр повністю змінився: спершу віддаємо те, що не встигли
            if (overlap(words.map { key(it) }, next.map { key(it) }) == 0) out = emit()
            words = next
            changedAt = now
        }
        if (out != null) return out
        val new = fresh()
        val wait = now - changedAt
        val sentence = new.lastOrNull()?.let { it.endsWith(".") || it.endsWith("?") || it.endsWith("!") } == true
        return if (new.size >= 16 || (sentence && wait >= 250) || wait >= 1000) emit() else null
    }
}
'''
F["app/src/main/java/ua/subs/ScreenReader.kt"] = '''package ua.subs

import android.content.Context
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.os.*
import android.view.WindowManager
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.latin.TextRecognizerOptions

// Читає англійські субтитри з області відео
class ScreenReader(private val context: Context, private val projection: MediaProjection,
                   private val onPhrase: (String) -> Unit) {
    private val main = Handler(Looper.getMainLooper())
    private val ocr = TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS)
    private var display: VirtualDisplay? = null
    private var reader: ImageReader? = null
    private var width = 0
    private var height = 0
    private var busy = false
    private var closed = false
    private val tracker = CaptionTracker()

    private val tick = object : Runnable {
        override fun run() {
            if (closed) return
            resize()
            grab()
            main.postDelayed(this, 400)
        }
    }

    fun start() { main.post(tick) }

    private fun resize() {
        val b = context.getSystemService(WindowManager::class.java).maximumWindowMetrics.bounds
        if (b.width() == width && b.height() == height) return
        width = b.width(); height = b.height()
        val next = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2)
        val d = display
        if (d == null) display = projection.createVirtualDisplay("subs", width, height,
            context.resources.displayMetrics.densityDpi,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, next.surface, null, null)
        else { d.resize(width, height, context.resources.displayMetrics.densityDpi); d.surface = next.surface }
        reader?.close()
        reader = next
    }

    private fun grab() {
        if (busy) return
        val image = reader?.acquireLatestImage()
        if (image == null) { feed(""); return }
        val plane = image.planes[0]
        val full = Bitmap.createBitmap(plane.rowStride / plane.pixelStride, image.height, Bitmap.Config.ARGB_8888)
        full.copyPixelsFromBuffer(plane.buffer)
        image.close()
        // вертикально відео зверху, горизонтально субтитри внизу
        val top = if (height > width) height * 18 / 100 else height * 55 / 100
        val bottom = if (height > width) height * 31 / 100 else height * 96 / 100
        val crop = Bitmap.createBitmap(full, 0, top, width, bottom - top)
        busy = true
        ocr.process(InputImage.fromBitmap(crop, 0))
            .addOnSuccessListener { result ->
                // субтитри це центровані рядки; решту (кнопки, логотипи) відкидаємо
                val lines = result.textBlocks.flatMap { it.lines }
                // видно кнопки плеєра з часом: цей кадр пропускаємо
                val controls = lines.any { Regex("[0-9]+:[0-9][0-9]").containsMatchIn(it.text) }
                val text = if (controls) "" else lines.filter {
                    val r = it.boundingBox
                    r != null && onDark(crop, r) && Math.abs(r.centerX() - width / 2) < width / 5 && it.text.contains(" ") &&
                        it.text.count { c -> c.isLetter() || c == ' ' } > it.text.length * 8 / 10
                }.joinToString(" ") { it.text }
                feed(text)
            }
            .addOnCompleteListener { busy = false }
    }

    private fun onDark(b: Bitmap, r: android.graphics.Rect): Boolean {
        fun dark(x: Int, y: Int): Boolean {
            val c = b.getPixel(x.coerceIn(0, b.width - 1), y.coerceIn(0, b.height - 1))
            return (android.graphics.Color.red(c) * 3 + android.graphics.Color.green(c) * 6 +
                android.graphics.Color.blue(c)) / 10 < 90
        }
        return listOf(dark(r.left - 6, r.centerY()), dark(r.right + 6, r.centerY()),
            dark(r.left - 6, r.bottom), dark(r.right + 6, r.bottom)).count { it } >= 3
    }

    private fun feed(text: String) {
        if (closed) return
        tracker.update(text, SystemClock.elapsedRealtime())?.let(onPhrase)
    }

    fun close() {
        closed = true
        main.removeCallbacks(tick)
        display?.release()
        reader?.close()
        ocr.close()
    }
}
'''
F["app/src/main/res/xml/probe.xml"] = '''<accessibility-service xmlns:android="http://schemas.android.com/apk/res/android"
    android:accessibilityEventTypes="typeWindowContentChanged|typeWindowStateChanged"
    android:packageNames="com.google.android.youtube"
    android:accessibilityFeedbackType="feedbackGeneric"
    android:accessibilityFlags="flagReportViewIds|flagIncludeNotImportantViews"
    android:canRetrieveWindowContent="true"
    android:notificationTimeout="100" />
'''
F["app/src/main/java/ua/subs/CaptionService.kt"] = '''package ua.subs

import android.accessibilityservice.AccessibilityService
import android.graphics.Color
import android.graphics.PixelFormat
import android.os.*
import android.view.Gravity
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.widget.TextView
import android.widget.LinearLayout
import android.view.View
import com.google.mlkit.nl.translate.*

// Бере субтитри прямо з YouTube і лише їх
class CaptionService : AccessibilityService() {
    companion object { var instance: CaptionService? = null }
    private val main = Handler(Looper.getMainLooper())
    private var translator: Translator? = null
    private var online: Translate? = null
    private var voice: Voice? = null
    private var view: TextView? = null
    private var bar: LinearLayout? = null
    private var paused = false
    private var forced: Boolean? = null
    private var seenAt = 0L
    private var insideAt = 0L
    private var tracker = CaptionTracker()
    private var latest = ""

    private val tick = object : Runnable {
        override fun run() {
            feed()
            main.postDelayed(this, 200)
        }
    }

    override fun onServiceConnected() { instance = this }

    fun begin() {
        end()
        tracker = CaptionTracker()
        val lang = getSharedPreferences("s", 0).getString("lang", "en") ?: "en"
        val t = Translation.getClient(TranslatorOptions.Builder()
            .setSourceLanguage(if (lang == "auto" || lang == "uk") "en" else lang)
            .setTargetLanguage(TranslateLanguage.UKRAINIAN).build())
        translator = t
        online = Translate(this, t, lang)
        voice = Voice(this) { m -> if (m.startsWith("Помилка")) main.post { view?.text = m } }
        val v = TextView(this).apply {
            setTextColor(Color.WHITE); setBackgroundColor(0xCC000000.toInt())
            textSize = 17f; maxLines = 3; setPadding(24, 12, 24, 12)
            text = "Завантажую переклад…"
        }
        view = v
        paused = false
        seenAt = SystemClock.elapsedRealtime()
        val box = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; background = android.graphics.drawable.GradientDrawable().apply { setColor(0xF0000000.toInt()); cornerRadius = 36f; setStroke(3, skin(this@CaptionService).accent) } }
        v.setTextColor(Color.WHITE)
        fun key(label: String, action: (TextView) -> Unit) = TextView(this).apply {
            text = label; textSize = 22f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setOnClickListener { action(this) }
        }
        v.setBackgroundColor(0)
        box.addView(v, LinearLayout.LayoutParams(0, -2, 1f))
        box.addView(key("⏸") { b ->
            paused = !paused
            b.text = if (paused) "▶" else "⏸"
            if (paused) { voice?.stop(); view?.text = "Переклад на паузі" }
            else { tracker = CaptionTracker(); view?.text = "Перекладаю…" }
        }, LinearLayout.LayoutParams(130, -1))
        box.addView(key(if (forced == null) "А" else if (forced == true) "♀" else "♂") { b ->
            forced = when (forced) { null -> false; false -> true; else -> null }
            b.text = if (forced == null) "А" else if (forced == true) "♀" else "♂"
        }, LinearLayout.LayoutParams(110, -1))
        box.addView(key("✕") { end() }, LinearLayout.LayoutParams(130, -1))
        bar = box
        getSystemService(WindowManager::class.java).addView(box, place())
        val ready = "Увімкніть на YouTube субтитри: " + LANGS.first { it.first == lang }.second
        if (lang == "auto" || lang == "uk") { v.text = ready; main.post(tick) }
        else t.downloadModelIfNeeded()
            .addOnSuccessListener { if (translator === t) { v.text = ready; main.post(tick) } }
            .addOnFailureListener {
                if (translator !== t) return@addOnFailureListener
                if (getSharedPreferences("s", 0).getBoolean("online", false)) main.post(tick)
                else v.text = "Не вдалося завантажити переклад. Перевірте інтернет і почніть знову."
            }
    }

    fun end() {
        main.removeCallbacks(tick)
        stopService(android.content.Intent(this, CaptureService::class.java))
        bar?.let { getSystemService(WindowManager::class.java).removeView(it) }
        bar = null
        view = null
        voice?.close(); voice = null
        online?.close(); online = null
        translator?.close(); translator = null
    }

    private fun place(): WindowManager.LayoutParams {
        val p = WindowManager.LayoutParams(-1, -2, WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT)
        val wide = resources.configuration.orientation ==
            android.content.res.Configuration.ORIENTATION_LANDSCAPE
        p.gravity = if (wide) Gravity.TOP else Gravity.BOTTOM
        p.y = if (wide) 0 else 200
        return p
    }

    override fun onConfigurationChanged(c: android.content.res.Configuration) {
        super.onConfigurationChanged(c)
        bar?.let { getSystemService(WindowManager::class.java).updateViewLayout(it, place()) }
    }

    private fun feed() {
        if (translator == null) return
        val root = rootInActiveWindow ?: return
        // поза YouTube смужку ховаємо
        if (root.packageName == "com.google.android.youtube") insideAt = SystemClock.elapsedRealtime()
        val inside = SystemClock.elapsedRealtime() - insideAt < 2500
        bar?.visibility = if (inside) View.VISIBLE else View.GONE
        if (!inside) { voice?.stop(); return }
        if (paused) return
        val nodes = root.findAccessibilityNodeInfosByViewId(
            "com.google.android.youtube:id/subtitle_window_identifier") ?: emptyList()
        val rect = android.graphics.Rect()
        val text = nodes.sortedBy { it.getBoundsInScreen(rect); rect.top }
            .joinToString(" ") { (it.text ?: it.contentDescription ?: "").toString() }
            .filter { it.category != CharCategory.FORMAT }
            .replace(Regex("\\\\[[^\\\\]]*\\\\]|>>|♪|_+"), " ").replace(Regex("\\\\s+"), " ").trim()
        val cjk = text.any { it.code in 0x3040..0x30FF || it.code in 0x4E00..0x9FFF }
        latest = if (cjk) text.filter { !it.isWhitespace() }.toList().joinToString(" ") else text
        val now = SystemClock.elapsedRealtime()
        if (text.isNotEmpty()) seenAt = now
        else if (now - seenAt > 15000) view?.text = "Не бачу субтитрів: увімкніть CC обраною мовою"
        val found = tracker.update(latest, SystemClock.elapsedRealtime()) ?: return
        val phrase = if (cjk) found.replace(" ", "") else found
        val t = translator ?: return
        val auto = getSharedPreferences("s", 0).getInt("voice", 0) == 3
        val female = forced ?: if (auto) Speaker.female() else null
        if (auto) Translate.log.addLast("стать: " + (if (female == true) "жінка" else "чоловік") + ", " + Speaker.info)
        online?.run(phrase) {
            if (translator === t) {
                val uk = if (female == true) Feminine.apply(it) else it
                view?.text = uk; voice?.speak(uk, female, forced != null)
            }
        }
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) { if (view != null) feed() }
    override fun onInterrupt() {}
    override fun onDestroy() { end(); instance = null; super.onDestroy() }
}
'''
F["app/src/main/java/ua/subs/Stress.kt"] = '''package ua.subs

import java.io.File
import java.io.RandomAccessFile
import java.nio.channels.FileChannel

// Ставить наголоси за відсортованим словником "слово<TAB>позиції"
class Stress(file: File) {
    private val map = RandomAccessFile(file, "r").use { it.channel.map(FileChannel.MapMode.READ_ONLY, 0, it.length()) }

    private fun lineAt(start: Int): String {
        var end = start
        while (end < map.limit() && map.get(end) != 10.toByte()) end++
        val bytes = ByteArray(end - start)
        for (i in bytes.indices) bytes[i] = map.get(start + i)
        return String(bytes, Charsets.UTF_8)
    }

    private fun find(word: String): List<Int>? {
        var low = 0
        var high = map.limit()
        while (low < high) {
            var start = (low + high) / 2
            while (start > 0 && map.get(start - 1) != 10.toByte()) start--
            val line = lineAt(start)
            val key = line.substringBefore(9.toChar())
            val order = key.compareTo(word)
            if (order == 0) return line.substringAfter(9.toChar()).split(",").map { it.toInt() }
            if (order < 0) low = start + line.toByteArray().size + 1 else high = start
        }
        return null
    }

    fun apply(text: String): String = Regex("[а-щьюяєіїґ']+").replace(text) { m ->
        val positions = find(m.value) ?: return@replace m.value
        val out = StringBuilder(m.value)
        positions.sortedDescending().forEach { if (it <= out.length) out.insert(it, 0x301.toChar()) }
        out.toString()
    }
}
'''
F["app/src/main/java/ua/subs/Translate.kt"] = '''package ua.subs

import android.content.Context
import android.os.Handler
import android.os.Looper
import com.google.mlkit.nl.translate.Translator
import org.json.JSONArray
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.util.concurrent.Executors

// Мови субтитрів: код і назва
val LANGS = listOf("en" to "English", "auto" to "Авто (онлайн)", "ru" to "Русский", "uk" to "Українська",
    "es" to "Español", "de" to "Deutsch", "fr" to "Français", "pl" to "Polski",
    "zh" to "中文", "ja" to "日本語", "ko" to "한국어")

// Онлайн-переклад, якщо його ввімкнено; інакше та при помилці на телефоні
class Translate(private val context: Context, private val offline: Translator, private val source: String = "en") {
    // останні 30 перекладів, лише в пам'яті
    companion object { val log = ArrayDeque<String>() }
    private fun note(source: String, result: String, how: String) {
        log.addLast("EN: " + source + " | UK (" + how + "): " + result)
        while (log.size > 30) log.removeFirst()
    }
    private val exec = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    fun run(text: String, done: (String) -> Unit) {
        if (exec.isShutdown) return
        if (source == "uk") { main.post { note(text, text, "без перекладу"); done(text) }; return }
        val from = android.os.SystemClock.elapsedRealtime()
        exec.execute {
            val online = if (source == "auto" || context.getSharedPreferences("s", 0).getBoolean("online", false)) fetch(text) else null
            main.post {
                if (exec.isShutdown) return@post
                if (online != null) { note(text, online, "онлайн " + (android.os.SystemClock.elapsedRealtime() - from) + " мс"); done(online) }
                else offline.translate(text)
                    .addOnSuccessListener { note(text, it, "телефон"); done(it) }
                    .addOnFailureListener { note(text, "ПОМИЛКА " + it.message, "телефон") }
            }
        }
    }

    private fun fetch(text: String): String? = try {
        val c = URL("https://translate.googleapis.com/translate_a/single?client=gtx&sl=" + (if (source == "zh") "zh-CN" else source) + "&tl=uk&dt=t&q=" +
            URLEncoder.encode(text, "UTF-8")).openConnection() as HttpURLConnection
        c.connectTimeout = 2500
        c.readTimeout = 2500
        val parts = JSONArray(c.inputStream.bufferedReader().use { it.readText() }).getJSONArray(0)
        (0 until parts.length()).joinToString("") { parts.getJSONArray(it).getString(0) }.ifBlank { null }
    } catch (e: Exception) { null }

    fun close() { exec.shutdownNow() }
}
'''
F["app/src/main/java/ua/subs/Numbers.kt"] = '''package ua.subs

// Голос читає лише українські літери: цифри й латиницю переводимо в слова
object Numbers {
    private val ones = "нуль один два три чотири п'ять шість сім вісім дев'ять десять одинадцять дванадцять тринадцять чотирнадцять п'ятнадцять шістнадцять сімнадцять вісімнадцять дев'ятнадцять".split(" ")
    private val tens = "- - двадцять тридцять сорок п'ятдесят шістдесят сімдесят вісімдесят дев'яносто".split(" ")
    private val hundreds = "- сто двісті триста чотириста п'ятсот шістсот сімсот вісімсот дев'ятсот".split(" ")

    private fun triple(n: Int, female: Boolean): List<String> {
        val out = mutableListOf<String>()
        if (n >= 100) out.add(hundreds[n / 100])
        var r = n % 100
        if (r >= 20) { out.add(tens[r / 10]); r %= 10 }
        if (r > 0) out.add(if (female && r == 1) "одна" else if (female && r == 2) "дві" else ones[r])
        return out
    }

    private fun form(n: Int, one: String, few: String, many: String) =
        if (n % 100 in 11..14) many else if (n % 10 == 1) one else if (n % 10 in 2..4) few else many

    fun words(value: Long): String {
        if (value == 0L) return ones[0]
        val out = mutableListOf<String>()
        fun group(size: Long, female: Boolean, one: String, few: String, many: String) {
            val n = (value / size % 1000).toInt()
            if (n == 0) return
            out.addAll(triple(n, female)); out.add(form(n, one, few, many))
        }
        group(1_000_000_000L, false, "мільярд", "мільярди", "мільярдів")
        group(1_000_000L, false, "мільйон", "мільйони", "мільйонів")
        group(1000L, true, "тисяча", "тисячі", "тисяч")
        out.addAll(triple((value % 1000).toInt(), false))
        return out.joinToString(" ")
    }

    private fun number(s: String): String {
        val v = s.toLongOrNull()
        return if (v != null && v < 1_000_000_000_000L) words(v)
        else s.map { ones[it - '0'] }.joinToString(" ")
    }

    private val latin = listOf("sh" to "ш", "ch" to "ч", "th" to "т", "ph" to "ф", "oo" to "у", "ee" to "і",
        "a" to "а", "b" to "б", "c" to "к", "d" to "д", "e" to "е", "f" to "ф", "g" to "г", "h" to "х",
        "i" to "і", "j" to "дж", "k" to "к", "l" to "л", "m" to "м", "n" to "н", "o" to "о", "p" to "п",
        "q" to "к", "r" to "р", "s" to "с", "t" to "т", "u" to "у", "v" to "в", "w" to "в", "x" to "кс",
        "y" to "й", "z" to "з")

    fun apply(text: String): String {
        var t = text.lowercase()
        // 1,000,000 або 10 000 -> 1000000
        t = Regex("(?<=[0-9])[, \\u00a0](?=[0-9]{3}(?![0-9]))").replace(t, "")
        t = Regex("[$] ?([0-9]+(?:[.,][0-9]+)?)").replace(t) { it.groupValues[1] + " доларів" }
        t = t.replace("%", " відсотків")
        t = Regex("([0-9]+)[.,]([0-9]+)").replace(t) { number(it.groupValues[1]) + " кома " + number(it.groupValues[2]) }
        t = Regex("[0-9]+").replace(t) { " " + number(it.value) + " " }
        t = Regex("[a-z]+").replace(t) { m -> latin.fold(m.value) { w, p -> w.replace(p.first, p.second) } }
        return t.replace(Regex(" +"), " ").trim()
    }
}
'''
F["app/src/main/java/ua/subs/Ridge.kt"] = '''package ua.subs

import android.content.Context
import android.graphics.*
import android.view.View
import kotlin.math.exp
import kotlin.math.sin

// Фіолетовий "гірський хребет" з ліній
class Ridge(context: Context) : View(context) {
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val fill = Paint().apply { color = Color.BLACK }

    private fun hill(u: Float, c: Float, w: Float) = exp(-((u - c) / w) * ((u - c) / w))

    override fun onDraw(canvas: Canvas) {
        val d = resources.displayMetrics.density
        val rows = 28
        for (i in 0 until rows) {
            val path = Path()
            val base = height * 0.56f + i * height * 0.015f
            for (k in 0..90) {
                val u = k / 90f
                val h = 0.50f * hill(u, 0.40f + i * 0.004f, 0.13f) + 0.34f * hill(u, 0.70f - i * 0.003f, 0.11f) +
                    0.14f * hill(u, 0.17f, 0.09f)
                val rough = sin(u * 61f + i * 0.45f) * 0.010f + sin(u * 23f + i * 0.2f) * 0.014f
                val y = base - height * (h * (1f - i / 40f) + rough)
                if (k == 0) path.moveTo(0f, y) else path.lineTo(u * width, y)
            }
            val under = Path(path).apply { lineTo(width.toFloat(), height.toFloat()); lineTo(0f, height.toFloat()); close() }
            canvas.drawPath(under, fill)
            line.color = Color.argb(if (i == 0) 255 else 170 - i * 5, 150, 105, 255)
            line.strokeWidth = if (i == 0) 2f * d else 0.9f * d
            if (i == 0) line.setShadowLayer(14f * d, 0f, 0f, 0xFFA855F7.toInt()) else line.clearShadowLayer()
            canvas.drawPath(path, line)
        }
    }
}
'''
F["app/src/main/java/ua/subs/Speaker.kt"] = '''package ua.subs

// Визначає за висотою голосу, хто говорить: чоловік чи жінка
object Speaker {
    private val frame = ShortArray(640)
    private var filled = 0
    private val pitches = ArrayDeque<Pair<Long, Float>>()
    private var last: Boolean? = null
    var info = "немає звуку"
        private set

    @Synchronized fun reset() { pitches.clear(); filled = 0; last = null }

    @Synchronized fun feed(buf: ByteArray, n: Int, now: Long) {
        var i = 0
        while (i + 1 < n) {
            frame[filled++] = ((buf[i].toInt() and 255) or (buf[i + 1].toInt() shl 8)).toShort()
            i += 2
            if (filled == frame.size) { pitch()?.let { pitches.addLast(now to it) }; filled = 0 }
        }
        while (pitches.isNotEmpty() && now - pitches.first().first > 4000) pitches.removeFirst()
    }

    // автокореляція: шукаємо період у межах 75..350 Гц
    private fun pitch(): Float? {
        var energy = 0.0
        for (s in frame) energy += s.toDouble() * s
        if (energy / frame.size < 250_000.0) return null
        val score = DoubleArray(214)
        for (lag in 45 until 214) {
            var ab = 0.0; var aa = 0.0; var bb = 0.0
            for (i in 0 until frame.size - lag) {
                val a = frame[i].toDouble(); val b = frame[i + lag].toDouble()
                ab += a * b; aa += a * a; bb += b * b
            }
            score[lag] = ab / (Math.sqrt(aa * bb) + 1.0)
        }
        val best = score.maxOrNull() ?: return null
        if (best < 0.7) return null
        var lag = (46 until 213).firstOrNull { score[it] > best * 0.9 && score[it] >= score[it - 1] && score[it] >= score[it + 1] } ?: return null
        return 16000f / lag
    }

    @Synchronized fun female(): Boolean? {
        if (pitches.size >= 8) {
            // нижня частина діапазону розрізняє голоси краще за середину
            val low = pitches.map { it.second }.sorted()[pitches.size * 3 / 10]
            if (low > 164f) last = true else if (low < 156f) last = false
            info = low.toInt().toString() + " Гц, кадрів " + pitches.size
            pitches.clear()
        } else info = "замало голосу, кадрів " + pitches.size + " (лишаю попередній)"
        if (false) {
        }
        return last
    }
}

// Переводить фрази від першої особи в жіночий рід ("я зробив" -> "я зробила")
object Feminine {
    private val skip = setOf("не", "вже", "щойно", "просто", "тільки", "так", "б", "би", "ніколи", "ще", "також",
        "дійсно", "теж", "це", "його", "її", "їх", "тебе", "вас", "зараз", "навіть", "справді", "б,")
    private val fixed = mapOf("готовий" to "готова", "радий" to "рада", "рад" to "рада", "впевнений" to "впевнена",
        "повинен" to "повинна", "згоден" to "згодна", "щасливий" to "щаслива", "сам" to "сама", "міг" to "могла",
        "зміг" to "змогла", "допоміг" to "допомогла", "приніс" to "принесла", "ліг" to "лягла",
        "мусив" to "мусила", "винен" to "винна", "здивований" to "здивована", "схвильований" to "схвильована")

    private fun change(w: String): String? = fixed[w] ?: when {
        w.length < 2 -> null
        w.endsWith("йшов") -> w.dropLast(2) + "ла"
        w.endsWith("вся") -> w.dropLast(3) + "лася"
        w.endsWith("всь") -> w.dropLast(3) + "лась"
        w.endsWith("ав") || w.endsWith("ив") || w.endsWith("ів") || w.endsWith("яв") ||
            w.endsWith("ув") || w.endsWith("їв") -> w.dropLast(1) + "ла"
        else -> null
    }

    fun apply(text: String): String {
        var me = false
        return text.split(" ").joinToString(" ") { token ->
            val word = token.trim { !it.isLetter() && it != '\\'' }
            val low = word.lowercase()
            var out = token
            if (low == "я") me = true
            else if (me && low !in skip) {
                val new = change(low)
                if (new == null) me = false
                else out = token.replace(word, if (word[0].isUpperCase()) new.replaceFirstChar { it.uppercase() } else new)
            }
            if (token.any { it in ".,!?;:" }) me = false
            out
        }
    }
}
'''
F["app/src/main/java/ua/subs/Skin.kt"] = '''package ua.subs

import android.content.Context

class Skin(val name: String, val bg: Int, val card: Int, val line: Int, val text: Int,
           val muted: Int, val accent: Int, val onAccent: Int, val light: Boolean, val ridge: Boolean)

val SKINS = listOf(
    Skin("Фіолетова", 0xFF000000.toInt(), 0xFF0C0914.toInt(), 0xFF2A1F47.toInt(), -1,
        0xFF8E86A8.toInt(), 0xFF8B5CF6.toInt(), -1, false, true),
    Skin("Чорна", 0xFF121316.toInt(), 0xFF1C1D22.toInt(), 0xFF35363E.toInt(), -1,
        0xFF9A9BA3.toInt(), 0xFFFFC107.toInt(), 0xFF17120A.toInt(), false, false),
    Skin("Біла", 0xFFF4F6F8.toInt(), -1, 0xFFD9DFE5.toInt(), 0xFF17212B.toInt(),
        0xFF66717D.toInt(), 0xFF4F7F99.toInt(), -1, true, false))

fun skin(context: Context) = SKINS[context.getSharedPreferences("s", 0).getInt("theme", 0)]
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
    private var voice: Voice? = null
    private var ocr = true

    private lateinit var status: TextView
    private lateinit var badge: TextView
    private lateinit var look: Skin

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()
    private fun shape(color: Int, radius: Int = 12, stroke: Int = look.line) = GradientDrawable().apply {
        setColor(color); cornerRadius = dp(radius).toFloat(); setStroke(dp(1), stroke)
    }
    private fun text(t: String, size: Float, color: Int = look.text) = TextView(this).apply {
        text = t; textSize = size; setTextColor(color)
    }
    private fun centered(t: String, size: Float, color: Int = look.text) =
        text(t, size, color).apply { gravity = android.view.Gravity.CENTER }
    private fun LinearLayout.put(v: android.view.View, top: Int = 0, height: Int = -2) =
        addView(v, LinearLayout.LayoutParams(-1, if (height > 0) dp(height) else height).apply { topMargin = dp(top) })
    private fun column() = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
    private fun bold(v: TextView) = v.apply { typeface = android.graphics.Typeface.DEFAULT_BOLD }

    private fun row(list: LinearLayout, title: String, value: () -> String, click: () -> Unit) {
        val right = text(value(), 14f, look.muted)
        val line = LinearLayout(this).apply {
            gravity = android.view.Gravity.CENTER_VERTICAL; setPadding(dp(16), dp(15), dp(16), dp(15))
            addView(text(title, 15f), LinearLayout.LayoutParams(0, -2, 1f))
            addView(right)
            setOnClickListener { click(); right.text = value() }
        }
        list.put(line)
    }

    private fun segments(list: LinearLayout, names: List<String>, selected: () -> Int, pick: (Int) -> Unit) {
        val bar = LinearLayout(this).apply { background = shape(look.bg, 10); setPadding(dp(3), dp(3), dp(3), dp(3)) }
        val items = names.map { centered(it, 13f) }
        fun paint() = items.forEachIndexed { i, v ->
            val on = i == selected()
            v.background = if (on) shape(look.accent, 8, look.accent) else null
            v.setTextColor(if (on) look.onAccent else look.muted)
        }
        items.forEachIndexed { i, v ->
            v.setPadding(0, dp(9), 0, dp(9))
            v.setOnClickListener { pick(i); paint() }
            bar.addView(v, LinearLayout.LayoutParams(0, -2, 1f))
        }
        paint()
        list.addView(bar, LinearLayout.LayoutParams(-1, -2).apply { setMargins(dp(12), dp(4), dp(12), dp(12)) })
    }

    private fun stat(bar: LinearLayout, title: String, value: () -> String, click: () -> Unit) {
        val number = bold(text(value(), 16f))
        val box = column().apply {
            background = shape(look.card); setPadding(dp(12), dp(12), dp(8), dp(12))
            put(text(title, 12f, look.muted))
            put(number, 4)
            setOnClickListener { click(); number.text = value() }
        }
        bar.addView(box, LinearLayout.LayoutParams(0, -2, 1f).apply { setMargins(dp(3), 0, dp(3), 0) })
    }

    private fun speaker() = voice ?: Voice(this) { m -> runOnUiThread { status.text = m } }.also { voice = it }

    private fun translateYouTube() {
        val service = CaptionService.instance
        if (service == null) {
            status.text = "Увімкніть «Субтитри UA» у спеціальних можливостях і поверніться сюди"
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
            return
        }
        stopService(Intent(this, CaptureService::class.java))
        if (getSharedPreferences("s", 0).getInt("voice", 0) == 3) {
            // щоб чути, хто говорить, потрібен доступ до звуку
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED)
                requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
            else startActivityForResult(getSystemService(MediaProjectionManager::class.java).createScreenCaptureIntent(), 3)
            return
        }
        service.begin()
        openYouTube()
    }

    private fun openYouTube() {
        val youtube = packageManager.getLaunchIntentForPackage("com.google.android.youtube")
        if (youtube != null) startActivity(youtube) else moveTaskToBack(true)
    }

    override fun onResume() {
        super.onResume()
        val on = CaptionService.instance != null
        badge.text = if (on) "● Служба увімкнена" else "● Потрібно увімкнути службу"
        badge.setTextColor(if (on) 0xFF5FD39A.toInt() else 0xFFFF8A80.toInt())
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val prefs = getSharedPreferences("s", 0)
        look = skin(this)
        window.isNavigationBarContrastEnforced = false
        window.decorView.setBackgroundColor(look.bg)
        val bars = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or
            android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
        window.decorView.post { window.insetsController?.setSystemBarsAppearance(if (look.light) bars else 0, bars) }
        val root = column().apply { setPadding(dp(16), dp(16), dp(16), dp(24)) }
        root.put(bold(centered("YouTube українською", 20f)))
        badge = centered("", 12f, look.muted)
        root.put(badge, 6)
        if (look.ridge) root.put(Ridge(this), 0, 150)
        status = centered("Увімкніть на відео субтитри (CC)", 13f, look.muted)
        root.put(status, 8)

        root.put(bold(centered("Почати переклад", 16f, look.onAccent)).apply {
            background = shape(look.accent, 12, look.accent); setOnClickListener { translateYouTube() }
        }, 14, 52)
        root.put(centered("■  Зупинити", 15f, 0xFFE0484D.toInt()).apply {
            background = shape(look.card)
            setOnClickListener {
                CaptionService.instance?.end()
                stopService(Intent(this@MainActivity, CaptureService::class.java))
                status.text = "Переклад зупинено"
            }
        }, 8, 48)

        val stats = LinearLayout(this)
        val names = listOf("Лада", "Микита", "Тетяна", "Авто")
        stat(stats, "Голос", { names[prefs.getInt("voice", 0)] }) {
            prefs.edit().putInt("voice", (prefs.getInt("voice", 0) + 1) % 4).apply()
            speaker().speak("Привіт! Це мій голос.")
        }
        val speeds = listOf(1.1f, 1.3f, 1.5f)
        stat(stats, "Швидкість", { prefs.getFloat("speed", 1.3f).toString() + "×" }) {
            val next = speeds.firstOrNull { it > prefs.getFloat("speed", 1.3f) + 0.05f } ?: speeds[0]
            prefs.edit().putFloat("speed", next).apply()
        }
        stat(stats, "Переклад", { if (prefs.getBoolean("online", false)) "Онлайн" else "Офлайн" }) {
            prefs.edit().putBoolean("online", !prefs.getBoolean("online", false)).apply()
        }
        root.put(stats, 10)

        fun card(title: String): LinearLayout = column().apply {
            background = shape(look.card)
            put(bold(text(title, 13f, look.muted)).apply { setPadding(dp(16), dp(14), dp(16), dp(2)) })
            root.put(this, 12)
        }
        val sound = card("Озвучка")
        row(sound, "Мова субтитрів", { LANGS.first { it.first == prefs.getString("lang", "en") }.second }) {
            android.app.AlertDialog.Builder(this).setItems(LANGS.map { it.second }.toTypedArray()) { _, i ->
                CaptionService.instance?.end()
                prefs.edit().putString("lang", LANGS[i].first).apply()
                recreate()
            }.show()
        }
        sound.put(text("Звук відео під час озвучки", 15f).apply { setPadding(dp(16), dp(8), dp(16), dp(6)) })
        segments(sound, listOf("Тихіше", "Пауза", "Нормально"),
            { if (prefs.getBoolean("pause", false)) 1 else if (prefs.getBoolean("normal", false)) 2 else 0 }) {
            prefs.edit().putBoolean("pause", it == 1).putBoolean("normal", it == 2).apply()
        }
        row(sound, "Перевірити голос", { "▶" }) { speaker().speak("Привіт! Український голос працює.") }

        val more = card("Інші режими")
        row(more, "Читати текст з екрана", { "→" }) { CaptionService.instance?.end(); ocr = true; start() }
        row(more, "Слухати звук відео", { "→" }) { CaptionService.instance?.end(); ocr = false; start() }
        row(more, "Скопіювати журнал", { Translate.log.size.toString() }) {
            getSystemService(android.content.ClipboardManager::class.java).setPrimaryClip(
                android.content.ClipData.newPlainText("log", Translate.log.joinToString(10.toChar().toString())))
            status.text = "Журнал скопійовано, рядків: " + Translate.log.size
        }

        val theme = card("Тема")
        segments(theme, SKINS.map { it.name }, { prefs.getInt("theme", 0) }) {
            if (it != prefs.getInt("theme", 0)) { prefs.edit().putInt("theme", it).apply(); recreate() }
        }

        root.put(centered("У режимі YouTube читаються лише субтитри. Звук і екран обробляються на телефоні. " +
            "З онлайн-перекладом текст субтитрів надсилається в Google.", 11f, look.muted), 18)
        root.put(centered("Версія " + packageManager.getPackageInfo(packageName, 0).versionName, 11f, look.muted), 8)
        setContentView(android.widget.ScrollView(this).apply {
            setBackgroundColor(look.bg); fitsSystemWindows = true; addView(root)
        })
    }

    override fun onDestroy() { voice?.close(); super.onDestroy() }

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
        if ((request == 2 || request == 3) && result != RESULT_OK)
            status.text = "Без дозволу на захоплення екрана переклад не запуститься"
        if (request == 3 && result == RESULT_OK && data != null) {
            CaptionService.instance?.begin()
            startForegroundService(Intent(this, CaptureService::class.java).putExtra("data", data).putExtra("pitch", true))
            openYouTube()
        }
        if (request == 2 && result == RESULT_OK && data != null) {
            startForegroundService(Intent(this, CaptureService::class.java).putExtra("data", data).putExtra("ocr", ocr))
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
    private var voice: Voice? = null
    private var ocr = false
    private var screen: ScreenReader? = null
    private val better by lazy { Translate(this, translator) }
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
        ocr = intent.getBooleanExtra("ocr", false)
        val pitchOnly = intent.getBooleanExtra("pitch", false)
        Speaker.reset()
        if (!pitchOnly) showOverlay()
        if (!pitchOnly) voice = Voice(this) { m -> if (m.startsWith("Помилка")) show(m) }
        projection = getSystemService(MediaProjectionManager::class.java)
            .getMediaProjection(Activity.RESULT_OK, data)
        projection?.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() { stopSelf() }
        }, main)
        if (pitchOnly) { listenPitch(); return START_NOT_STICKY }
        show("Завантажую модель перекладу…")
        translator.downloadModelIfNeeded()
            .addOnSuccessListener { if (running) { if (ocr) read() else capture() } }
            .addOnFailureListener { show("Не вдалося завантажити модель: " + it.message) }
        return START_NOT_STICKY
    }

    private fun read() {
        screen = ScreenReader(this, projection!!) { finish(it) }.also { it.start() }
        show("Читаю субтитри. Увімкніть англійські субтитри на відео.")
    }

    override fun onConfigurationChanged(c: android.content.res.Configuration) {
        super.onConfigurationChanged(c)
        val v = view ?: return
        val p = v.layoutParams as WindowManager.LayoutParams
        p.gravity = place()
        getSystemService(WindowManager::class.java).updateViewLayout(v, p)
    }

    // горизонтально субтитри відео внизу, тому наша смужка зверху
    private fun place() = if (ocr && resources.configuration.orientation ==
        android.content.res.Configuration.ORIENTATION_LANDSCAPE) Gravity.TOP else Gravity.BOTTOM

    private fun listenPitch() {
        val config = AudioPlaybackCaptureConfiguration.Builder(projection!!)
            .addMatchingUsage(AudioAttributes.USAGE_MEDIA).build()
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
                if (n > 0) Speaker.feed(buf, n, SystemClock.elapsedRealtime())
            }
            r.release()
        }.start()
    }

    private fun showOverlay() {
        view = TextView(this).apply {
            setTextColor(Color.WHITE); setBackgroundColor(0xCC000000.toInt())
            textSize = 18f; maxLines = 3; setPadding(24, 16, 24, 16)
        }
        val p = WindowManager.LayoutParams(-1, -2, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE,
            PixelFormat.TRANSLUCENT)
        p.gravity = place(); p.y = 200; p.alpha = 0.8f
        getSystemService(WindowManager::class.java).addView(view, p)
    }

    private fun show(s: String) { main.post { view?.text = s } }

    private fun capture() {
        val config = AudioPlaybackCaptureConfiguration.Builder(projection!!)
            .addMatchingUsage(AudioAttributes.USAGE_MEDIA)
            .addMatchingUsage(AudioAttributes.USAGE_GAME)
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
                show("Готово. Увімкніть відео англійською.")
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
                    Speaker.feed(buf, n, now)
                    if (rec.acceptWaveForm(buf, n)) {
                        finish(JSONObject(rec.result).optString("text"))
                        last = ""
                    } else {
                        val part = JSONObject(rec.partialResult).optString("partial")
                        if (part != last) { last = part; changed = now; preview(part) }
                        // коротка пауза або довга фраза: не чекаємо Vosk
                        if (part.isNotBlank() && (now - changed > 1100 || part.split(" ").size >= 16)) {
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
        better.run(text) {
            if (!running) return@run
            lastUk = it
            show(it)
            val female = if (getSharedPreferences("s", 0).getInt("voice", 0) == 3) Speaker.female() else null
            if (running) voice?.speak(if (female == true) Feminine.apply(it) else it, female)
        }
    }

    override fun onDestroy() {
        running = false
        screen?.close()
        better.close()
        main.removeCallbacksAndMessages(null)
        try { record?.stop() } catch (e: Exception) { }
        projection?.stop()
        view?.let { getSystemService(WindowManager::class.java).removeView(it) }
        view = null
        translator.close()
        voice?.close()
    }
}
'''
for name, body in F.items():
    p = Path(name); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(body, encoding="utf-8")

import io, urllib.request, zipfile
NAME = "vosk-model-small-en-us-0.15"
for attempt in range(3):
    try:
        data = urllib.request.urlopen(f"https://alphacephei.com/vosk/models/{NAME}.zip", timeout=300).read()
        break
    except Exception:
        if attempt == 2:
            raise
assets = Path("app/src/main/assets/model")
with zipfile.ZipFile(io.BytesIO(data)) as z:
    for item in z.infolist():
        if item.is_dir():
            continue
        target = assets / item.filename.split("/", 1)[1]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(z.read(item))
print("Model ready")

import tarfile
libs = Path("app/libs"); libs.mkdir(parents=True, exist_ok=True)
REL = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
urllib.request.urlretrieve(f"{REL}/v1.12.26/sherpa-onnx-1.12.26.aar", libs / "sherpa-onnx.aar")
VOICE = "vits-piper-uk_UA-ukrainian_tts-medium"
urllib.request.urlretrieve(f"{REL}/tts-models/{VOICE}.tar.bz2", "voice.tar.bz2")
with tarfile.open("voice.tar.bz2") as t:
    for m in t.getmembers():
        if m.isfile():
            target = Path("app/src/main/assets/voice") / m.name.split("/", 1)[1]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(t.extractfile(m).read())
# ця модель читає по літерах: вмикаємо такий режим у її описі
def num(n):
    out = b""
    while n > 127:
        out += bytes([n & 127 | 128]); n >>= 7
    return out + bytes([n])
def meta(k, v):
    e = b"\x0a" + num(len(k)) + k.encode() + b"\x12" + num(len(v)) + v.encode()
    return b"\x72" + num(len(e)) + e
extra = dict(frontend="characters", has_espeak="0", add_blank="1", blank_id="0", bos_id="1",
             eos_id="2", use_eos_bos="1", pad_id="0", punctuation="")
with open("app/src/main/assets/voice/uk_UA-ukrainian_tts-medium.onnx", "ab") as f:
    f.write(b"".join(meta(k, v) for k, v in extra.items()))
print("Voice ready")

import subprocess, sys, zipfile, glob
from pathlib import Path
subprocess.run([sys.executable,"-m","pip","install","-q","--target","pytools","marisa-trie"],check=True)
sys.path.insert(0, str(Path("pytools").resolve()))
subprocess.run([sys.executable,"-m","pip","download","-q","--no-deps","ukrainian-word-stress==2.1.0","-d","ws"],check=True)
import marisa_trie
trie = marisa_trie.BytesTrie()
trie.frombytes(zipfile.ZipFile(glob.glob("ws/*.whl")[0]).read("ukrainian_word_stress/data/stress.trie"))
words = {}
for word, value in trie.iteritems():
    # лише слова з одним можливим наголосом
    if b"\xff" in value:
        found = {item.partition(b"\xfe")[0] for item in value.split(b"\xff") if item}
    else:
        found = {value}
    if len(found) == 1 and word == word.lower():
        positions = list(found.pop())
        if positions:
            words[word] = ",".join(map(str, positions))
out = Path("app/src/main/assets/stress.txt")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_bytes("".join(f"{w}\t{words[w]}\n" for w in sorted(words)).encode())
print("Stress dictionary:", len(words))

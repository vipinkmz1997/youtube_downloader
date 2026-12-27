package com.clipcub.app

import android.content.Context
import android.net.Uri
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.net.URL

/** One stream a site offers. [bytes] is 0 when the site does not say. */
data class Format(
    val height: Int,
    val fps: Double,
    val video: Boolean,
    val audio: Boolean,
    val h264: Boolean,
    val aac: Boolean,
    val bytes: Long,
)

data class Size(val bytes: Long, val height: Int)

data class Details(val title: String, val seconds: Int, val formats: List<Format>) {
    /** About how big the saved file will be, chosen the same way the download chooses. */
    fun size(music: Boolean, quality: String): Size? {
        if (music) {
            val kbps = quality.substringBefore(' ').toLongOrNull() ?: return null
            return if (seconds > 0) Size(kbps * 125 * seconds, 0) else null
        }
        val cap = quality.removeSuffix("p").toIntOrNull() ?: Int.MAX_VALUE
        val best = formats.filter { it.video && it.height <= cap }
            .maxWithOrNull(compareBy<Format>({ it.height }, { it.fps }, { it.h264 }, { it.bytes }))
        if (best == null || best.bytes == 0L) return null
        val sound = if (best.audio) null else formats.filter { it.audio && !it.video }
            .maxWithOrNull(compareBy<Format>({ it.aac }, { it.bytes }))
        return Size(best.bytes + (sound?.bytes ?: 0L), best.height)
    }
}

data class Found(
    val title: String,
    val url: String,
    val seconds: Int,
    val channel: String,
    val picture: String,
    val verified: Boolean,
    /** -1 when the site does not say. */
    val views: Long,
    /** Seconds since 1970, roughly; 0 when unknown. */
    val published: Long,
)

data class Options(
    val music: Boolean,
    val quality: String,
    val connections: Int,
    val subtitles: Boolean,
    /** Bytes per second, 0 for no limit. */
    val limit: Long,
)

/** The only file that talks to the download engine. */
object Engine {
    private val ready = CompletableDeferred<Boolean>()

    /** Held while the engine replaces itself, so no download starts in the middle. */
    private val updating = Mutex()
    private lateinit var cache: File

    suspend fun start(context: Context) = withContext(Dispatchers.IO) {
        cache = File(context.cacheDir, "yt-dlp")
        try {
            YoutubeDL.getInstance().init(context)
            FFmpeg.getInstance().init(context)
        } catch (e: Exception) {
            ready.complete(false)
            return@withContext
        }
        updating.withLock {
            // lookups can go ahead while the engine is being refreshed
            ready.complete(true)
            // sites change often, so refresh it once a day
            val prefs = context.getSharedPreferences("engine", Context.MODE_PRIVATE)
            if (System.currentTimeMillis() - prefs.getLong("checked", 0) > 86_400_000L) {
                if (update(context) != null) {
                    prefs.edit().putLong("checked", System.currentTimeMillis()).apply()
                }
            }
        }
    }

    suspend fun awaitReady() {
        check(ready.await()) { "The download engine could not start. Reinstall the app." }
        updating.withLock { }
    }

    /** Returns a short result for the user, or null if the check failed. */
    fun update(context: Context): String? = try {
        val status = YoutubeDL.getInstance().updateYoutubeDL(context)
        if (status == YoutubeDL.UpdateStatus.DONE) "Engine updated" else "Engine is up to date"
    } catch (e: Exception) {
        null
    }

    /** The title alone, straight from the site, for the few sites that offer it. Much quicker. */
    suspend fun quickTitle(url: String): String? = withContext(Dispatchers.IO) {
        val host = Uri.parse(url).host.orEmpty().removePrefix("www.").removePrefix("m.")
        val service = when (host) {
            "youtube.com", "youtu.be" -> "https://www.youtube.com/oembed?format=json&url="
            "vimeo.com" -> "https://vimeo.com/api/oembed.json?url="
            else -> return@withContext null
        }
        try {
            val connection = URL(service + Uri.encode(url)).openConnection()
            connection.connectTimeout = 4000
            connection.readTimeout = 4000
            val text = connection.getInputStream().bufferedReader().use { it.readText() }
            JSONObject(text).optString("title").ifEmpty { null }
        } catch (e: Exception) {
            null
        }
    }

    suspend fun details(url: String): Details = withContext(Dispatchers.IO) {
        check(ready.await()) { "The download engine could not start. Reinstall the app." }
        val request = YoutubeDLRequest(url)
        request.addOption("--no-playlist")
        request.addOption("--flat-playlist")
        request.addOption("--dump-single-json")
        request.addOption("--cache-dir", cache.absolutePath)
        parse(url, JSONObject(YoutubeDL.getInstance().execute(request, null, null).out))
    }

    suspend fun search(words: String): List<Found> = withContext(Dispatchers.IO) {
        check(ready.await()) { "The download engine could not start. Reinstall the app." }
        val request = YoutubeDLRequest("ytsearch20:$words")
        request.addOption("--flat-playlist")
        request.addOption("--extractor-args", "youtubetab:approximate_date")
        request.addOption("--dump-single-json")
        request.addOption("--cache-dir", cache.absolutePath)
        val list = JSONObject(YoutubeDL.getInstance().execute(request, null, null).out).optJSONArray("entries")
        (0 until (list?.length() ?: 0)).mapNotNull { i ->
            val e = list!!.getJSONObject(i)
            fun text(key: String) = if (e.isNull(key)) "" else e.optString(key)
            val link = text("url")
            if (!link.startsWith("http")) return@mapNotNull null
            // the first picture listed is the smallest
            val picture = e.optJSONArray("thumbnails")?.optJSONObject(0)?.optString("url").orEmpty()
            Found(
                text("title"), link, e.optDouble("duration", 0.0).toInt(), text("channel"), picture,
                verified = e.optBoolean("channel_is_verified", false),
                views = e.optLong("view_count", -1),
                published = e.optLong("timestamp", 0),
            )
        }
    }

    private fun parse(url: String, info: JSONObject): Details {
        val seconds = info.optDouble("duration", 0.0)
        val list = info.optJSONArray("formats")
        val formats = (0 until (list?.length() ?: 0)).map { i ->
            val f = list!!.getJSONObject(i)
            fun codec(key: String) = if (f.isNull(key)) "" else f.optString(key)
            val video = codec("vcodec")
            val audio = codec("acodec")
            var bytes = f.optDouble("filesize", 0.0)
            if (bytes <= 0) bytes = f.optDouble("filesize_approx", 0.0)
            if (bytes <= 0) bytes = f.optDouble("tbr", 0.0) * 125 * seconds
            val height = f.optInt("height", 0)
            Format(
                height, f.optDouble("fps", 0.0),
                video = video != "none" && height > 0,
                audio = audio.isNotEmpty() && audio != "none",
                h264 = video.startsWith("avc"),
                aac = audio.startsWith("mp4a"),
                bytes = bytes.toLong(),
            )
        }
        return Details(info.optString("title").ifEmpty { url }, seconds.toInt(), formats)
    }

    fun download(
        url: String,
        dir: File,
        processId: String,
        options: Options,
        onLine: (percent: Float, line: String) -> Unit,
    ) {
        val request = YoutubeDLRequest(url)
        request.addOption("-o", File(dir, "%(title).80B [%(id)s].%(ext)s").absolutePath)
        request.addOption("--no-playlist")
        request.addOption("--no-mtime")
        request.addOption("--cache-dir", cache.absolutePath)
        request.addOption("--continue")
        request.addOption("--concurrent-fragments", options.connections)
        if (options.limit > 0) request.addOption("--limit-rate", options.limit)
        if (options.music) {
            request.addOption("-x")
            request.addOption("--audio-format", "mp3")
            request.addOption("--audio-quality", options.quality.substringBefore(' ') + "K")
            request.addOption("--embed-metadata")
        } else {
            val h = options.quality.removeSuffix("p").toIntOrNull()?.let { "[height<=$it]" } ?: ""
            request.addOption("-f", "bv*$h+ba/b$h/b")
            // highest resolution first; H.264 and AAC only when they are just as sharp
            request.addOption("-S", "res,fps,vcodec:h264,acodec:aac")
            request.addOption("--merge-output-format", "mp4")
            if (options.subtitles) {
                request.addOption("--sub-langs", "en.*,-live_chat")
                request.addOption("--embed-subs")
            }
        }
        YoutubeDL.getInstance().execute(request, processId) { percent, _, line ->
            onLine(percent, line)
        }
    }

    fun stop(processId: String) {
        YoutubeDL.getInstance().destroyProcessById(processId)
    }
}
